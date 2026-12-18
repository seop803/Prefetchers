"""Partial runs (prefetcher/workload subsets) and orphan cleanup after a runner dies."""

import os
import socket
import subprocess
import sys
import time
import types
import unittest

from lab import scheduler as sq
from lab.config import ConfigError, parse_plan
from tests.prefetchlab.test_phase2 import Base

import lab  # noqa: F401  (package import for lab.py helpers below)


def _lab_cli():
    import importlib.util
    from pathlib import Path
    spec = importlib.util.spec_from_file_location("lab_cli", Path(__file__).resolve().parents[2] / "lab.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class TestPartial(Base):
    def test_only_selected_jobs_run(self):
        self.register(self.specs({"429.mcf-217B": "ok", "470.lbm-1274B": "ok"},
                                 prefetchers=("no", "stride", "bop")))
        only = lambda r: r["prefetcher"] in ("no", "bop") and r["workload"] == "429.mcf-217B"
        res = self.runner(only=only).run()
        done = {r["job_id"] for r in self.q.jobs("T") if r["status"] == sq.DONE}
        self.assertEqual(done, {"no__429.mcf-217B", "bop__429.mcf-217B"})
        self.assertEqual(res[sq.PENDING], 4)

    def test_selection_parsing_adds_baseline(self):
        cli = _lab_cli()
        plan = parse_plan({"experiment": {"id": "X"}, "simulation": {"warmup": 1, "simulation": 1},
                           "prefetchers": ["no", "stride", "bop"], "workloads": ["429.mcf-217B", "470.lbm-1274B"]})
        ns = types.SimpleNamespace(prefetchers="bop", workloads="429.mcf-217B", no_baseline=False)
        self.assertEqual(cli._selection(ns, plan), ({"bop", "no"}, {"429.mcf-217B"}))
        ns.no_baseline = True
        self.assertEqual(cli._selection(ns, plan)[0], {"bop"})
        self.assertEqual(cli._selection(types.SimpleNamespace(prefetchers=None, workloads=None), plan),
                         (None, None))
        with self.assertRaises(ConfigError):
            cli._selection(types.SimpleNamespace(prefetchers="spp", workloads=None, no_baseline=False), plan)


class TestOrphanCleanup(Base):
    def test_recover_kills_orphaned_simulation(self):
        self.register(self.specs({"429.mcf-217B": "sleep:60"}, prefetchers=("no",)))
        job = self.q.jobs("T")[0]
        env = dict(os.environ, FAKE_MODE="sleep:60")
        proc = subprocess.Popen([str(self.sim), "--json=/dev/null", job["trace_path"]], env=env,
                                start_new_session=True, stdout=subprocess.DEVNULL)
        dead = subprocess.Popen([sys.executable, "-c", "pass"])
        dead.wait()
        self.q.db.execute("INSERT INTO runners VALUES('dead','T',?,?,?,?)",
                          (socket.gethostname(), dead.pid, time.time(), time.time()))
        self.assertTrue(self.q.claim(job["job_key"], "dead"))
        self.q.set_running_info(job["job_key"], proc.pid, "/tmp/x")
        t0 = time.monotonic()
        self.assertEqual(self.q.recover_stale("T"), 1)
        proc.wait(timeout=10)
        self.assertLess(time.monotonic() - t0, 10)
        self.assertEqual(self.q.jobs("T")[0]["status"], sq.INTERRUPTED)

    def test_pid_reuse_guard(self):
        other = subprocess.Popen(["sleep", "30"])
        try:
            self.assertFalse(sq.kill_orphan(other.pid, str(self.sim)))  # different exe: untouched
            self.assertIsNone(other.poll())
        finally:
            other.kill()
            other.wait()


if __name__ == "__main__":
    unittest.main()


class TestLengthOverride(unittest.TestCase):
    def test_parse_and_format_counts(self):
        cli = _lab_cli()
        self.assertEqual(cli.parse_count("200M"), 200_000_000)
        self.assertEqual(cli.parse_count("1.5b"), 1_500_000_000)
        self.assertEqual(cli.parse_count("500K"), 500_000)
        self.assertEqual(cli.parse_count("10_000_000"), 10_000_000)
        self.assertEqual(cli.parse_count("0"), 0)
        for bad in ("abc", "", "1.0000001K", "-5M"):
            with self.assertRaises(ConfigError):
                cli.parse_count(bad)
        self.assertEqual(cli.fmt_count(50_000_000), "50M")
        self.assertEqual(cli.fmt_count(1_500_000), "1500K")
        self.assertEqual(cli.fmt_count(123), "123")

    def test_override_creates_separate_experiment(self):
        from pathlib import Path
        cli = _lab_cli()
        plan_path = Path(__file__).resolve().parents[2] / "experiments" / "smoke.yaml"
        ns = types.SimpleNamespace(plan=plan_path, warmup=None, simulation=None)
        base, _ = cli._load_plan_raw(ns)
        self.assertEqual(base.id, "SMOKE")
        ns.warmup, ns.simulation = "2M", "3M"
        plan, raw = cli._load_plan_raw(ns)
        self.assertEqual((plan.id, plan.warmup, plan.simulation), ("SMOKE-w2M-s3M", 2_000_000, 3_000_000))
        self.assertEqual(raw["simulation"]["warmup"], 2_000_000)
        ns.warmup, ns.simulation = str(base.warmup), None   # same as default -> same experiment
        self.assertEqual(cli._load_plan_raw(ns)[0].id, "SMOKE")
        ns.simulation = "0"
        with self.assertRaises(ConfigError):
            cli._load_plan_raw(ns)


class TestClear(Base):
    def test_reset_unfinished_keeps_done(self):
        self.register(self.specs({"429.mcf-217B": "ok", "470.lbm-1274B": "fail"}, prefetchers=("no",)))
        self.runner().run()
        st = {r["workload"]: r["status"] for r in self.q.jobs("T")}
        self.assertEqual(st, {"429.mcf-217B": sq.DONE, "470.lbm-1274B": sq.FAILED})
        dirs = self.q.reset_unfinished("T")
        self.assertEqual(len(dirs), 1)
        rows = {r["workload"]: r for r in self.q.jobs("T")}
        self.assertEqual(rows["429.mcf-217B"]["status"], sq.DONE)
        self.assertEqual((rows["470.lbm-1274B"]["status"], rows["470.lbm-1274B"]["attempts"]), (sq.PENDING, 0))
        self.assertIsNone(self.q.live_runner("T"))

    def test_delete_experiment(self):
        self.register(self.specs({"429.mcf-217B": "ok"}, prefetchers=("no",)))
        self.runner().run()
        self.assertEqual(self.q.delete_experiment("T"), 1)
        self.assertIsNone(self.q.experiment("T"))
        self.assertEqual(self.q.jobs("T"), [])
        self.q.vacuum()
