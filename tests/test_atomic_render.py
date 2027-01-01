"""Regression tests of the Makefile publication boundary, using a test-only renderer."""
# Contribution authored for structured-text-tools under its existing CC BY 4.0 terms.
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(os.environ.get("RENDER_TEST_ROOT", Path(__file__).resolve().parents[1]))
TARGETS = ("README.md", "sql-based.md")
ORIGINAL = b"previous validated document\n"
OUTPUT = b"# complete rendered output\n"
STUB = r'''#!/usr/bin/env python3
import hashlib, json, os, pathlib, sys
template, data = sys.argv[1:]
target = pathlib.Path(template.removesuffix(".jinja"))
prior = target.read_bytes() if target.is_file() else None
mode = os.environ.get("RENDER_STUB_MODE", "success")
fail = mode == "fail" or mode == "fail-sql" and target.name == "sql-based.md"
with open("trace.jsonl","a",encoding="utf-8") as log:
    log.write(json.dumps({"phase":"renderer_entry","template":template,"data":data,
        "target":target.name,"prior_bytes":None if prior is None else len(prior),
        "prior_sha256":None if prior is None else hashlib.sha256(prior).hexdigest(),
        "fail":fail},sort_keys=True)+"\n")
if fail:
    sys.stdout.write("partial output\n")
    sys.stdout.flush()
    print("renderer fixture deliberate failure",file=sys.stderr)
    sys.exit(23)
if mode == "late-directory":
    target.unlink()
    target.mkdir()
    (target / "witness.txt").write_bytes(b"independent directory")
elif mode in ("late-symlink", "late-symlink-directory", "stage-symlink"):
    victim = pathlib.Path("victim-" + target.name).resolve()
    if mode == "late-symlink-directory":
        victim.mkdir()
        (victim / "witness.txt").write_bytes(b"independent directory")
    else:
        victim.write_bytes(b"independent file")
    alias = next(pathlib.Path(".").glob("." + target.name + ".render.*/output")) if mode == "stage-symlink" else target
    alias.unlink()
    alias.symlink_to(victim)
sys.stdout.write("# complete rendered output\n")
'''
# Keep the test compatible with Python 3.8, although fixture runs in the local host.
STUB = STUB.replace('template.removesuffix(".jinja")', 'template[:-len(".jinja")]')

class AtomicRenderTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        shutil.copyfile(ROOT / "Makefile", self.root / "Makefile")
        for name in ("README.md.jinja","sql-based.md.jinja","macros.md.jinja",
                     "data/projects.toml","data/sql-based.toml"):
            p = self.root / name; p.parent.mkdir(parents=True,exist_ok=True)
            p.write_text("fixture\n",encoding="utf-8")
        stub = self.root / "render-template.py"
        stub.write_text(STUB,encoding="utf-8"); stub.chmod(0o755)
        for name in TARGETS:
            p = self.root / name; p.write_bytes(ORIGINAL); p.chmod(0o640)

    def run_make(self, *args, mode="success"):
        env = dict(os.environ, RENDER_STUB_MODE=mode)
        # Isolate fixture from inherited make flags and ensure predictable new-file mode.
        for key in ("MAKEFLAGS","MFLAGS","MAKEOVERRIDES","MAKELEVEL"):
            env.pop(key,None)
        result = subprocess.run(["sh","-c",'umask 022; exec make "$@"',"sh",*args],
                                cwd=self.root,env=env,capture_output=True,text=True)
        if os.environ.get("RENDER_TEST_TRACE") == "1":
            for line in (self.root/"trace.jsonl").read_text().splitlines() if (self.root/"trace.jsonl").exists() else []:
                print("RENDER_TRACE",self._testMethodName,line,flush=True)
            print("MAKE_RESULT",self._testMethodName,"args="+repr(args),
                  "exit="+str(result.returncode),"stderr="+repr(result.stderr.strip()),flush=True)
        return result
    def no_stage(self):
        self.assertEqual([],sorted(p.name for p in self.root.glob(".*.render.*")))
    def test_success_exact_bytes_and_mode_both_targets(self):
        r=self.run_make("-B","README.md","sql-based.md")
        self.assertEqual(r.returncode,0,r.stderr)
        for name in TARGETS:
            p=self.root/name; self.assertEqual(p.read_bytes(),OUTPUT)
            self.assertEqual(stat.S_IMODE(p.stat().st_mode),0o640)
        self.no_stage()
    def test_failure_preserves_each_existing_target_and_inode(self):
        for name in TARGETS:
            with self.subTest(name=name):
                p=self.root/name
                inode=p.stat().st_ino
                r=self.run_make("-B",name,mode="fail")
                self.assertNotEqual(r.returncode,0)
                self.assertEqual(p.read_bytes(),ORIGINAL)
                self.assertEqual(p.stat().st_ino,inode)
                self.assertEqual(stat.S_IMODE(p.stat().st_mode),0o640)
                self.no_stage()
    def test_failure_does_not_create_absent_target(self):
        p=self.root/"README.md";p.unlink()
        r=self.run_make("-B","README.md",mode="fail")
        self.assertNotEqual(r.returncode,0)
        self.assertFalse(p.exists())
        self.no_stage()
    def test_renderer_observes_old_bytes_at_entry(self):
        r=self.run_make("-B","README.md",mode="fail")
        self.assertNotEqual(r.returncode,0)
        event=json.loads((self.root/"trace.jsonl").read_text().splitlines()[0])
        self.assertEqual(event["prior_sha256"],hashlib.sha256(ORIGINAL).hexdigest())
        self.assertEqual(event["prior_bytes"],len(ORIGINAL))
        self.assertEqual((event["template"],event["data"]),("README.md.jinja","data/projects.toml"))
    def test_parallel_distinct_targets_partial_failure_isolated(self):
        r=self.run_make("-B","-j2","-k","all",mode="fail-sql")
        self.assertNotEqual(r.returncode,0)
        self.assertEqual((self.root/"README.md").read_bytes(),OUTPUT)
        self.assertEqual((self.root/"sql-based.md").read_bytes(),ORIGINAL)
        self.no_stage()
    def test_absent_success_honors_umask(self):
        p=self.root/"README.md";p.unlink()
        r=self.run_make("-B","README.md")
        self.assertEqual(r.returncode,0,r.stderr)
        self.assertEqual(p.read_bytes(),OUTPUT)
        self.assertEqual(stat.S_IMODE(p.stat().st_mode),0o644)
        self.no_stage()
    def test_up_to_date_target_is_not_rebuilt(self):
        for p in self.root.rglob("*"):
            if p.is_file():
                os.utime(p,(1000,1000))
        p=self.root/"README.md";os.utime(p,(2000,2000))
        r=self.run_make("README.md",mode="fail")
        self.assertEqual(r.returncode,0,r.stderr)
        self.assertFalse((self.root/"trace.jsonl").exists())
        self.assertEqual(p.read_bytes(),ORIGINAL)
    def test_symlink_output_is_refused_without_following(self):
        p=self.root/"README.md";p.unlink()
        external=self.root/"other.txt";external.write_bytes(ORIGINAL)
        p.symlink_to(external.name)
        r=self.run_make("-B","README.md")
        self.assertNotEqual(r.returncode,0)
        self.assertTrue(p.is_symlink())
        self.assertEqual(external.read_bytes(),ORIGINAL)
        self.no_stage()
    def test_failed_retry_keeps_last_good_result_then_success(self):
        p=self.root/"README.md"
        self.assertEqual(self.run_make("-B","README.md").returncode,0)
        self.assertNotEqual(self.run_make("-B","README.md",mode="fail").returncode,0)
        self.assertEqual(p.read_bytes(),OUTPUT)
        self.assertEqual(self.run_make("-B","README.md").returncode,0)
        self.assertEqual(p.read_bytes(),OUTPUT);self.no_stage()

    def test_late_directory_refused_without_nested_publication(self):
        for name in TARGETS:
            with self.subTest(name=name):
                r = self.run_make("-B", name, mode="late-directory")
                p = self.root / name
                self.assertNotEqual(r.returncode, 0, r.stderr)
                self.assertEqual((p / "witness.txt").read_bytes(), b"independent directory")
                self.assertFalse((p / "output").exists())
                self.no_stage()

    def test_late_symlink_refused_without_replacing_or_following(self):
        for name, mode in zip(TARGETS, ("late-symlink", "late-symlink-directory")):
            with self.subTest(name=name):
                r = self.run_make("-B", name, mode=mode)
                p = self.root / name
                self.assertNotEqual(r.returncode, 0, r.stderr)
                self.assertTrue(p.is_symlink())
                victim = self.root / ("victim-" + name)
                if victim.is_dir():
                    self.assertEqual((victim / "witness.txt").read_bytes(), b"independent directory")
                    self.assertFalse((victim / "output").exists())
                else:
                    self.assertEqual(victim.read_bytes(), b"independent file")
                self.no_stage()

    def test_staged_alias_never_published(self):
        for name in TARGETS:
            with self.subTest(name=name):
                r = self.run_make("-B", name, mode="stage-symlink")
                p = self.root / name
                self.assertNotEqual(r.returncode, 0, r.stderr)
                self.assertFalse(p.is_symlink())
                self.assertEqual(p.read_bytes(), ORIGINAL)
                self.assertEqual((self.root / ("victim-" + name)).read_bytes(), b"independent file")
                self.no_stage()

    def test_exact_destination_when_directory_appears_at_publisher_entry(self):
        # Interpose only at publisher invocation, then execute the actual uv.
        # This tests exact path semantics beyond a pre-publication check.
        real_uv = shutil.which("uv")
        self.assertIsNotNone(real_uv, "uv is the existing renderer runtime")
        bindir = self.root / "bin"
        bindir.mkdir()
        interposer = bindir / "uv"
        interposer.write_text(
            "#!" + sys.executable + "\nimport os, pathlib, sys\n"
            "target = pathlib.Path(sys.argv[-1])\n"
            "target.unlink(); target.mkdir()\n"
            "(target / 'witness.txt').write_bytes(b'independent directory')\n"
            "os.execv(" + repr(real_uv) + ", [" + repr(real_uv) + ", *sys.argv[1:]])\n",
            encoding="utf-8")
        interposer.chmod(0o755)
        with patch.dict(os.environ, {"PATH": str(bindir) + os.pathsep + os.environ["PATH"]}):
            r = self.run_make("-B", "README.md")
        self.assertNotEqual(r.returncode, 0, r.stderr)
        p = self.root / "README.md"
        self.assertEqual((p / "witness.txt").read_bytes(), b"independent directory")
        self.assertFalse((p / "output").exists())
        self.no_stage()

if __name__ == "__main__":
    unittest.main(verbosity=2)
