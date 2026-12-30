"""Source-order, evidence gating and CLI contracts for the M3 donor overlay."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from m3.catalogue import CatalogueError, ROOT, load_candidates, select_candidates


class M3CatalogueTest(unittest.TestCase):
    def test_real_candidates_are_source_ordered_and_not_approved(self):
        candidates = load_candidates()
        self.assertEqual(
            ["csvfix", "csvkit", "csvtk", "dasel", "gron", "jq",
             "Miller", "VisiData", "xsv"],
            [candidate["name"] for candidate in candidates])
        for candidate in candidates:
            self.assertEqual("candidate", candidate["review_status"])
            self.assertEqual("unverified", candidate["license_status"])
            self.assertEqual("not-run", candidate["benchmark_status"])
            self.assertEqual("not-evaluated", candidate["implementation_status"])

    def test_category_operation_and_tag_filters_intersect(self):
        candidates = load_candidates()
        self.assertEqual(
            ["csvkit", "csvtk", "Miller", "xsv"],
            [item["name"] for item in select_candidates(
                candidates, categories=["structured-search"], operations=["join"])])
        self.assertEqual(
            ["dasel", "gron", "jq"],
            [item["name"] for item in select_candidates(
                candidates, tags=["json"], categories=["format-conversion"])])
        self.assertEqual([], select_candidates(candidates, operations=["nonexistent"]))
        self.assertEqual(["Miller"], [item["name"] for item in
                                     select_candidates(candidates, query="name-indexed")])

    def test_cli_output_is_deterministic_and_parseable(self):
        cmd = [sys.executable, "-m", "m3.catalogue", "--category",
               "structured-search", "--format", "jsonl"]
        def output():
            return subprocess.check_output(cmd, cwd=ROOT, text=True)
        first = output()
        self.assertEqual(first, output())
        names = [json.loads(line)["name"] for line in first.splitlines()]
        self.assertEqual(["csvkit", "csvtk", "Miller", "xsv"], names)

    def test_invalid_overlay_and_unbacked_claims_are_rejected(self):
        project = '[known]\nurl = "https://example.test"\ntags = ["csv"]\n'
        base = ('schema_version = 1\n[donors.{name}]\n'
                'problem_categories = ["delimited-records"]\n'
                'operations = ["join"]\n'
                'review_status = "{review}"\n'
                'license_status = "{license}"\n'
                'benchmark_status = "{benchmark}"\n'
                'implementation_status = "{implementation}"\n')
        def overlay(**changes):
            data = dict(name="known", review="candidate", license="unverified",
                        benchmark="not-run", implementation="not-evaluated")
            data.update(changes)
            return base.format(**data)
        with tempfile.TemporaryDirectory() as directory:
            projects = Path(directory) / "projects.toml"
            donors = Path(directory) / "donors.toml"
            projects.write_text(project, encoding="utf-8")
            for bad in (
                overlay(name="missing"),
                overlay(review="reviewed"),
                overlay(license="compatible"),
                overlay(benchmark="benchmarked"),
                overlay(implementation="jni-implemented"),
                overlay().replace('["join"]', '["join", "join"]'),
                overlay().replace('schema_version = 1', 'schema_version = 2'),
            ):
                with self.subTest(bad=bad):
                    donors.write_text(bad, encoding="utf-8")
                    with self.assertRaises(CatalogueError):
                        load_candidates(projects, donors)


class IntakeBoundaryTest(unittest.TestCase):
    """Regression oracle for the existing donor intake owner, not a new store."""
    PROJECT = '[known]\nurl = "https://example.test/tool"\ntags = ["csv"]\n'
    OVERLAY = (
        'schema_version = 1\n[donors.known]\n'
        'problem_categories = ["delimited-records"]\noperations = ["join"]\n'
        'review_status = "candidate"\nlicense_status = "unverified"\n'
        'benchmark_status = "not-run"\nimplementation_status = "not-evaluated"\n'
    )

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.projects = self.root / "projects.toml"
        self.donors = self.root / "donors.toml"

    def intake(self, case, project, overlay):
        self.projects.write_text(project, encoding="utf-8")
        self.donors.write_text(overlay, encoding="utf-8")
        if os.environ.get("M3_INTAKE_TRACE") == "1":
            print(f"INTAKE case={case} caller=test callee=load_candidates phase=entry", flush=True)
        try:
            result = load_candidates(self.projects, self.donors)
        except CatalogueError:
            if os.environ.get("M3_INTAKE_TRACE") == "1":
                print(f"INTAKE case={case} callee=load_candidates phase=exit outcome=REFUSED", flush=True)
            raise
        if os.environ.get("M3_INTAKE_TRACE") == "1":
            print(f"INTAKE case={case} callee=load_candidates phase=exit outcome=ACCEPTED rows={len(result)}", flush=True)
        return result

    def test_schema_version_requires_integer_one(self):
        for case, value in (("boolean", "true"), ("float", "1.0"), ("exponent", "1e0")):
            with self.subTest(case=case):
                with self.assertRaisesRegex(CatalogueError, "schema_version"):
                    self.intake(case, self.PROJECT, self.OVERLAY.replace("= 1", "= " + value, 1))

    def test_evidence_requires_structural_https_url(self):
        # Synthetic URL-shaped values only; this validation never makes network calls.
        bad = (
            ("no_host", "https://"), ("path_only", "https:///evidence"),
            ("whitespace", "https://example.test/evidence path"),
            ("raw_tab", "https://example.test/a\tb"),
            ("bad_port", "https://example.test:bad/evidence"),
            ("bad_ipv6", "https://[invalid/evidence"),
            ("userinfo", "https://reader@example.test/evidence"),
            ("backslash", "https://example.test/invalid\\path"),
        )
        for case, value in bad:
            with self.subTest(case=case):
                with self.assertRaisesRegex(CatalogueError, "review_evidence_url"):
                    self.intake(case, self.PROJECT,
                                self.OVERLAY.replace('"candidate"', '"reviewed"')
                                + "review_evidence_url = " + json.dumps(value) + "\n")
        for field in ("license_evidence_url", "benchmark_evidence_url", "test_evidence_url"):
            with self.subTest(field=field):
                with self.assertRaisesRegex(CatalogueError, field):
                    self.intake(field, self.PROJECT, self.OVERLAY + field + ' = "https://"\n')

    def test_description_must_be_text_before_public_query(self):
        for case, value in (("number", "12"), ("boolean_description", "true"), ("array", '["text"]')):
            with self.subTest(case=case):
                with self.assertRaisesRegex(CatalogueError, "invalid upstream catalogue record"):
                    self.intake(case, self.PROJECT + "descr = " + value + "\n", self.OVERLAY)

    def test_valid_status_evidence_and_query_contract(self):
        overlay = (self.OVERLAY.replace('"candidate"', '"reviewed"')
                   .replace('"unverified"', '"compatible"').replace('"not-run"', '"benchmarked"')
                   .replace('"not-evaluated"', '"jni-implemented"')
                   + 'review_evidence_url = "https://example.test/review?q=one%20two#section"\n'
                   + 'license_spdx = "Apache-2.0"\nlicense_evidence_url = "https://example.test/license"\n'
                   + 'benchmark_evidence_url = "https://[::1]:8443/bench"\n'
                   + 'recipe_id = "recipe.example"\ntest_evidence_url = "https://example.test/tests"\n')
        candidates = self.intake("valid", self.PROJECT + 'descr = "Unicode café"\n', overlay)
        self.assertEqual(["known"], [c["name"] for c in select_candidates(candidates, query="CAFÉ")])
        self.assertEqual("jni-implemented", candidates[0]["implementation_status"])
        self.assertEqual("", self.intake("missing_description", self.PROJECT, self.OVERLAY)[0]["description"])

    def test_cli_refuses_bad_description_without_traceback(self):
        package = self.root / "m3"
        package.mkdir()
        shutil.copyfile(ROOT / "m3" / "catalogue.py", package / "catalogue.py")
        (package / "__init__.py").write_text("", encoding="utf-8")
        (self.root / "data").mkdir()
        (self.root / "data" / "projects.toml").write_text(self.PROJECT + "descr = 12\n", encoding="utf-8")
        (package / "donors.toml").write_text(self.OVERLAY, encoding="utf-8")
        result = subprocess.run([sys.executable, "-B", "-m", "m3.catalogue", "--query", "known"],
                                cwd=self.root, capture_output=True, text=True)
        if os.environ.get("M3_INTAKE_TRACE") == "1":
            print(f"INTAKE case=cli_description callee=main phase=exit code={result.returncode}", flush=True)
        self.assertEqual(2, result.returncode, result.stderr)
        self.assertIn("M3 donor catalogue error:", result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        self.assertEqual("", result.stdout)


if __name__ == "__main__":
    unittest.main()
