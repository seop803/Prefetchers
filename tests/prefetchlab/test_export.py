"""Exporter tests: copy layout, raw files, index, refusal to replace foreign dirs."""

import json
import tempfile
import unittest
from pathlib import Path

from lab.config import ConfigError, load_local
from lab.exporter import MARKER, export_experiment
from tests.prefetchlab.test_phase4 import synth_rows, write_results


class TestExport(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.root = Path(self._t.name)
        self.res = self.root / "results" / "SYN"
        write_results(self.res, synth_rows())
        raw = self.root / "raw" / "no__410"
        raw.mkdir(parents=True)
        (raw / "stdout.log").write_text("out")
        (raw / "stderr.log").write_text("")
        (raw / "stats.json").write_text("{}")
        man = json.loads((self.res / "manifest.json").read_text())
        man.update({"experiment": "SYN", "raw_dirs": {"no__410.bwaves-945B": str(raw)},
                    "jobs_done": 35, "jobs_total": 36})
        (self.res / "manifest.json").write_text(json.dumps(man))
        self.dest_root = self.root / "export"

    def tearDown(self):
        self._t.cleanup()

    def test_export_layout_and_index(self):
        dest = export_experiment(self.res, self.dest_root)
        self.assertEqual(dest, self.dest_root / "SYN")
        for f in ("summary.csv", "manifest.json", MARKER, "raw/no__410.bwaves-945B/stdout.log",
                  "raw/no__410.bwaves-945B/stats.json"):
            self.assertTrue((dest / f).is_file(), f)
        self.assertFalse((dest / "raw/no__410.bwaves-945B/stderr.log").exists())  # empty skipped
        idx = (self.dest_root / "INDEX.md").read_text()
        self.assertIn("`SYN`", idx)
        self.assertIn("35/36", idx)
        self.assertIn("`bop`", idx)  # best geomean
        # Re-export replaces own dir; user files next to it survive.
        (self.dest_root / "my_notes.txt").write_text("keep")
        export_experiment(self.res, self.dest_root)
        self.assertEqual((self.dest_root / "my_notes.txt").read_text(), "keep")
        self.assertFalse(any(p.name.startswith(".tmp-") for p in self.dest_root.iterdir()))

    def test_refuses_foreign_dir(self):
        (self.dest_root / "SYN").mkdir(parents=True)
        (self.dest_root / "SYN" / "user.txt").write_text("x")
        with self.assertRaises(ConfigError):
            export_experiment(self.res, self.dest_root)
        self.assertTrue((self.dest_root / "SYN" / "user.txt").is_file())

    def test_local_export_dir(self):
        f = self.root / "l.yaml"
        f.write_text('export_dir: "/mnt/d/some dir/experiments"\n')
        self.assertEqual(str(load_local(f).export_dir), "/mnt/d/some dir/experiments")
        f.write_text("make_jobs: 2\n")
        self.assertIsNone(load_local(f).export_dir)


if __name__ == "__main__":
    unittest.main()
