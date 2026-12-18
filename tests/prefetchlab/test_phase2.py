"""PrefetchLab Phase 2 tests (queue/runner) using a fake simulator. No real simulations."""

import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

from lab import scheduler as sq
from lab.config import ConfigError, LocalConfig, parse_plan
from lab.runner import Runner, job_priority, parse_duration, prepare_jobs

# Behaviour comes from the trace file content, overridable by FAKE_MODE:
#   ok[:secs]  -> print marker, exit 0      fail -> exit 3
#   nomarker   -> exit 0 without marker     sleep:N -> sleep N then ok
#   flaky:<f>  -> fail the first time (creates <f>), then ok
FAKE_SIM = r'''#!/usr/bin/env python3
import os, sys, time
args = sys.argv[1:]
trace = args[-1]
for a in args:
    if a.startswith("--json="):
        open(a.split("=", 1)[1], "w").write("{}")
mode = os.environ.get("FAKE_MODE") or open(trace).read().strip()
kind, _, arg = mode.partition(":")
print("fake champsim", " ".join(args), flush=True)
print("fake stderr line", file=sys.stderr)
if kind == "fail":
    sys.exit(3)
if kind == "flaky":
    if not os.path.exists(arg):
        open(arg, "w").close(); sys.exit(4)
if kind in ("ok", "sleep") and arg:
    time.sleep(float(arg))
if kind != "nomarker":
    print("\nChampSim completed all CPUs\n")
'''


class Base(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.dir = Path(self._t.name)
        self.sim = self.dir / "fakesim"
        self.sim.write_text(FAKE_SIM)
        self.sim.chmod(0o755)
        self.q = sq.Queue(self.dir / "state" / "q.db")
        os.environ.pop("FAKE_MODE", None)

    def tearDown(self):
        os.environ.pop("FAKE_MODE", None)
        self.q.close()
        self._t.cleanup()

    def specs(self, modes: dict, exp="T", prefetchers=("no", "bop"), warmup=10):
        """modes: workload -> fake behaviour. Returns registered JobSpecs."""
        plan = parse_plan({"experiment": {"id": exp}, "simulation": {"warmup": warmup, "simulation": 20},
                           "prefetchers": list(prefetchers), "workloads": list(modes)})
        out = []
        for job in plan.jobs():
            t = self.dir / f"{job.workload}.trace"
            t.write_text(modes[job.workload])
            out.append(sq.JobSpec(exp, job.job_id, job.prefetcher, job.module, job.workload, str(t),
                                  sq.trace_fingerprint(t), f"bh-{job.prefetcher}", str(self.sim),
                                  warmup, 20, job_priority(plan, job.prefetcher, job.workload),
                                  {"cores": 1}))
        return out

    def register(self, specs, max_attempts=1, exp="T"):
        self.q.register(exp, "plan.yaml", {}, specs, max_attempts)

    def runner(self, exp="T", **kw):
        kw.setdefault("workers", 2)
        kw.setdefault("poll_s", 0.05)
        kw.setdefault("kill_grace_s", 2)
        return Runner(self.q, exp, self.dir / "raw", log=lambda *a: None, **kw)

    def status(self, exp="T"):
        return {r["job_id"]: r for r in self.q.jobs(exp)}


class TestRun(Base):
    def test_normal_completion_and_outputs(self):
        self.register(self.specs({"429.mcf-217B": "ok", "470.lbm-1274B": "ok"}))
        res = self.runner().run()
        self.assertEqual(res["DONE"], 4)
        for r in self.q.jobs("T"):
            d = Path(r["out_dir"])
            self.assertIn(b"completed all CPUs", (d / "stdout.log").read_bytes())
            self.assertIn(b"fake stderr", (d / "stderr.log").read_bytes())
            self.assertNotIn(b"fake stderr", (d / "stdout.log").read_bytes())
            self.assertTrue((d / "stats.json").is_file() and (d / "job.json").is_file())
            self.assertIsNotNone(r["duration"])

    def test_order_baseline_first_workload_major(self):
        self.register(self.specs({"429.mcf-217B": "ok", "470.lbm-1274B": "ok"},
                                 prefetchers=("bop", "spp", "no")))
        self.runner(workers=1).run()
        order = [r["job_id"] for r in sorted(self.q.jobs("T"), key=lambda r: r["started_at"])]
        self.assertEqual(order, ["no__429.mcf-217B", "bop__429.mcf-217B", "spp__429.mcf-217B",
                                 "no__470.lbm-1274B", "bop__470.lbm-1274B", "spp__470.lbm-1274B"])

    def test_failure_retry_and_reset(self):
        flag = self.dir / "flaky.flag"
        self.register(self.specs({"429.mcf-217B": "fail", "470.lbm-1274B": f"flaky:{flag}"},
                                 prefetchers=("no",)), max_attempts=2)
        res = self.runner().run()
        s = self.status()
        self.assertEqual((s["no__429.mcf-217B"]["status"], s["no__429.mcf-217B"]["attempts"]), (sq.FAILED, 2))
        self.assertEqual(s["no__429.mcf-217B"]["returncode"], 3)
        self.assertEqual(s["no__470.lbm-1274B"]["status"], sq.DONE)
        self.assertEqual(res["FAILED"], 1)
        self.assertEqual(self.q.reset_failed("T"), 1)
        self.assertEqual(self.status()["no__429.mcf-217B"]["status"], sq.PENDING)

    def test_missing_marker_is_failure(self):
        self.register(self.specs({"429.mcf-217B": "nomarker"}, prefetchers=("no",)))
        self.runner().run()
        r = self.status()["no__429.mcf-217B"]
        self.assertEqual((r["status"], r["error"]), (sq.FAILED, "completion marker missing"))

    def test_resume_skips_done(self):
        specs = self.specs({"429.mcf-217B": "ok"})
        self.register(specs)
        self.runner().run()
        before = {k: r["started_at"] for k, r in self.status().items()}
        self.register(specs)  # same identity -> kept DONE
        self.runner().run()
        after = {k: r["started_at"] for k, r in self.status().items()}
        self.assertEqual(before, after)

    def test_identity_change_creates_new_jobs(self):
        self.register(self.specs({"429.mcf-217B": "ok"}))
        self.runner().run()
        self.register(self.specs({"429.mcf-217B": "ok"}, warmup=11))
        self.assertEqual(self.q.counts("T")[sq.PENDING], 2)
        self.assertEqual(len(self.q.jobs("T", active_only=False)), 4)


class TestInterrupt(Base):
    def test_hard_stop_then_resume(self):
        self.register(self.specs({"429.mcf-217B": "ok"}))
        os.environ["FAKE_MODE"] = "sleep:30"
        r = self.runner()
        threading.Timer(0.5, lambda: setattr(r, "hard_stop", True)).start()
        t0 = time.monotonic()
        res = r.run()
        self.assertLess(time.monotonic() - t0, 10)
        self.assertEqual(res[sq.INTERRUPTED], 2)
        self.assertTrue(all(j["attempts"] == 0 for j in self.q.jobs("T")))
        os.environ.pop("FAKE_MODE")
        self.assertEqual(self.runner().run()["DONE"], 2)

    def test_first_ctrl_c_drains(self):
        self.register(self.specs({"429.mcf-217B": "ok:0.5", "470.lbm-1274B": "ok:0.5"}))
        r = self.runner(workers=1)
        threading.Timer(0.2, r._on_sigint).start()
        res = r.run()
        self.assertEqual((res["DONE"], res["PENDING"]), (1, 3))
        self.assertEqual(res["drain_reason"], "Ctrl+C")

    def test_dead_runner_recovery(self):
        self.register(self.specs({"429.mcf-217B": "ok"}, prefetchers=("no",)))
        dead = subprocess.Popen([sys.executable, "-c", "pass"])
        dead.wait()
        key = self.q.jobs("T")[0]["job_key"]
        self.q.db.execute("INSERT INTO runners VALUES('dead','T',?,?,?,?)",
                          (__import__("socket").gethostname(), dead.pid, time.time(), time.time()))
        self.assertTrue(self.q.claim(key, "dead"))
        res = self.runner().run()
        self.assertEqual(res["DONE"], 1)

    def test_duplicate_runner_rejected(self):
        self.register(self.specs({"429.mcf-217B": "ok"}, prefetchers=("no",)))
        rid = self.q.acquire_runner("T")  # this process, fresh heartbeat -> alive
        self.assertIsNotNone(rid)
        self.assertIsNone(self.q.acquire_runner("T"))
        with self.assertRaises(RuntimeError):
            self.runner().run()
        key = self.q.jobs("T")[0]["job_key"]
        self.assertTrue(self.q.claim(key, rid))
        self.assertFalse(self.q.claim(key, "other"))
        self.q.release_runner(rid)


class TestBudget(Base):
    def test_hard_deadline_kills(self):
        self.register(self.specs({"429.mcf-217B": "sleep:30"}, prefetchers=("no",)))
        t0 = time.monotonic()
        res = self.runner(budget_s=1.0, drain_margin_s=0).run()
        self.assertLess(time.monotonic() - t0, 10)
        self.assertEqual(res[sq.INTERRUPTED], 1)
        self.assertEqual(res["drain_reason"], "hard deadline")

    def test_estimate_blocks_new_jobs(self):
        self.register(self.specs({"429.mcf-217B": "ok"}, prefetchers=("no",)))
        self.q.estimate = lambda row: 100.0
        res = self.runner(budget_s=10).run()
        self.assertEqual((res[sq.PENDING], res["drain_reason"]), (1, "budget"))

    def test_unestimated_respects_margin(self):
        self.register(self.specs({"429.mcf-217B": "ok"}, prefetchers=("no",)))
        res = self.runner(budget_s=10, drain_margin_s=20).run()
        self.assertEqual(res[sq.PENDING], 1)

    def test_estimate_from_history(self):
        self.register(self.specs({"429.mcf-217B": "ok:0.2"}))
        self.runner().run()
        row = self.q.jobs("T")[0]
        est = self.q.estimate(row)
        self.assertTrue(est is not None and est >= 0.2)

    def test_parse_duration(self):
        self.assertEqual(parse_duration("36h"), 36 * 3600)
        self.assertEqual(parse_duration("90m"), 5400)
        self.assertEqual(parse_duration(1.5), 5400)
        for bad in ("abc", "0h", "-1h"):
            with self.assertRaises(ConfigError):
                parse_duration(bad)


class TestPrepare(Base):
    def test_missing_traces_rejected(self):
        plan = parse_plan({"experiment": {"id": "X"}, "simulation": {"warmup": 1, "simulation": 1},
                           "prefetchers": ["no"], "workloads": ["429.mcf-217B"]})
        with self.assertRaises(ConfigError):
            prepare_jobs(plan, LocalConfig(trace_root=self.dir), builder=None)

    def test_job_key_identity(self):
        a = self.specs({"429.mcf-217B": "ok"})[0]
        b = sq.JobSpec(**{**a.__dict__, "build_hash": "other"})
        c = sq.JobSpec(**{**a.__dict__, "exe": "/elsewhere"})
        self.assertNotEqual(a.job_key, b.job_key)
        self.assertEqual(a.job_key, c.job_key)


if __name__ == "__main__":
    unittest.main()
