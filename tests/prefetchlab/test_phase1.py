"""PrefetchLab Phase 1 tests. Run: python3 -m unittest discover -s tests/prefetchlab -t ."""

import hashlib
import json
import tempfile
import textwrap
import unittest
from pathlib import Path

import yaml

from lab.builder import Builder, BuildError, build_spec, make_config, source_fingerprint
from lab.config import REPO_ROOT, ConfigError, LocalConfig, load_local, load_plan, parse_plan

EXP = REPO_ROOT / "experiments"


def plan_dict(**over):
    d = {
        "experiment": {"id": "T"},
        "simulation": {"warmup": 1, "simulation": 2, "cores": 1},
        "prefetchers": ["no", "bop"],
        "workloads": ["429.mcf-217B"],
    }
    for k, v in over.items():
        d[k] = v
    return d


class TestPlans(unittest.TestCase):
    def test_presets_job_counts(self):
        for name, n in (("smoke", 4), ("pilot", 18), ("EXP-001", 36)):
            with self.subTest(name=name):
                self.assertEqual(len(load_plan(EXP / f"{name}.yaml").jobs()), n)

    def test_preset_values(self):
        p = load_plan(EXP / "EXP-001.yaml")
        self.assertEqual((p.warmup, p.simulation), (50_000_000, 200_000_000))
        self.assertEqual(p.modules(), ["no", "next_line", "ip_stride", "va_ampm_lite", "spp_dev", "bop"])

    def test_no_is_string(self):
        quoted = yaml.safe_load('prefetchers: ["no", bop]')["prefetchers"]
        bare = yaml.safe_load("prefetchers: [no, bop]")["prefetchers"]
        self.assertIs(bare[0], False)  # documents the YAML pitfall
        for lst in (quoted, bare):
            self.assertEqual(parse_plan(plan_dict(prefetchers=lst)).prefetchers, ["no", "bop"])

    def test_matrix(self):
        p = parse_plan(plan_dict(workloads=["429.mcf-217B", "470.lbm-1274B"]))
        ids = [j.job_id for j in p.jobs()]
        self.assertEqual(len(ids), 4)
        self.assertEqual(len(set(ids)), 4)
        self.assertIn("no__470.lbm-1274B", ids)

    def test_invalid_rejected(self):
        bad = [
            plan_dict(prefetchers=["no", "nope"]),
            plan_dict(prefetchers=["bop", "bop"]),
            plan_dict(workloads=["999.fake"]),
            plan_dict(workloads=["429.mcf-217B", "429.mcf-217B"]),
            plan_dict(prefetchers=[]),
            plan_dict(prefetchers=[True]),
            plan_dict(simulation={"warmup": -1, "simulation": 2}),
            plan_dict(simulation={"warmup": 1, "simulation": 0}),
            plan_dict(simulation={"warmup": 1, "simulation": "5M"}),
            plan_dict(simulation={"warmup": 1, "simulation": True}),
            plan_dict(simulation={"warmup": 1, "simulation": 2, "cores": 2}),
            plan_dict(execution={"workers": 0}),
            plan_dict(execution={"budget_hours": -3}),
            plan_dict(experiment={}),
        ]
        for d in bad:
            with self.subTest(d=d), self.assertRaises(ConfigError):
                parse_plan(d)

    def test_local_missing_traces_ok(self):
        with tempfile.TemporaryDirectory() as t:
            f = Path(t) / "l.yaml"
            f.write_text(f"trace_root: {t}\ntraces:\n  429.mcf-217B: x.xz\n")
            local = load_local(f)
            self.assertIsNone(local.trace_path("429.mcf-217B"))
            (Path(t) / "x.xz").write_text("")
            (Path(t) / "470.lbm-1274B.champsimtrace.xz").write_text("")
            self.assertIsNotNone(local.trace_path("429.mcf-217B"))
            self.assertIsNotNone(local.trace_path("470.lbm-1274B"))
            f.write_text("traces:\n  bogus: a\n")
            with self.assertRaises(ConfigError):
                load_local(f)


FAKE_CONFIG = {"executable_name": "champsim", "L2C": {"prefetcher": "bop", "sets": 1024}, "LLC": {"sets": 2048}}


def make_fake_repo(root: Path, configure_ok=True, make_creates_exe=True):
    (root / "src").mkdir()
    (root / "src" / "main.cc").write_text("int main(){}\n")
    (root / "research").mkdir()
    (root / "research" / "notes.md").write_text("notes\n")
    (root / "champsim_config.json").write_text(json.dumps(FAKE_CONFIG))
    (root / "config.sh").write_text(f"import sys\nsys.exit({0 if configure_ok else 1})\n")
    recipe = "\tmkdir -p $(BIN_ROOT)\n"
    if make_creates_exe:
        recipe += "\tprintf '#!/bin/sh\\n' > $(BIN_ROOT)/champsim-no && chmod +x $(BIN_ROOT)/champsim-no\n"
    (root / "Makefile").write_text("all:\n" + recipe)


class TestBuild(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.root = Path(self._t.name) / "repo"
        self.root.mkdir()
        self.local = LocalConfig(output_dir=Path(self._t.name) / "out", make_jobs=1)

    def tearDown(self):
        self._t.cleanup()

    def spec(self, pf="no"):
        return build_spec(pf, repo_root=self.root, compiler="test-cc")

    def test_hash_stable(self):
        make_fake_repo(self.root)
        self.assertEqual(self.spec().build_hash, self.spec().build_hash)
        self.assertNotEqual(self.spec("no").build_hash, self.spec("bop").build_hash)

    def test_hash_invalidation(self):
        make_fake_repo(self.root)
        h0 = self.spec().build_hash
        (self.root / "research" / "notes.md").write_text("changed\n")
        self.assertEqual(self.spec().build_hash, h0, "research edits must not invalidate")
        (self.root / "src" / "main.cc").write_text("int main(){return 1;}\n")
        h1 = self.spec().build_hash
        self.assertNotEqual(h1, h0, "source edits must invalidate")
        (self.root / "src" / "new.h").write_text("//untracked\n")
        h2 = self.spec().build_hash
        self.assertNotEqual(h2, h1, "new files must invalidate")
        cfg = dict(FAKE_CONFIG, LLC={"sets": 4096})
        (self.root / "champsim_config.json").write_text(json.dumps(cfg))
        self.assertNotEqual(self.spec().build_hash, h2, "config edits must invalidate")
        self.assertNotEqual(build_spec("no", repo_root=self.root, compiler="other").build_hash,
                            self.spec().build_hash, "compiler change must invalidate")

    def test_original_config_preserved(self):
        real = REPO_ROOT / "champsim_config.json"
        before = hashlib.sha256(real.read_bytes()).hexdigest()
        orig = json.loads(real.read_text())
        cfg = make_config("stride", real)
        self.assertEqual(hashlib.sha256(real.read_bytes()).hexdigest(), before)
        self.assertEqual(cfg["L2C"]["prefetcher"], "ip_stride")
        diff = {k for k in orig if orig[k] != cfg[k]}
        self.assertLessEqual(diff, {"L2C", "executable_name"})
        orig["L2C"].pop("prefetcher"), cfg["L2C"].pop("prefetcher")
        self.assertEqual(orig["L2C"], cfg["L2C"])

    def test_successful_build_published(self):
        make_fake_repo(self.root)
        (self.root / "_configuration.mk").write_text("user\n")
        b, s = Builder(self.local, self.root), self.spec()
        d = b.build(s)
        self.assertTrue(b.is_built(s))
        for f in ("champsim-no", "config.json", "metadata.json", "build.log"):
            self.assertTrue((d / f).is_file(), f)
        self.assertEqual(json.loads((d / "metadata.json").read_text())["status"], "success")
        self.assertEqual((self.root / "_configuration.mk").read_text(), "user\n")
        # Tampered executable is not trusted.
        (d / "champsim-no").write_text("corrupt")
        self.assertFalse(b.is_built(s))

    def _assert_failed(self, b, s):
        with self.assertRaises(BuildError):
            b.build(s)
        self.assertFalse(b.is_built(s))
        self.assertFalse((self.local.output_dir / "builds" / s.build_hash).exists())
        self.assertTrue(list((self.local.output_dir / "logs").glob("*FAILED.log")))
        self.assertFalse((self.local.output_dir / "state" / "build.lock").exists())

    def test_failed_configure(self):
        make_fake_repo(self.root, configure_ok=False)
        (self.root / "_configuration.mk").write_text("user\n")
        b = Builder(self.local, self.root)
        self._assert_failed(b, self.spec())
        self.assertEqual((self.root / "_configuration.mk").read_text(), "user\n")

    def test_make_without_executable_fails(self):
        make_fake_repo(self.root, make_creates_exe=False)
        b = Builder(self.local, self.root)
        self._assert_failed(b, self.spec())

    def test_real_repo_fingerprint_runs(self):
        self.assertEqual(len(source_fingerprint()), 64)


if __name__ == "__main__":
    unittest.main()
