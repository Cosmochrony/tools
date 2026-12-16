"""Offline regression tests for the mandatory publication gate.

Temporary fixtures are unique and deliberately retained. Every CLI test replaces
the Zenodo client with a sentinel; no request or deposition can be made.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

TOOLS = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(TOOLS))
import zenodo_publish as publisher


PASS_CHECKER = """
import sys
def check(paper_dir, deposit=False):
    assert deposit is True
    print('full checker stdout')
    print('full checker stderr', file=sys.stderr)
    return {'info': {'pages': 3}, 'problems': [], 'notes': ['a recorded note']}
"""

RUNNER = """
import runpy, sys
script, paper, *flags = sys.argv[1:]
loaded = runpy.run_path(script, run_name='publisher_under_test')
def boundary(*args, **kwargs):
    raise SystemExit('NETWORK_BOUNDARY_REACHED')
loaded['main'].__globals__['ZenodoClient'] = boundary
sys.argv = [script, paper, *flags]
loaded['main']()
"""


class PublicationGate(unittest.TestCase):
    def fixture(self, checker=PASS_CHECKER):
        root = Path(tempfile.mkdtemp(prefix="d15-gate-")).resolve()
        tools = root / "tools"
        tools.mkdir()
        script = tools / "zenodo_publish.py"
        shutil.copy2(TOOLS / script.name, script)
        if checker is not None:
            (tools / "predeposit_check.py").write_text(checker, encoding="utf-8")
        paper = root / "paper"
        (paper / "tex").mkdir(parents=True)
        (paper / "out").mkdir()
        (paper / "tex" / "Main.tex").write_text(
            "\\title{A test paper}\n\\begin{document}\n"
            "\\begin{abstract}An ordinary abstract.\\end{abstract}\n"
            "\\keywords{first, second}\n\\end{document}\n", encoding="utf-8",
        )
        (paper / "zenodo.json").write_text(json.dumps({
            "main_tex": "tex/Main.tex", "version": "1.0", "zenodo_id": 123,
        }), encoding="utf-8")
        (paper / "out" / "Main.pdf").write_bytes(b"not uploaded")
        return root, script, paper

    def cli(self, checker=PASS_CHECKER, flags=(), isolated=True, block_reports=False):
        root, script, paper = self.fixture(checker)
        if block_reports:
            (root / ".codex").write_text("a file prevents log creation", encoding="utf-8")
        command = [sys.executable]
        if isolated:
            command.append("-I")
        command.extend(["-B", "-c", RUNNER, str(script), str(paper), *flags])
        env = {k: os.environ[k] for k in ("PATH", "TMPDIR", "SYSTEMROOT") if k in os.environ}
        env["ZENODO_TOKEN"] = "offline-sentinel-token"
        completed = subprocess.run(command, cwd=root, env=env, capture_output=True, text=True, timeout=20)
        logs = list((root / ".codex" / "predeposit-checks").glob("*.json"))
        report = json.loads(logs[0].read_text()) if logs else None
        return root, completed, report

    def assert_stopped(self, checker, expected, **kwargs):
        root, completed, report = self.cli(checker, **kwargs)
        self.assertNotEqual(completed.returncode, 0)
        self.assertNotIn("NETWORK_BOUNDARY_REACHED", completed.stdout + completed.stderr)
        self.assertIn(expected, completed.stderr)
        return root, completed, report

    def test_isolated_mode_loads_the_sibling_checker_and_preserves_its_output(self):
        root, completed, report = self.cli()
        self.assertIn("NETWORK_BOUNDARY_REACHED", completed.stderr)
        self.assertIn("Pre-deposit checks: PASS", completed.stdout)
        self.assertEqual(report["status"], "PASS")
        self.assertEqual(report["stdout"], "full checker stdout\n")
        self.assertEqual(report["stderr"], "full checker stderr\n")
        self.assertEqual(report["result"]["notes"], ["a recorded note"])
        self.assertEqual(report["result"]["info"], {"pages": 3})
        self.assertEqual(report["checker_sha256"], hashlib.sha256(
            (root / "tools" / "predeposit_check.py").read_bytes()).hexdigest())
        self.assertEqual(report["publisher_sha256"], hashlib.sha256(
            (root / "tools" / "zenodo_publish.py").read_bytes()).hexdigest())

    def test_missing_checker_stops_before_network_in_both_modes(self):
        for isolated in (False, True):
            with self.subTest(isolated=isolated):
                _, _, report = self.assert_stopped(None, "checks unavailable", isolated=isolated)
                self.assertEqual(report["status"], "UNAVAILABLE")

    def test_checker_import_failure_stops_metadata_updates_too(self):
        _, _, report = self.assert_stopped(
            "raise ImportError('missing checker dependency')\n", "missing checker dependency", flags=("--update",),
        )
        self.assertEqual(report["error"]["type"], "ImportError")

    def test_checker_runtime_failure_preserves_diagnostics(self):
        source = "def check(*a, **k):\n print('before crash')\n raise RuntimeError('checker crashed')\n"
        _, _, report = self.assert_stopped(source, "checker crashed")
        self.assertEqual(report["stdout"], "before crash\n")

    def test_checker_system_exit_zero_is_not_a_successful_check(self):
        _, _, report = self.assert_stopped("def check(*a, **k):\n raise SystemExit(0)\n", "checks unavailable")
        self.assertEqual(report["error"]["type"], "SystemExit")

    def test_malformed_result_cannot_pass(self):
        for result in ("None", "{}", "{'problems': '', 'notes': []}", "{'problems': [], 'notes': None}"):
            with self.subTest(result=result):
                _, _, report = self.assert_stopped(
                    f"def check(*a, **k):\n return {result}\n", "checks unavailable",
                )
                self.assertEqual(report["status"], "UNAVAILABLE")

    def test_reported_problems_stop_before_network(self):
        source = "def check(*a, **k):\n return {'problems': ['wrong version'], 'notes': ['keep note']}\n"
        _, completed, report = self.assert_stopped(source, "Refusing to deposit")
        self.assertEqual(report["status"], "FAIL")
        self.assertEqual(report["result"]["problems"], ["wrong version"])
        self.assertIn("wrong version", completed.stdout)

    def test_a_passing_check_without_a_saved_report_still_stops(self):
        self.assert_stopped(PASS_CHECKER, "cannot save", block_reports=True)

    def test_explicit_legacy_bypass_is_recorded_as_skipped(self):
        _, completed, report = self.cli(None, flags=("--skip-checks",))
        self.assertIn("NETWORK_BOUNDARY_REACHED", completed.stderr)
        self.assertEqual(report["status"], "SKIPPED")
        self.assertNotIn("Pre-deposit checks: PASS", completed.stdout)

    def test_dry_run_does_not_run_the_gate_or_create_a_report(self):
        _, completed, report = self.cli(None, flags=("--dry-run",))
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertIsNone(report)
        self.assertNotIn("NETWORK_BOUNDARY_REACHED", completed.stdout + completed.stderr)

    def test_path_loader_does_not_trust_a_cached_same_named_module(self):
        with mock.patch.dict(sys.modules, {"predeposit_check": object()}):
            check = publisher.load_predeposit_check()
        self.assertEqual(Path(check.__code__.co_filename).resolve(), TOOLS / "predeposit_check.py")


if __name__ == "__main__":
    unittest.main()
