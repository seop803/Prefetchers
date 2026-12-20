"""Pipeline status, locking and strict validation. Fake simulator + temporary SQLite only."""

import contextlib
import importlib.machinery
import importlib.util
import io
import json
import os
import signal
import subprocess
import sys
import tempfile
import time
import types
import unittest
from pathlib import Path
from unittest import mock

import yaml

from lab import scheduler as sq
from lab import validator as V
from lab.builder import BuildError, architecture_hash, common_source_fingerprint, make_config
from lab.config import REPO_ROOT, ConfigError, load_plan, parse_plan
from lab.runner import RunnerBusy, experiment_lock
from tests.prefetchlab.test_partial_and_recovery import _lab_cli
from tests.prefetchlab.test_phase3 import FIX, job

WL, WL2 = "429.mcf-217B", "470.lbm-1274B"
PF_LINE = "REQUESTED:      89160 ISSUED:      89160 USEFUL:      29289 USELESS:      26064"
PF_ZERO = "REQUESTED:          0 ISSUED:          0 USEFUL:          0 USELESS:          0"
FAKE_SIM = """#!/usr/bin/env python3
import os, sys
if open(sys.argv[-1]).read() == "fail": sys.exit(3)
with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "calls"), "a") as f: f.write("x")
print(open(__file__ + ".log").read())
print("ChampSim completed all CPUs")
"""


def sim_log(prefetcher, late=True):
    text = (FIX / "smoke_bop_mcf" / "stdout.log").read_text()
    assert PF_LINE in text and "[pf_late=3343]" in text
    if prefetcher == "no":
        text = text.replace(PF_LINE, PF_ZERO).replace("[pf_late=3343]", "[pf_late=0]")
    return text if late else "\n".join(x for x in text.splitlines() if "PREFETCH TIMELINESS" not in x)


class FakeBuilder:
    """Publishes a fake simulator in the real builds/<hash>/ layout."""
    hook = None                # called by build(), i.e. while the runner lock must be held
    common, arch = {}, {}      # per-prefetcher overrides
    late = True

    def __init__(self, local):
        self.root = local.output_dir / "builds"

    def executable(self, spec):
        return self.root / spec.build_hash / spec.executable_name

    def is_built(self, spec):
        return self.executable(spec).is_file()

    def build(self, spec):
        if FakeBuilder.hook:
            FakeBuilder.hook()
        exe, p = self.executable(spec), spec.prefetcher
        exe.parent.mkdir(parents=True)
        Path(f"{exe}.log").write_text(sim_log(p, FakeBuilder.late))
        cfg = {**spec.config, **FakeBuilder.arch.get(p, {})}
        (exe.parent / "config.json").write_text(json.dumps(cfg))
        (exe.parent / "metadata.json").write_text(json.dumps({
            "build_hash": spec.build_hash, "source_fingerprint": f"src-{p}",
            "common_source_fingerprint": FakeBuilder.common.get(p, "common")}))
        exe.write_text(FAKE_SIM)
        exe.chmod(0o755)


@unittest.skipIf(os.name == "nt", "runner needs POSIX signals")
class Pipeline(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.dir = Path(t.name)
        self.cli = _lab_cli()
        FakeBuilder.hook, FakeBuilder.common, FakeBuilder.arch, FakeBuilder.late = None, {}, {}, True
        (self.dir / "traces").mkdir()
        for w in (WL, WL2):
            (self.dir / "traces" / f"{w}.champsimtrace").write_text("ok")
        self.local = self.dir / "local.yaml"
        self.local.write_text(yaml.safe_dump({"trace_root": str(self.dir / "traces"),
                                              "output_dir": str(self.dir / "out"),
                                              "export_dir": str(self.dir / "export")}))
        self.write_plan()
        self.results = self.dir / "research" / "results" / "T"
        for p in (mock.patch.object(self.cli, "REPO_ROOT", self.dir),
                  mock.patch.object(self.cli, "cmd_doctor", lambda a: 0),
                  mock.patch("lab.builder.Builder", FakeBuilder),
                  mock.patch("lab.plotter.plot_all", lambda a, d: {})):
            p.start()
            self.addCleanup(p.stop)

    def write_plan(self, warmup=1_000_000, publish=False, **kw):
        self.plan = self.dir / "plan.yaml"
        self.plan.write_text(yaml.safe_dump({
            "experiment": {"id": "T", "name": "t"}, "simulation": {"warmup": warmup, "simulation": 5_000_000},
            "prefetchers": ["no", "bop"], "workloads": [WL, WL2], "git": {"auto_commit": publish},
            "validation": {"required_metrics": ["pf_issued", "pf_useful", "pf_late"], "require_baseline": True},
            **kw}))

    def lab(self, cmd, *args):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = self.cli.main(["--local", str(self.local), cmd, *args])
        self.out = buf.getvalue()
        return rc

    def weekend(self, *args):
        return self.lab("weekend", "--plan", str(self.plan), "--budget", "1h", *args)

    def queue(self):
        q = sq.Queue(self.dir / "out" / "state" / "prefetchlab.db")
        self.addCleanup(q.close)
        return q

    def doc(self):
        return json.loads((self.results / "validation.json").read_text())


class TestFinalState(Pipeline):
    def test_complete(self):
        self.assertEqual(self.weekend(), 0, None)
        self.assertIn(": COMPLETE |", self.out)
        self.assertTrue((self.dir / "export" / "T" / "report.html").is_file())
        self.assertEqual(self.doc()["included"], 4)

    def test_done_with_validation_error(self):
        FakeBuilder.late = False
        self.assertEqual(self.weekend(), 5)
        self.assertIn("VALIDATION FAILED | done 4/4", self.out)
        self.assertEqual(self.lab("run", "--plan", str(self.plan)), 5)
        self.assertTrue((self.results / "report.html").is_file())  # still written, lists the errors
        self.assertTrue(all(r["status"] == sq.DONE for r in self.queue().jobs("T")))

    def test_done_without_validation_json(self):
        with mock.patch.object(self.cli, "cmd_collect", lambda ns: 0):
            self.assertEqual(self.weekend(), 5)
        self.assertIn("no validation result", self.out)

    def test_stale_validation_json_is_not_reused(self):
        self.assertEqual(self.weekend(), 0)
        before = self.doc()
        with mock.patch.object(self.cli, "cmd_collect", lambda ns: 0):
            self.assertEqual(self.weekend(), 5)
        self.assertIn("belongs to an earlier run", self.out)
        self.assertEqual(self.doc(), before)
        calls = [p.read_text() for p in (self.dir / "out" / "builds").glob("*/calls")]
        self.assertEqual(calls, ["xx", "xx"])           # DONE simulations were not rerun
        self.assertEqual(self.weekend(), 0)             # and stay reusable
        self.assertNotEqual(self.doc()["run_id"], before["run_id"])

    def test_collect_exception(self):
        with mock.patch.object(self.cli, "cmd_collect", side_effect=OSError("disk full")):
            self.assertEqual(self.weekend(), 5)

    def test_report_failure(self):
        with mock.patch("lab.reporter.build_report", side_effect=RuntimeError("boom")):
            self.assertEqual(self.weekend(), 5)
            self.assertIn("POST-PROCESSING FAILED (report)", self.out)
            self.assertEqual(self.lab("run", "--plan", str(self.plan)), 5)

    def test_export_failure(self):
        (self.dir / "export" / "T").mkdir(parents=True)  # foreign dir: export refuses
        self.assertEqual(self.weekend(), 5)
        self.assertIn("POST-PROCESSING FAILED (export)", self.out)

    def test_failed_job(self):
        (self.dir / "traces" / f"{WL2}.champsimtrace").write_text("fail")
        self.assertEqual(self.weekend(), 1)

    def test_no_target_jobs(self):
        self.assertEqual(self.weekend("--prefetchers", ",", "--no-baseline"), 4)
        self.assertIn("NO TARGET JOBS", self.out)

    def test_partial_run_judged_on_selection(self):
        (self.dir / "traces" / f"{WL2}.champsimtrace").write_text("fail")
        self.assertEqual(self.weekend("--workloads", WL), 0)
        self.assertIn("(selected jobs): COMPLETE | done 2/2", self.out)
        self.assertEqual(self.weekend("--workloads", WL2), 1)
        self.assertEqual(self.weekend("--workloads", WL), 0)  # unaffected by the other failures
        self.assertEqual(self.lab("run", "--plan", str(self.plan), "--workloads", WL), 0)

    def test_publish(self):
        self.write_plan(publish=True)
        for effect, rc, text in ((lambda ns: 0, 0, "publish ok"), (lambda ns: 1, 6, "PUBLISH FAILED"),
                                 (RuntimeError("git"), 6, "PUBLISH FAILED")):
            with mock.patch.object(self.cli, "cmd_publish", side_effect=effect) as pub:
                self.assertEqual(self.weekend(), rc)
                self.assertIn(text, self.out)
                self.assertEqual(pub.call_count, 1)

    def test_publish_blocked_by_validation_error(self):
        self.write_plan(publish=True)
        FakeBuilder.late = False
        with mock.patch.object(self.cli, "cmd_publish") as pub:
            self.assertEqual(self.weekend(), 5)
            pub.assert_not_called()
        self.assertIn("publish blocked", self.out)


class TestLock(Pipeline):
    def snapshot(self):
        q = self.queue()
        return ([tuple(r) for r in q.jobs("T", active_only=False)], tuple(q.experiment("T")))

    def test_busy_experiment_is_not_modified(self):
        self.assertEqual(self.weekend(), 0)
        before, builds = self.snapshot(), set((self.dir / "out" / "builds").iterdir())
        self.write_plan(warmup=2_000_000)  # would deactivate every current job
        with experiment_lock(self.queue(), "T"), mock.patch.object(self.cli, "cmd_publish") as pub:
            for args in (("weekend", "--plan", str(self.plan)), ("run", "--plan", str(self.plan)),
                         ("resume", "--experiment", "T"), ("retry", "--experiment", "T"),
                         ("clear", "--experiment", "T", "--all-jobs")):
                self.assertEqual(self.lab(*args), 3, args)
            pub.assert_not_called()
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(set((self.dir / "out" / "builds").iterdir()), builds)

    def test_locked_from_build_to_post_processing(self):
        q, seen = self.queue(), []
        FakeBuilder.hook = lambda: seen.append(("build", q.acquire_runner("T"), q.experiment("T")))
        real = self.cli.cmd_report

        def report(ns):
            seen.append(("report", q.acquire_runner("T"), None))
            return real(ns)
        with mock.patch.object(self.cli, "cmd_report", report):
            self.assertEqual(self.weekend(), 0)
        self.assertEqual(seen, [("build", None, None)] * 2 + [("report", None, None)])
        self.assertIsNone(q.live_runner("T"))

    def test_released_on_build_error_and_signal(self):
        q = self.queue()
        FakeBuilder.hook = mock.Mock(side_effect=BuildError("x"))
        self.assertEqual(self.weekend(), 1)
        self.assertIsNone(q.live_runner("T"))
        self.assertIsNone(q.experiment("T"))
        FakeBuilder.hook = lambda: os.kill(os.getpid(), signal.SIGTERM)
        self.assertEqual(self.weekend(), 4)
        self.assertIsNone(q.live_runner("T"))
        self.assertEqual(signal.getsignal(signal.SIGTERM), signal.SIG_DFL)

    def test_heartbeat_and_stale_recovery(self):
        q = self.queue()
        with mock.patch.object(sq, "HEARTBEAT_STALE_S", 0.5):
            with experiment_lock(q, "T", heartbeat_s=0.05):
                time.sleep(1)  # e.g. a long build: main thread sends no heartbeat itself
                with self.assertRaises(RunnerBusy), experiment_lock(q, "T"):
                    pass
            self.assertIsNotNone(q.acquire_runner("T"))  # never refreshed -> stale
            time.sleep(0.6)
            with experiment_lock(q, "T"):
                pass


class TestStrictValidation(unittest.TestCase):
    RULES = {"required_metrics": ["pf_issued", "pf_useful", "pf_late"], "require_baseline": True}
    INFO = {"source_fingerprint": "s", "common_source_fingerprint": "c", "architecture_sha256": "a"}

    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.dir = Path(t.name)

    def analyze(self, bop_log, rules=None, bop_info=None):
        jobs = []
        for p, text in (("no", sim_log("no")), ("bop", bop_log)):
            d = self.dir / p
            d.mkdir(exist_ok=True)
            (d / "stdout.log").write_text(text)
            jobs.append(job("w", p, d, 5_000_000, build_hash=p))
        rows, issues = V.analyze(jobs, {"no": self.INFO, "bop": {**self.INFO, **(bop_info or {})}},
                                 self.RULES if rules is None else rules)
        return rows[1], {i["code"]: i["level"] for i in issues if i["job_id"] == "bop__w"}

    def test_pf_late_missing_vs_zero_useful(self):
        row, codes = self.analyze(sim_log("bop", late=False))
        self.assertEqual(codes["PF_LATE_MISSING"], "error")
        self.assertFalse(row["included"])
        self.assertEqual(self.analyze(sim_log("bop", late=False), {})[1]["PF_LATE_MISSING"], "warning")
        row, codes = self.analyze(sim_log("no"))  # counters present, pf_useful = 0
        self.assertNotIn("PF_LATE_MISSING", codes)
        self.assertEqual(codes["TIMELINESS_ZERO_USEFUL"], "info")
        self.assertIsNone(row["timeliness"])
        self.assertTrue(row["included"])

    def test_baseline_incompatible(self):
        for diff in ({"source_fingerprint": "s2", "common_source_fingerprint": "c2"},
                     {"architecture_sha256": "a2"}, {"architecture_sha256": None},
                     {"source_fingerprint": "s2", "common_source_fingerprint": None}):
            row, codes = self.analyze(sim_log("bop"), bop_info=diff)
            self.assertEqual(codes.get("BASELINE_INCOMPATIBLE"), "error", diff)
            self.assertFalse(row["included"])
            for k in ("speedup", "l1d_coverage", "l2c_coverage"):
                self.assertIsNone(row[k])
            self.assertIsNotNone(row["ipc"])
        # Lenient mode keeps the comparison and warns.
        row, codes = self.analyze(sim_log("bop"), {}, {"architecture_sha256": "a2"})
        self.assertEqual(codes["BASELINE_SOURCE"], "warning")
        self.assertIsNotNone(row["speedup"])

    def test_prefetcher_module_change_allowed(self):
        row, codes = self.analyze(sim_log("bop"), bop_info={"source_fingerprint": "s2"})
        self.assertNotIn("BASELINE_INCOMPATIBLE", codes)
        self.assertTrue(row["included"])

    def test_fingerprints(self):
        no, bop = make_config("no"), make_config("bop")
        self.assertEqual(architecture_hash(no), architecture_hash(bop))
        self.assertNotEqual(architecture_hash(no), architecture_hash({**bop, "block_size": 128}))
        for rel in ("inc/a.h", "prefetcher/no/no.cc", "prefetcher/bop/bop.cc", "prefetcher/spp_dev/s.cc"):
            (self.dir / rel).parent.mkdir(parents=True, exist_ok=True)
            (self.dir / rel).write_text("1")
        cfg = {"L2C": {"prefetcher": "bop"}, "LLC": {"prefetcher": "spp_dev"}}
        fp = common_source_fingerprint(cfg, self.dir)
        (self.dir / "prefetcher/bop/bop.cc").write_text("2")
        self.assertEqual(common_source_fingerprint(cfg, self.dir), fp)
        for rel in ("prefetcher/spp_dev/s.cc", "inc/a.h"):
            (self.dir / rel).write_text("2")
            new = common_source_fingerprint(cfg, self.dir)
            self.assertNotEqual(new, fp)
            fp = new

    def test_plan_section(self):
        self.assertEqual(load_plan(REPO_ROOT / "experiments" / "EXP-001.yaml").validation, self.RULES)
        raw = {"experiment": {"id": "X"}, "simulation": {"warmup": 1, "simulation": 1},
               "prefetchers": ["bop"], "workloads": [WL]}
        self.assertEqual(parse_plan(raw).validation, {"required_metrics": [], "require_baseline": False})
        for bad in ({"required_metrics": ["nope"]}, {"require_baseline": "yes"}, {"typo": 1}, [1],
                    {"require_baseline": True}):  # last: plan has no baseline
            with self.assertRaises(ConfigError):
                parse_plan({**raw, "validation": bad})


@unittest.skipIf(os.name == "nt", "runs the WSL-side shell command")
class TestLauncherExitCode(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tk = types.ModuleType("tkinter")
        tk.Label = tk.Frame = tk.Tk = type("Widget", (), {})
        tk.messagebox = tk.ttk = types.ModuleType("stub")
        path = str(REPO_ROOT / "tools" / "prefetchlab_gui.pyw")
        loader = importlib.machinery.SourceFileLoader("plgui", path)
        cls.gui = importlib.util.module_from_spec(importlib.util.spec_from_loader("plgui", loader))
        with mock.patch.dict(sys.modules, {"tkinter": tk}), mock.patch.object(sys, "dont_write_bytecode", True):
            loader.exec_module(cls.gui)

    def test_background_command_keeps_exit_code(self):
        with tempfile.TemporaryDirectory() as t:
            (Path(t) / "lab.py").write_text(
                "import sys\nprint(sys.argv[1:])\nsys.exit(5 if sys.argv[1] == 'weekend' else 0)\n")
            r = subprocess.run(["bash", "-c", self.gui.run_script(["--plan", "a b.yaml"], "run.log")], cwd=t)
            lines = (Path(t) / "run.log").read_text().splitlines()
        self.assertEqual(r.returncode, 5)
        self.assertEqual(lines[0], "['weekend', '--plan', 'a b.yaml']")
        self.assertEqual(self.gui.EXIT_RE.match(lines[1]).group(1), "5")
        self.assertIn("archive-log", lines[2])

    def test_every_exit_code_is_reported(self):
        bat = (REPO_ROOT / "run_weekend.bat").read_text()
        for rc in range(7):
            self.assertIn(rc, self.gui.RESULTS)
            self.assertIn(f'if "%RC%"=="{rc}"', bat)

    def test_log_colours(self):
        tag = self.gui.line_tag
        self.assertEqual(tag("=== T (all jobs): COMPLETE | done 4/4, failed 0 | validation errors 0 ==="), "good")
        for s in ("VALIDATION FAILED", "INCOMPLETE (run again to resume)", "NO TARGET JOBS", "PUBLISH BLOCKED"):
            self.assertEqual(tag(f"=== T (all jobs): {s} | done 4/4, failed 0 ==="), "bad")


if __name__ == "__main__":
    unittest.main()
