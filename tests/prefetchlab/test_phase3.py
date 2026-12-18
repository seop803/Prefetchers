"""PrefetchLab Phase 3 tests: parsing, metrics, validation. Uses small fixtures only.

Fixtures:
- hist_*_mcf: historical full-length runs behind research/results/baseline_comparison.md
  (429.mcf, 50M warmup / 200M sim, pre-PrefetchLab builds, no stats.json; the no/stride
  logs predate pf_late instrumentation).
- smoke_bop_mcf: PrefetchLab SMOKE run (1M/5M) with both stats.json and stdout.log.
These are different experimental settings and are never mixed in one comparison.
"""

import csv
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from lab import parser as P
from lab import validator as V
from lab.config import ConfigError

FIX = Path(__file__).resolve().parent / "fixtures"


def job(name, prefetcher, out_dir, simulation=200_000_000, status="DONE", **kw):
    d = {"experiment": "T", "job_id": f"{prefetcher}__{name}", "prefetcher": prefetcher,
         "module": prefetcher, "workload": name, "status": status, "warmup": 50_000_000,
         "simulation": simulation, "params": {"cores": 1}, "trace_fp": "fp", "build_hash": "bh",
         "job_key": "k", "duration": 1.0, "out_dir": str(out_dir)}
    d.update(kw)
    return d


class TestParser(unittest.TestCase):
    def test_json_and_plain_agree(self):
        d = FIX / "smoke_bop_mcf"
        j, p = P.parse_json(d / "stats.json"), P.parse_plain(d / "stdout.log")
        c, mm = P.merge(j, p)
        self.assertEqual(mm, [])
        self.assertEqual(c["instructions"], 5000001)  # actual retired, not requested 5M
        self.assertEqual(c["l2c_pf_late"], 3343)       # plain-only counter
        self.assertNotIn("l2c_pf_late", j)
        self.assertEqual(c["l2c_demand_miss"], 63603)
        self.assertEqual(c["llc_demand_miss"], 60123)
        self.assertEqual(c["dram_rq_row_hit"], 7494)

    def test_roi_only_ignores_warmup_lines(self):
        text = (FIX / "smoke_bop_mcf" / "stdout.log").read_text()
        self.assertIn("Warmup finished CPU 0 instructions: 1000001", text)
        c = P.parse_plain(FIX / "smoke_bop_mcf" / "stdout.log")
        self.assertEqual(c["cycles"], 11823173)  # ROI value, not warmup's 339132

    def test_multiple_roi_rejected(self):
        with tempfile.TemporaryDirectory() as t:
            f = Path(t) / "x.log"
            body = (FIX / "hist_no_mcf" / "stdout.log").read_text()
            f.write_text(body + body)
            with self.assertRaises(P.ParseError):
                P.parse_plain(f)

    def test_missing_counter_absent_not_zero(self):
        c = P.parse_plain(FIX / "hist_no_mcf" / "stdout.log")
        self.assertNotIn("l2c_pf_late", c)  # old log predates pf_late
        self.assertEqual(c["l2c_pf_issued"], 0)

    def test_mismatch_detected(self):
        _, mm = P.merge({"instructions": 10}, {"instructions": 11})
        self.assertEqual(len(mm), 1)


class TestBaselineComparison(unittest.TestCase):
    """Cross-check against research/results/baseline_comparison.md (429.mcf section).
    Table values are rounded and coverage there is clipped at 0%; we keep raw values."""

    @classmethod
    def setUpClass(cls):
        jobs = [job("429.mcf-217B", "no", FIX / "hist_no_mcf"),
                job("429.mcf-217B", "bop", FIX / "hist_bop_mcf"),
                job("429.mcf-217B", "stride", FIX / "hist_stride_mcf")]
        rows, cls.issues = V.analyze(jobs, {"bh": "same"})
        cls.r = {r["prefetcher"]: r for r in rows}

    def close(self, a, b, rel=0.006):
        self.assertIsNotNone(a)
        self.assertAlmostEqual(a, b, delta=abs(b) * rel)

    def test_no(self):
        r = self.r["no"]
        for k, v in (("ipc", 0.164), ("l1d_mpki", 54.43), ("l2c_mpki", 51.23), ("llc_mpki", 51.18)):
            self.close(r[k], v)
        self.assertIsNone(r["accuracy"])  # 0/0 -> NA
        self.assertIsNone(r["timeliness"])

    def test_bop(self):
        r = self.r["bop"]
        for k, v in (("ipc", 0.173), ("l1d_mpki", 54.25), ("l2c_mpki", 38.62), ("llc_mpki", 36.16),
                     ("accuracy", 0.298), ("l1d_coverage", 0.0032), ("l2c_coverage", 0.246)):
            self.close(r[k], v, rel=0.02 if k == "l1d_coverage" else 0.006)
        self.close(r["timeliness"], 0.8406)

    def test_stride_negative_coverage_kept(self):
        r = self.r["stride"]
        for k, v in (("ipc", 0.302), ("l1d_mpki", 59.84), ("l2c_mpki", 22.69), ("accuracy", 0.472),
                     ("l2c_coverage", 0.557)):
            self.close(r[k], v)
        self.assertLess(r["l1d_coverage"], 0)  # table shows clipped "0%"
        self.assertIsNone(r["timeliness"])     # pf_late not instrumented -> NA, not 1.0
        codes = {(i["job_id"], i["code"]) for i in self.issues}
        self.assertIn(("stride__429.mcf-217B", "NEGATIVE_COVERAGE"), codes)
        self.assertIn(("stride__429.mcf-217B", "PF_LATE_MISSING"), codes)
        self.assertTrue(r["included"])


class TestValidation(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.dir = Path(self._t.name)

    def tearDown(self):
        self._t.cleanup()

    def variant(self, name, edit=None):
        """Copy the smoke fixture, optionally editing stdout.log; drop stats.json."""
        d = self.dir / name
        d.mkdir()
        text = (FIX / "smoke_bop_mcf" / "stdout.log").read_text()
        (d / "stdout.log").write_text(edit(text) if edit else text)
        return d

    def run_jobs(self, *jobs):
        rows, issues = V.analyze(list(jobs), {"bh": "x"})
        return {r["job_id"]: r for r in rows}, issues

    def codes(self, issues, jid):
        return {i["code"] for i in issues if i["job_id"] == jid}

    def test_pf_late_gt_useful_is_error(self):
        d = self.variant("late", lambda t: t.replace("[pf_late=3343]", "[pf_late=99999]"))
        base = self.variant("base")
        rows, issues = self.run_jobs(job("w", "no", base, 5_000_000), job("w", "bop", d, 5_000_000))
        self.assertIn("PF_LATE_GT_USEFUL", self.codes(issues, "bop__w"))
        self.assertIn("BASELINE_PREFETCHES", self.codes(issues, "no__w"))  # base is a bop log
        self.assertFalse(rows["bop__w"]["included"])
        self.assertLess(rows["bop__w"]["timeliness"], 0)  # not clipped

    def test_missing_counter_and_short_instr(self):
        d = self.variant("miss", lambda t: "\n".join(
            l for l in t.splitlines() if "cpu0_L2C PREFETCH REQUESTED" not in l).replace(
            "cumulative IPC: 0.4229 instructions: 5000001", "cumulative IPC: 0.4229 instructions: 4000000"))
        rows, issues = self.run_jobs(job("w", "bop", d, 5_000_000))
        c = self.codes(issues, "bop__w")
        self.assertTrue({"MISSING_COUNTER", "INSTR_SHORT", "BASELINE_MISSING"} <= c)
        self.assertIsNone(rows["bop__w"]["accuracy"])
        self.assertIsNone(rows["bop__w"]["speedup"])

    def test_roi_boundary_warning(self):
        d = self.variant("rb", lambda t: t.replace("ISSUED:      89160 USEFUL:      29289",
                                                   "ISSUED:      20000 USEFUL:      29289"))
        _, issues = self.run_jobs(job("w", "bop", d, 5_000_000))
        self.assertIn("ROI_BOUNDARY", self.codes(issues, "bop__w"))

    def test_incomplete_excluded(self):
        base, cur = self.variant("b"), self.variant("c")
        rows, issues = self.run_jobs(job("w", "no", base, 5_000_000, status="INTERRUPTED"),
                                     job("w", "bop", cur, 5_000_000))
        self.assertFalse(rows["no__w"]["included"])
        self.assertFalse(rows["bop__w"]["included"])
        self.assertIn("BASELINE_INVALID", self.codes(issues, "bop__w"))
        doc = V.validation_doc("T", list(rows.values()), issues)
        self.assertFalse(doc["complete"])
        self.assertEqual(doc["counts"]["incomplete"], 1)

    def test_baseline_matching_requires_same_conditions(self):
        base, cur = self.variant("b"), self.variant("c")
        rows, issues = self.run_jobs(job("w", "no", base, 5_000_000, trace_fp="A"),
                                     job("w", "bop", cur, 5_000_000, trace_fp="B"))
        self.assertIn("BASELINE_MISSING", self.codes(issues, "bop__w"))
        self.assertIsNone(rows["bop__w"]["speedup"])

    def test_zero_denominators_na(self):
        self.assertIsNone(V.ratio(1, 0))
        m = V.derive({"instructions": 10, "cycles": 0, "l2c_pf_issued": 0, "l2c_pf_useful": 0,
                      "l2c_pf_late": 0}, {"l1d_demand_miss": 0})
        self.assertIsNone(m["ipc"])
        self.assertIsNone(m["accuracy"])
        self.assertIsNone(m["timeliness"])
        self.assertIsNone(m["l1d_coverage"])

    def test_csv_and_output_guard(self):
        base = self.variant("b", lambda t: t.replace(
            "REQUESTED:      89160 ISSUED:      89160 USEFUL:      29289 USELESS:      26064",
            "REQUESTED:          0 ISSUED:          0 USEFUL:          0 USELESS:          0").replace(
            "[pf_late=3343]", "[pf_late=0]"))
        rows, issues = self.run_jobs(job("w", "no", base, 5_000_000))
        self.assertEqual([i for i in issues if i["level"] == "error"], [])
        out = self.dir / "res"
        V.ensure_output_dir(out)
        V.write_csv(rows.values(), out / "summary.csv")
        (out / "manifest.json").write_text(json.dumps({"generator": V.GENERATOR}))
        V.ensure_output_dir(out)  # own output: allowed
        r = next(csv.DictReader(open(out / "summary.csv")))
        self.assertEqual(r["accuracy"], "NA")
        self.assertEqual(r["l2c_pf_late"], "0")
        foreign = self.dir / "foreign"
        foreign.mkdir()
        (foreign / "baseline_comparison.md").write_text("x")
        with self.assertRaises(ConfigError):
            V.ensure_output_dir(foreign)


if __name__ == "__main__":
    unittest.main()
