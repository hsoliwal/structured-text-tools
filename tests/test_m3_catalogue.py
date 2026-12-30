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


    def run_raw_cli(self, project, overlay, seed="0"):
        # Real subprocess, exact owner bytes, no network and no mock decoder.
        package = self.root / "m3"
        package.mkdir(exist_ok=True)
        shutil.copyfile(ROOT / "m3" / "catalogue.py", package / "catalogue.py")
        (package / "__init__.py").write_bytes(b"")
        data = self.root / "data"
        data.mkdir(exist_ok=True)
        (data / "projects.toml").write_bytes(project)
        (package / "donors.toml").write_bytes(overlay)
        return subprocess.run(
            [sys.executable, "-B", "-m", "m3.catalogue", "--check"],
            cwd=self.root, env=dict(os.environ, PYTHONHASHSEED=seed),
            capture_output=True, text=True, encoding="utf-8")

    def test_invalid_utf8_reports_source_and_byte_before_query(self):
        project, overlay = self.PROJECT.encode("utf-8"), self.OVERLAY.encode("utf-8")
        for name, bad_projects, bad_donors, offset in (
            ("projects.toml", project + b"# \xff", overlay, len(project) + 2),
            ("donors.toml", project, overlay + b"# \xff", len(overlay) + 2),
        ):
            with self.subTest(source=name):
                result = self.run_raw_cli(bad_projects, bad_donors)
                if os.environ.get("M3_INTAKE_TRACE") == "1":
                    print(f"INTAKE caller=test callee=main source={name} phase=exit code={result.returncode} stderr={result.stderr!r}", flush=True)
                self.assertEqual(2, result.returncode, result.stderr)
                self.assertEqual("", result.stdout)
                self.assertEqual(f"M3 donor catalogue error: {name}: invalid UTF-8 at byte {offset}\n", result.stderr)

    def test_invalid_utf8_api_is_catalogue_error(self):
        project, overlay = self.PROJECT.encode("utf-8"), self.OVERLAY.encode("utf-8")
        for name, bad_projects, bad_donors, offset in (
            ("projects.toml", project + b"# \xff", overlay, len(project) + 2),
            ("donors.toml", project, overlay + b"# \xff", len(overlay) + 2),
        ):
            with self.subTest(source=name):
                self.projects.write_bytes(bad_projects)
                self.donors.write_bytes(bad_donors)
                if os.environ.get("M3_INTAKE_TRACE") == "1":
                    print(f"INTAKE caller=test callee=load_candidates source={name} phase=entry byte={offset}", flush=True)
                with self.assertRaisesRegex(CatalogueError, f"{name}: invalid UTF-8 at byte {offset}"):
                    load_candidates(self.projects, self.donors)

    def test_independent_optional_diagnostics_are_stable_across_hash_seeds(self):
        project, overlay = self.PROJECT.encode("utf-8"), self.OVERLAY.encode("utf-8")
        bad_fields = (b'benchmark_evidence_url = "https://"\n',
                      b'license_evidence_url = "https://"\n',
                      b'test_evidence_url = "https://"\n')
        observed = []
        for fields in (bad_fields, tuple(reversed(bad_fields))):
            for seed in range(1, 13):
                result = self.run_raw_cli(project, overlay + b"".join(fields), str(seed))
                if os.environ.get("M3_INTAKE_TRACE") == "1":
                    print(f"INTAKE caller=test callee=main case=optional_order seed={seed} phase=exit code={result.returncode} diagnostic={result.stderr.strip()!r}", flush=True)
                self.assertEqual(2, result.returncode, result.stderr)
                self.assertEqual("", result.stdout)
                observed.append(result.stderr)
        expected = "M3 donor catalogue error: known: benchmark_evidence_url must be an https URL\n"
        self.assertEqual([expected] * 24, observed)

    def test_required_status_evidence_still_precedes_optional_fields(self):
        overlay = (self.OVERLAY.replace('"candidate"', '"reviewed"')
                   + 'benchmark_evidence_url = "https://"\n')
        result = self.run_raw_cli(self.PROJECT.encode("utf-8"), overlay.encode("utf-8"), "7")
        self.assertEqual(2, result.returncode, result.stderr)
        self.assertEqual("M3 donor catalogue error: known: review_evidence_url is required for this status\n", result.stderr)
        self.assertEqual("", result.stdout)


if __name__ == "__main__":
    unittest.main()
