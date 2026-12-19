"""Metric derivation, data validation, and result export (summary.csv, validation.json,
manifest.json) for a PrefetchLab experiment.

Rules: ROI counters only; missing counters stay missing (metric -> NA); zero
denominators -> NA; negative coverage kept; no clipping; metrics are computed from raw
counters, never from printed ratios.
"""

from __future__ import annotations

import csv
import datetime as _dt
import json
from pathlib import Path

from . import parser as P
from .config import ConfigError

NA = "NA"
GENERATOR = "prefetchlab"
INSTR_OVERSHOOT = 1000  # ChampSim may retire a few extra instructions past the target

RAW_COLUMNS = [
    "instructions", "cycles",
    "l1d_load_miss", "l1d_rfo_miss", "l1d_demand_miss",
    "l2c_load_miss", "l2c_rfo_miss", "l2c_demand_miss",
    "llc_load_miss", "llc_rfo_miss", "llc_demand_miss",
    "l2c_pf_requested", "l2c_pf_issued", "l2c_pf_useful", "l2c_pf_useless", "l2c_pf_late",
    "dram_rq_row_hit", "dram_rq_row_miss", "dram_wq_row_hit", "dram_wq_row_miss",
    "dram_refreshes", "dram_avg_dbus_congested",
]
METRIC_COLUMNS = ["ipc", "l1d_mpki", "l2c_mpki", "llc_mpki", "speedup", "accuracy", "timeliness",
                  "l1d_coverage", "l2c_coverage", "dram_reads", "dram_writes"]
META_COLUMNS = ["experiment", "job_id", "prefetcher", "module", "workload", "status", "included",
                "warmup", "simulation_requested"]
TAIL_COLUMNS = ["wall_clock_s", "baseline_job_id", "n_errors", "n_warnings", "build_hash",
                "trace_fp", "job_key"]
CSV_COLUMNS = META_COLUMNS + RAW_COLUMNS + METRIC_COLUMNS + TAIL_COLUMNS

METRIC_DEFINITIONS = {
    "ipc": "instructions / cycles (ROI, actual retired instructions)",
    "<level>_mpki": "demand_miss * 1000 / instructions; demand_miss = LOAD miss + RFO miss",
    "speedup": "ipc / ipc of matching no-prefetch job",
    "accuracy": "l2c_pf_useful / l2c_pf_issued",
    "timeliness": "(l2c_pf_useful - l2c_pf_late) / l2c_pf_useful",
    "<level>_coverage": "(baseline_demand_miss - demand_miss) / baseline_demand_miss; may be negative",
    "dram_reads / dram_writes": "RQ / WQ row-buffer hits + misses",
    "baseline match": "prefetcher 'no', same experiment, workload, trace fingerprint, warmup, "
                      "simulation, params; with validation.require_baseline also the same common "
                      "simulator source and architecture config (L2C prefetcher may differ)",
}


def ratio(num, den):
    if num is None or den is None or den == 0:
        return None
    return num / den


def _sum(*vals):
    return None if any(v is None for v in vals) else sum(vals)


def derive(c: dict, base: dict | None) -> dict:
    """Metrics from raw counters `c` and (optional) baseline counters."""
    g = c.get
    instr = g("instructions")
    m = {
        "ipc": ratio(instr, g("cycles")),
        "accuracy": ratio(g("l2c_pf_useful"), g("l2c_pf_issued")),
        "timeliness": ratio(_sum(g("l2c_pf_useful"), -g("l2c_pf_late") if g("l2c_pf_late") is not None else None),
                            g("l2c_pf_useful")),
        "dram_reads": _sum(g("dram_rq_row_hit"), g("dram_rq_row_miss")),
        "dram_writes": _sum(g("dram_wq_row_hit"), g("dram_wq_row_miss")),
    }
    for lv in ("l1d", "l2c", "llc"):
        dm = g(f"{lv}_demand_miss")
        m[f"{lv}_mpki"] = ratio(dm * 1000 if dm is not None else None, instr)
    b = base or {}
    m["speedup"] = ratio(m["ipc"], ratio(b.get("instructions"), b.get("cycles")))
    for lv in ("l1d", "l2c"):
        bd, cd = b.get(f"{lv}_demand_miss"), g(f"{lv}_demand_miss")
        m[f"{lv}_coverage"] = ratio(_sum(bd, -cd if cd is not None else None), bd)
    return m


def check_counters(job: dict, c: dict, mismatches: list[str], required_metrics=()) -> list[dict]:
    """Per-job checks independent of the baseline. `required_metrics`: plan validation names."""
    issues = []

    def add(level, code, msg):
        issues.append({"job_id": job["job_id"], "level": level, "code": code, "message": msg})

    required = {f"l2c_{m}" for m in required_metrics}
    for k in (*P.REQUIRED, *sorted(required - {*P.REQUIRED, "l2c_pf_late"})):
        if c.get(k) is None:
            add("error", "MISSING_COUNTER", f"required counter {k} not found")
    for mm in mismatches:
        add("error", "SOURCE_MISMATCH", f"stats.json vs stdout.log: {mm}")
    instr, req = c.get("instructions"), job.get("simulation")
    if instr is not None and req is not None:
        if instr < req:
            add("error", "INSTR_SHORT", f"ROI retired {instr} < requested {req}")
        elif instr > req + INSTR_OVERSHOOT:
            add("warning", "INSTR_OVERSHOOT", f"ROI retired {instr} > requested {req} + {INSTR_OVERSHOOT}")
    if c.get("cycles") == 0:
        add("error", "ZERO_CYCLES", "ROI cycles = 0")
    useful, issued, late = c.get("l2c_pf_useful"), c.get("l2c_pf_issued"), c.get("l2c_pf_late")
    if late is None:
        add("error" if "l2c_pf_late" in required else "warning", "PF_LATE_MISSING",
            "l2c pf_late not reported; timeliness NA")
    elif useful is not None and late > useful:
        add("error", "PF_LATE_GT_USEFUL", f"pf_late {late} > pf_useful {useful}")
    elif useful == 0 and job.get("prefetcher") != "no":
        add("info", "TIMELINESS_ZERO_USEFUL", "pf_late reported but pf_useful = 0; timeliness NA")
    if useful is not None and issued is not None and useful > issued:
        add("warning", "ROI_BOUNDARY", f"pf_useful {useful} > pf_issued {issued}: prefetches issued "
            "during warmup were used in ROI; accuracy may exceed 1")
    if job.get("prefetcher") == "no" and issued:
        add("error", "BASELINE_PREFETCHES", f"no-prefetch job issued {issued} L2C prefetches")
    return issues


def baseline_key(job: dict) -> tuple:
    return (job["workload"], job.get("trace_fp"), job.get("warmup"), job.get("simulation"),
            json.dumps(job.get("params") or {}, sort_keys=True))


def baseline_mismatch(build, base_build, strict: bool) -> str | None:
    """Why two builds are not comparable, or None. A build is a dict with source_fingerprint,
    common_source_fingerprint and architecture_sha256 (a plain string = source_fingerprint).
    Differences limited to the L2C prefetcher choice/module are allowed; builds that predate
    common_source_fingerprint are comparable only if their full source is identical."""
    a, b = ({"source_fingerprint": x} if isinstance(x, str) else x or {} for x in (build, base_build))

    def pair(key):
        return a.get(key), b.get(key)

    (sa, sb), (ca, cb) = pair("source_fingerprint"), pair("common_source_fingerprint")
    if sa is None or sb is None or sa != sb:
        if ca is None or cb is None:
            return "baseline build source fingerprint differs or unknown"
        if ca != cb:
            return "common simulator source differs from the baseline build"
    aa, ab = pair("architecture_sha256")
    if aa is not None and ab is not None:
        return None if aa == ab else "architecture configuration differs from the baseline build"
    return "architecture configuration of the builds unknown" if strict else None


def analyze(jobs: list[dict], source_fps: dict | None = None,
            rules: dict | None = None) -> tuple[list[dict], list[dict]]:
    """jobs: dicts with meta (job_id, prefetcher, module, workload, status, warmup, simulation,
    params, trace_fp, build_hash, job_key, duration, out_dir). source_fps: build_hash -> build info
    (see baseline_mismatch). rules: config.parse_validation result. Returns (rows, issues)."""
    source_fps, rules = source_fps or {}, rules or {}
    strict = bool(rules.get("require_baseline"))
    base_level = "error" if strict else "warning"
    issues: list[dict] = []
    parsed = {}
    for job in jobs:
        jid = job["job_id"]
        if job.get("status") != "DONE":
            issues.append({"job_id": jid, "level": "incomplete", "code": "NOT_DONE",
                           "message": f"job status {job.get('status')}; excluded"})
            parsed[jid] = ({}, [])
            continue
        try:
            c, mm, _ = P.parse_job_dir(Path(job["out_dir"]))
        except (P.ParseError, OSError, ValueError) as e:
            issues.append({"job_id": jid, "level": "error", "code": "PARSE_ERROR", "message": str(e)})
            parsed[jid] = ({}, [])
            continue
        own = check_counters(job, c, mm, rules.get("required_metrics") or ())
        issues += own
        parsed[jid] = (c, own)

    def ok(job):
        return job.get("status") == "DONE" and not any(
            i["level"] == "error" for i in issues if i["job_id"] == job["job_id"])

    baselines = {baseline_key(j): j for j in jobs if j["prefetcher"] == "no"}
    rows = []
    for job in jobs:
        jid = job["job_id"]
        c, _ = parsed[jid]
        base_job = baselines.get(baseline_key(job))
        base_ok = base_job is not None and ok(base_job)
        if job.get("status") == "DONE":
            if base_job is None:
                issues.append({"job_id": jid, "level": base_level, "code": "BASELINE_MISSING",
                               "message": "no matching no-prefetch job; speedup/coverage NA"})
            elif not base_ok:
                issues.append({"job_id": jid, "level": base_level, "code": "BASELINE_INVALID",
                               "message": f"baseline {base_job['job_id']} not DONE or has errors; "
                                          "speedup/coverage NA"})
            elif base_job is not job:
                why = baseline_mismatch(source_fps.get(job.get("build_hash")),
                                        source_fps.get(base_job.get("build_hash")), strict)
                if why and strict:
                    base_ok = False  # excluded: included=0, speedup/coverage NA
                    issues.append({"job_id": jid, "level": "error", "code": "BASELINE_INCOMPATIBLE",
                                   "message": f"{why}; comparison excluded, speedup/coverage NA"})
                elif why:
                    issues.append({"job_id": jid, "level": "warning", "code": "BASELINE_SOURCE",
                                   "message": why})
        m = derive(c, parsed[base_job["job_id"]][0] if base_ok else None)
        for lv in ("l1d", "l2c"):
            if m[f"{lv}_coverage"] is not None and m[f"{lv}_coverage"] < 0:
                issues.append({"job_id": jid, "level": "info", "code": "NEGATIVE_COVERAGE",
                               "message": f"{lv} demand misses increased vs baseline "
                                          f"(coverage {m[f'{lv}_coverage']:.4f})"})
        mine = [i for i in issues if i["job_id"] == jid]
        n_err = sum(i["level"] == "error" for i in mine)
        row = {
            "experiment": job.get("experiment"), "job_id": jid, "prefetcher": job["prefetcher"],
            "module": job.get("module"), "workload": job["workload"], "status": job.get("status"),
            "included": ok(job) and base_ok,
            "warmup": job.get("warmup"), "simulation_requested": job.get("simulation"),
            **{k: c.get(k) for k in RAW_COLUMNS}, **m,
            "wall_clock_s": job.get("duration"),
            "baseline_job_id": base_job["job_id"] if base_job else None,
            "n_errors": n_err, "n_warnings": sum(i["level"] == "warning" for i in mine),
            "build_hash": job.get("build_hash"), "trace_fp": job.get("trace_fp"),
            "job_key": job.get("job_key"),
        }
        rows.append(row)
    return rows, issues


def _cell(v):
    if v is None:
        return NA
    if isinstance(v, bool):
        return int(v)
    return repr(v) if isinstance(v, float) else v


def write_csv(rows: list[dict], path: Path):
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=CSV_COLUMNS)
        w.writeheader()
        for r in rows:
            w.writerow({k: _cell(r.get(k)) for k in CSV_COLUMNS})


def validation_doc(experiment: str, rows, issues, run_id: str | None = None) -> dict:
    """run_id identifies the pipeline run that produced the document, so a file left by an
    earlier run is never mistaken for the current result (None for a manual collect)."""
    counts = {lv: sum(i["level"] == lv for i in issues) for lv in ("error", "warning", "info", "incomplete")}
    return {
        "experiment": experiment,
        "run_id": run_id,
        "generated": _dt.datetime.now().astimezone().isoformat(timespec="seconds"),
        "complete": bool(rows) and all(r["status"] == "DONE" for r in rows),
        "jobs": len(rows), "included": sum(bool(r["included"]) for r in rows),
        "counts": counts, "issues": issues,
    }


def ensure_output_dir(out: Path):
    """Refuse to write into a pre-existing results dir not created by PrefetchLab."""
    if out.exists() and any(out.iterdir()):
        man = out / "manifest.json"
        try:
            if json.loads(man.read_text()).get("generator") == GENERATOR:
                return
        except (OSError, json.JSONDecodeError):
            pass
        raise ConfigError(f"{out} exists and was not generated by PrefetchLab; refusing to overwrite")
    out.mkdir(parents=True, exist_ok=True)
