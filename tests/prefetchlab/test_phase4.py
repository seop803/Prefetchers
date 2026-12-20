"""PrefetchLab Phase 4 tests: analysis rules, figures and reports on synthetic data."""

import json
import math
import tempfile
import unittest
from pathlib import Path

from lab import analyzer as A
from lab import validator as V
from lab.config import ConfigError

PFS = ["next_line", "stride", "ampm", "spp", "bop"]
WLS = ["410.bwaves-945B", "429.mcf-217B", "433.milc-127B", "462.libquantum-1343B",
       "470.lbm-1274B", "471.omnetpp-188B"]


def synth_rows(exp="SYN", incomplete=("spp", "470.lbm-1274B")):
    """Deterministic 6x6 matrix. Planted cases:
    - stride/429: regression (speedup 0.95)
    - next_line/410: accuracy 0.9, speedup 1.005 (high accuracy, low speedup)
    - ampm/462: coverage 0.6, timeliness 0.5 (high coverage, low timeliness)
    - spp/470: INTERRUPTED (excluded) -> 470 leaves the geomean set
    - bop/471: pf_late missing -> timeliness NA
    """
    rows = []
    for wi, wl in enumerate(WLS):
        base_ipc = 0.4 + 0.1 * wi
        base = {"instructions": 1_000_000, "cycles": round(1_000_000 / base_ipc),
                "l1d_demand_miss": 50_000, "l2c_demand_miss": 30_000, "llc_demand_miss": 20_000,
                "dram_rq_row_hit": 1000, "dram_rq_row_miss": 19_000, "dram_wq_row_hit": 500, "dram_wq_row_miss": 1500}
        for pi, pf in enumerate(["no"] + PFS):
            s = 1.0 if pf == "no" else 1.0 + 0.04 * pi + 0.02 * wi
            acc, cov, tim = (None, 0.0, None) if pf == "no" else (0.3 + 0.1 * pi, 0.1 + 0.05 * pi, 0.8)
            if (pf, wl) == ("stride", "429.mcf-217B"):
                s = 0.95
            if (pf, wl) == ("next_line", "410.bwaves-945B"):
                s, acc = 1.005, 0.9
            if (pf, wl) == ("ampm", "462.libquantum-1343B"):
                cov, tim = 0.6, 0.5
            if (pf, wl) == ("bop", "471.omnetpp-188B"):
                tim = None
            c = dict(base)
            c["cycles"] = round(base["cycles"] / s)
            for lv in ("l1d", "l2c", "llc"):
                c[f"{lv}_demand_miss"] = round(base[f"{lv}_demand_miss"] * (1 - cov))
            if pf != "no":
                c["dram_rq_row_miss"] = round(base["dram_rq_row_miss"] * (1 + 0.1 * pi))
            m = V.derive(c, base)
            r = {k: None for k in V.CSV_COLUMNS}
            r.update(c)
            r.update(m)
            r.update({"experiment": exp, "job_id": f"{pf}__{wl}", "prefetcher": pf, "module": pf,
                      "workload": wl, "status": "DONE", "included": True, "warmup": 1, "simulation_requested": 1,
                      "accuracy": acc, "timeliness": tim, "baseline_job_id": f"no__{wl}",
                      "n_errors": 0, "n_warnings": 0})
            if (pf, wl) == incomplete:
                r.update({"status": "INTERRUPTED", "included": False})
            rows.append(r)
    return rows


def write_results(d: Path, rows, exp="SYN"):
    d.mkdir(parents=True, exist_ok=True)
    V.write_csv(rows, d / "summary.csv")
    plan = {"experiment": {"id": exp, "name": "synthetic"}, "simulation": {"warmup": 1, "simulation": 1, "cores": 1},
            "prefetchers": ["no"] + PFS, "workloads": WLS}
    (d / "manifest.json").write_text(json.dumps({"generator": "prefetchlab", "plan": plan, "complete": False,
                                                 "generated": "2026-01-01T00:00:00", "git": {}, "builds": {}}))
    (d / "validation.json").write_text(json.dumps({"counts": {"error": 0, "warning": 1, "info": 0, "incomplete": 1},
                                                   "issues": [{"job_id": "spp__470.lbm-1274B", "level": "incomplete",
                                                               "code": "NOT_DONE", "message": "x"}]}))


class TestAnalyzer(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.dir = Path(self._t.name) / "SYN"
        write_results(self.dir, synth_rows())
        self.rows = A.load_summary(self.dir / "summary.csv")
        self.a = A.analyze(self.rows, json.loads((self.dir / "manifest.json").read_text())["plan"])

    def tearDown(self):
        self._t.cleanup()

    def test_na_roundtrip(self):
        r = next(r for r in self.rows if r["job_id"] == "bop__471.omnetpp-188B")
        self.assertIsNone(r["timeliness"])

    def test_geomean_uses_common_set(self):
        self.assertNotIn("470.lbm-1274B", self.a.geo_workloads)
        self.assertEqual(len(self.a.geo_workloads), 5)
        for p in PFS:
            exp = A.geomean(self.a.cell[(p, w)]["speedup"] for w in self.a.geo_workloads)
            self.assertAlmostEqual(self.a.geomean_speedup[p], exp)
        self.assertGreaterEqual(self.a.oracle_geomean, max(self.a.geomean_speedup.values()))

    def test_rules(self):
        self.assertEqual([(e["prefetcher"], e["workload"]) for e in self.a.regressions],
                         [("stride", "429.mcf-217B")])
        self.assertIn(("next_line", "410.bwaves-945B"),
                      [(e["prefetcher"], e["workload"]) for e in self.a.high_acc_low_speedup])
        self.assertIn(("ampm", "462.libquantum-1343B"),
                      [(e["prefetcher"], e["workload"]) for e in self.a.high_cov_low_timely])
        self.assertEqual(self.a.best["429.mcf-217B"][0], "bop")
        self.assertEqual(self.a.worst["429.mcf-217B"][0], "stride")

    def test_mpki_reduction_and_traffic(self):
        red = self.a.mpki_reduction[("ampm", "462.libquantum-1343B", "l2c")]
        self.assertAlmostEqual(red, 0.6, places=3)
        self.assertTrue(self.a.traffic_available)
        self.assertGreater(self.a.traffic_overhead[("bop", "429.mcf-217B")], 0)

    def test_geomean_helpers(self):
        self.assertAlmostEqual(A.geomean([1.0, 4.0]), 2.0)
        self.assertIsNone(A.geomean([1.0, None]))
        self.assertIsNone(A.geomean([]))
        self.assertIsNone(A.rel_reduction(0, 1))

    def test_mixed_experiments_rejected(self):
        rows = synth_rows()
        rows[3]["experiment"] = "OTHER"
        with self.assertRaises(A.AnalysisError):
            A.analyze(rows)

    def test_mixed_settings_rejected(self):
        rows = synth_rows()
        rows[3]["warmup"] = 2
        with self.assertRaises(A.AnalysisError):
            A.analyze(rows)


class TestReport(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.dir = Path(self._t.name) / "SYN"
        write_results(self.dir, synth_rows())

    def tearDown(self):
        self._t.cleanup()

    def test_report_files_and_determinism(self):
        from lab.reporter import build_report
        res = build_report(self.dir)
        self.assertEqual(len(res["figures"]), 8)
        for name in res["figures"]:
            self.assertTrue((self.dir / "figures" / f"{name}.png").stat().st_size > 1000)
            self.assertTrue((self.dir / "figures" / f"{name}.svg").is_file())
        md = (self.dir / "report.md").read_text()
        for sec in ("1. Experiment configuration", "2. Data completeness", "3. Executive summary",
                    "4. Performance comparison", "5. Prefetch quality analysis",
                    "6. Workload-level breakdown", "7. Regression cases", "8. Data quality warnings",
                    "9. Candidate research questions"):
            self.assertIn(f"## {sec}", md)
        self.assertIn("INCOMPLETE", md)
        self.assertIn("`470.lbm-1274B` not in geomean set", md)
        for banned in ("because", "caused by", "due to"):
            self.assertNotIn(banned, md.lower())
        html = (self.dir / "report.html").read_text()
        self.assertIn("data:image/png;base64,", html)
        self.assertNotIn("http://", html.replace("http://www.w3.org", ""))
        svg1 = (self.dir / "figures" / "speedup_bars.svg").read_bytes()
        md1 = md
        build_report(self.dir)
        self.assertEqual((self.dir / "report.md").read_text(), md1)
        self.assertEqual((self.dir / "figures" / "speedup_bars.svg").read_bytes(), svg1)

    def test_consistent_colors(self):
        from lab.plotter import PREFETCHER_COLORS, color
        self.assertEqual(color("bop", PFS), PREFETCHER_COLORS["bop"])
        self.assertEqual(color("new_pf", PFS + ["new_pf"]), color("new_pf", PFS + ["new_pf"]))
        self.assertEqual(len(set(PREFETCHER_COLORS.values())), len(PREFETCHER_COLORS))

    def test_requires_collected_results(self):
        from lab.reporter import build_report
        with self.assertRaises(ConfigError):
            build_report(Path(self._t.name) / "nothing")


if __name__ == "__main__":
    unittest.main()
