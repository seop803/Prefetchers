"""Deterministic, rule-based analysis of a collected experiment (summary.csv).

Only rows with included=1 are used. All thresholds are constants below and are
printed in the report. No statement here asserts a cause; observations are phrased
as measured co-occurrences.
"""

from __future__ import annotations

import csv
import math
from dataclasses import dataclass, field
from pathlib import Path

BASELINE = "no"
LEVELS = ("l1d", "l2c", "llc")

# Rule thresholds (documented in the report).
REGRESSION_BELOW = 1.0          # speedup < 1.0 -> IPC regression
HIGH_ACCURACY = 0.70            # accuracy >= -> "high accuracy"
LOW_SPEEDUP = 1.02              # speedup  <  -> "low speedup"
HIGH_COVERAGE = 0.30            # L2C coverage >= -> "high coverage"
LOW_TIMELINESS = 0.70           # timeliness < -> "low timeliness"

INT_COLS = {"included", "warmup", "simulation_requested", "n_errors", "n_warnings"}
STR_COLS = {"experiment", "job_id", "prefetcher", "module", "workload", "status",
            "baseline_job_id", "build_hash", "trace_fp", "job_key"}


class AnalysisError(ValueError):
    pass


def _num(v: str):
    if v in ("", "NA", None):
        return None
    try:
        return int(v)
    except ValueError:
        return float(v)


def load_summary(path: Path) -> list[dict]:
    rows = []
    with open(path, newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            rows.append({k: (v if k in STR_COLS else _num(v)) for k, v in r.items()})
    return rows


def geomean(values) -> float | None:
    vals = list(values)
    if not vals or any(v is None or v <= 0 for v in vals):
        return None
    return math.exp(sum(math.log(v) for v in vals) / len(vals))


def mean(values) -> float | None:
    vals = [v for v in values if v is not None]
    return sum(vals) / len(vals) if vals else None


def rel_reduction(base, cur):
    """(base - cur) / base; None when undefined. Negative = increase."""
    if base is None or cur is None or base == 0:
        return None
    return (base - cur) / base


@dataclass
class Analysis:
    experiment: str
    prefetchers: list[str]          # non-baseline, plan order
    workloads: list[str]            # plan order, all
    cell: dict                      # (pf, wl) -> row (included only; pf may be "no")
    all_rows: list[dict]
    geo_workloads: list[str]        # common set used for every geomean
    geo_excluded: dict              # wl -> reason
    geomean_speedup: dict           # pf -> value
    oracle_geomean: float | None    # per-workload best of {no + prefetchers}
    best: dict                      # wl -> (pf, speedup)
    worst: dict
    mpki_reduction: dict            # (pf, wl, level) -> value
    traffic_overhead: dict          # (pf, wl) -> value
    traffic_available: bool
    regressions: list[dict]
    high_acc_low_speedup: list[dict]
    high_cov_low_timely: list[dict]
    quality_means: dict             # pf -> {metric: (mean, n)}
    notes: list[str] = field(default_factory=list)


def analyze(rows: list[dict], plan: dict | None = None) -> Analysis:
    plan = plan or {}
    exps = {r["experiment"] for r in rows}
    if len(exps) != 1:
        raise AnalysisError(f"summary mixes experiments: {sorted(exps)}")
    inc = [r for r in rows if r.get("included") == 1]
    conds = {(r["warmup"], r["simulation_requested"]) for r in inc}
    if len(conds) > 1:
        raise AnalysisError(f"included rows use different warmup/simulation settings: {sorted(conds)}")

    def order(key, plan_list):
        seen = [x for x in (plan_list or []) if any(r[key] == x for r in rows)]
        return seen + sorted({r[key] for r in rows} - set(seen))

    plan_pfs = ["no" if p is False else p for p in (plan.get("prefetchers") or [])]
    pfs_all = order("prefetcher", plan_pfs)
    pfs = [p for p in pfs_all if p != BASELINE]
    wls = order("workload", plan.get("workloads"))
    cell = {(r["prefetcher"], r["workload"]): r for r in inc}

    # Common workload set: baseline and every prefetcher have an included row with speedup.
    geo_wls, excluded = [], {}
    for wl in wls:
        missing = [p for p in pfs_all if (p, wl) not in cell or cell[(p, wl)].get("speedup") is None]
        if missing:
            excluded[wl] = "missing/excluded: " + ", ".join(missing)
        else:
            geo_wls.append(wl)
    geo = {p: geomean(cell[(p, w)]["speedup"] for w in geo_wls) if geo_wls else None for p in pfs}
    oracle = geomean(max([1.0] + [cell[(p, w)]["speedup"] for p in pfs]) for w in geo_wls) if geo_wls else None

    best, worst = {}, {}
    for wl in wls:
        cands = [(p, cell[(p, wl)]["speedup"]) for p in pfs
                 if (p, wl) in cell and cell[(p, wl)].get("speedup") is not None]
        if cands:
            best[wl] = max(cands, key=lambda x: (x[1], -pfs.index(x[0])))
            worst[wl] = min(cands, key=lambda x: (x[1], pfs.index(x[0])))

    mpki_red, traffic = {}, {}
    for (p, wl), r in cell.items():
        b = cell.get((BASELINE, wl))
        if p == BASELINE or b is None:
            continue
        for lv in LEVELS:
            mpki_red[(p, wl, lv)] = rel_reduction(b.get(f"{lv}_mpki"), r.get(f"{lv}_mpki"))
        tb = _traffic(b)
        tc = _traffic(r)
        # overhead = relative increase in DRAM requests per instruction vs baseline
        if tb and tc is not None and b.get("instructions") and r.get("instructions"):
            traffic[(p, wl)] = (tc / r["instructions"]) / (tb / b["instructions"]) - 1.0
        else:
            traffic[(p, wl)] = None

    regs, hals, hclt = [], [], []
    for p in pfs:
        for wl in wls:
            r = cell.get((p, wl))
            if not r or r.get("speedup") is None:
                continue
            s, a, cov, t = r["speedup"], r.get("accuracy"), r.get("l2c_coverage"), r.get("timeliness")
            entry = {"prefetcher": p, "workload": wl, "speedup": s, "accuracy": a,
                     "l2c_coverage": cov, "timeliness": t, "traffic_overhead": traffic.get((p, wl))}
            if s < REGRESSION_BELOW:
                regs.append(entry)
            if a is not None and a >= HIGH_ACCURACY and s < LOW_SPEEDUP:
                hals.append(entry)
            if cov is not None and t is not None and cov >= HIGH_COVERAGE and t < LOW_TIMELINESS:
                hclt.append(entry)
    regs.sort(key=lambda e: e["speedup"])

    qm = {}
    for p in pfs:
        rs = [cell[(p, w)] for w in wls if (p, w) in cell]
        qm[p] = {}
        for m in ("accuracy", "l1d_coverage", "l2c_coverage", "timeliness"):
            vals = [r.get(m) for r in rs if r.get(m) is not None]
            qm[p][m] = (mean(vals), len(vals))
        tv = [traffic[(p, w)] for w in wls if traffic.get((p, w)) is not None]
        qm[p]["traffic_overhead"] = (mean(tv), len(tv))

    return Analysis(
        experiment=next(iter(exps)), prefetchers=pfs, workloads=wls, cell=cell, all_rows=rows,
        geo_workloads=geo_wls, geo_excluded=excluded, geomean_speedup=geo, oracle_geomean=oracle,
        best=best, worst=worst, mpki_reduction=mpki_red, traffic_overhead=traffic,
        traffic_available=any(v is not None for v in traffic.values()),
        regressions=regs, high_acc_low_speedup=hals, high_cov_low_timely=hclt, quality_means=qm)


def _traffic(r):
    vals = [r.get("dram_reads"), r.get("dram_writes")]
    return None if any(v is None for v in vals) else sum(vals)
