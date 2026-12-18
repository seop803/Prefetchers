"""Phase 6 regression tests: Windows-style plan paths and missing-plan handling."""

import os
import subprocess
import sys
import unittest
from pathlib import Path

from lab.config import REPO_ROOT, normalize_path


@unittest.skipIf(os.name == "nt", "path translation applies only inside WSL/Linux")
class NormalizePathTest(unittest.TestCase):
    def test_relative_backslashes(self):
        self.assertEqual(normalize_path(r"experiments\smoke.yaml"), Path("experiments/smoke.yaml"))

    def test_drive_letter(self):
        self.assertEqual(normalize_path(r"D:\runtime aware prefetch research\x.yaml"),
                         Path("/mnt/d/runtime aware prefetch research/x.yaml"))
        self.assertEqual(normalize_path("c:/a/b.yaml"), Path("/mnt/c/a/b.yaml"))

    def test_wsl_unc(self):
        self.assertEqual(normalize_path(r"\\wsl.localhost\Ubuntu\home\u\repo\experiments\a.yaml"),
                         Path("/home/u/repo/experiments/a.yaml"))
        self.assertEqual(normalize_path("//wsl$/Ubuntu/tmp/a.yaml"), Path("/tmp/a.yaml"))

    def test_posix_and_existing_unchanged(self):
        self.assertEqual(normalize_path("experiments/smoke.yaml"), Path("experiments/smoke.yaml"))
        self.assertEqual(normalize_path("/tmp"), Path("/tmp"))


class CliPlanPathTest(unittest.TestCase):
    def _lab(self, *args):
        return subprocess.run([sys.executable, str(REPO_ROOT / "lab.py"), *args], cwd=REPO_ROOT,
                              capture_output=True, text=True, timeout=120)

    def test_missing_plan_is_config_error(self):
        for cmd in ("plan", "run"):
            r = self._lab(cmd, "--plan", "experiments/does-not-exist.yaml", "--no-build") \
                if cmd == "run" else self._lab(cmd, "--plan", "experiments/does-not-exist.yaml")
            self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
            self.assertIn("config error", r.stdout)
            self.assertNotIn("Traceback", r.stderr)

    @unittest.skipIf(os.name == "nt", "path translation applies only inside WSL/Linux")
    def test_backslash_plan_path(self):
        r = self._lab("plan", "--plan", r"experiments\smoke.yaml", "--json")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('"id": "SMOKE"', r.stdout)


if __name__ == "__main__":
    unittest.main()
