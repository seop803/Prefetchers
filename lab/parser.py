"""Extract ROI-only raw counters from ChampSim output.

Sources (both produced by every PrefetchLab job):
- stats.json (`--json`): phase list; the phase named "Simulation" -> "roi". Exact ints.
  Lacks pf_late.
- stdout.log (plain printer): only lines after "Region of Interest Statistics" are used,
  so warmup heartbeat/"Warmup finished" lines never leak in. Provides pf_late.

Counters are returned as a flat dict; a counter that is not present in a source is
simply absent (never defaulted to 0). Demand miss = LOAD miss + RFO miss, the same
definition as the fork's plain_printer "DEMAND MISS (LOAD+RFO)" line.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

LEVELS = {"L1D": "l1d", "L2C": "l2c", "LLC": "llc"}
PF_KEYS = ("pf_requested", "pf_issued", "pf_useful", "pf_useless")
REQUIRED = ("instructions", "cycles", "l1d_demand_miss", "l2c_demand_miss", "llc_demand_miss",
            "l2c_pf_issued", "l2c_pf_useful")

ROI_HEADER = "Region of Interest Statistics"
_RE_CPU = re.compile(r"^CPU (\d+) cumulative IPC: \S+ instructions: (\d+) cycles: (\d+)")
_RE_ACCESS = re.compile(r"^cpu\d+->(\S+) (LOAD|RFO)\s+ACCESS:\s*(\d+) HIT:\s*(\d+) MISS:\s*(\d+)")
_RE_PF = re.compile(r"^cpu\d+->(\S+) PREFETCH REQUESTED:\s*(\d+) ISSUED:\s*(\d+) USEFUL:\s*(\d+) USELESS:\s*(\d+)")
_RE_LATE = re.compile(r"^cpu\d+->(\S+) PREFETCH TIMELINESS: .*\[pf_late=(\d+)\]")
_RE_DEMAND = re.compile(r"^cpu\d+->(\S+) DEMAND MISS \(LOAD\+RFO\):\s*(\d+)")
_RE_DRAM_HIT = re.compile(r"^\S.*?(RQ|WQ) ROW_BUFFER_HIT:\s*(\d+)")
_RE_DRAM_MISS = re.compile(r"^\s+ROW_BUFFER_MISS:\s*(\d+)")
_RE_REFRESH = re.compile(r"^\S.*?REFRESHES ISSUED:\s*(\d+)")
_RE_CONGEST = re.compile(r"^\s+AVG DBUS CONGESTED CYCLE:\s*([0-9.]+)")


class ParseError(ValueError):
    pass


def _level(cache_name: str) -> str | None:
    """cpu0_L2C -> l2c, LLC -> llc; other caches/TLBs -> None."""
    return LEVELS.get(cache_name.split("_")[-1])


def _add(d: dict, key: str, value):
    d[key] = d.get(key, 0) + value


def parse_plain(path: Path) -> dict:
    """Parse the ROI section of plain ChampSim stdout. Streams the file."""
    c: dict = {}
    loads: dict = {}
    roi_sections = 0
    in_roi = False
    dram_queue = None
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        for line in f:
            if line.startswith(ROI_HEADER):
                roi_sections += 1
                in_roi = True
                continue
            if not in_roi:
                continue
            if m := _RE_CPU.match(line):
                if m.group(1) == "0":
                    c["instructions"], c["cycles"] = int(m.group(2)), int(m.group(3))
            elif m := _RE_ACCESS.match(line):
                lv = _level(m.group(1))
                if lv:
                    loads[f"{lv}_{m.group(2).lower()}_miss"] = int(m.group(5))
            elif m := _RE_PF.match(line):
                lv = _level(m.group(1))
                if lv:
                    for k, v in zip(PF_KEYS, m.groups()[1:]):
                        c[f"{lv}_{k}"] = int(v)
            elif m := _RE_LATE.match(line):
                lv = _level(m.group(1))
                if lv:
                    c[f"{lv}_pf_late"] = int(m.group(2))
            elif m := _RE_DEMAND.match(line):
                lv = _level(m.group(1))
                if lv:
                    c[f"_{lv}_demand_miss_printed"] = int(m.group(2))
            elif m := _RE_DRAM_HIT.match(line):
                dram_queue = m.group(1).lower()
                _add(c, f"dram_{dram_queue}_row_hit", int(m.group(2)))
            elif (m := _RE_DRAM_MISS.match(line)) and dram_queue:
                _add(c, f"dram_{dram_queue}_row_miss", int(m.group(1)))
            elif m := _RE_REFRESH.match(line):
                _add(c, "dram_refreshes", int(m.group(1)))
            elif m := _RE_CONGEST.match(line):
                c["dram_avg_dbus_congested"] = float(m.group(1))
    if roi_sections != 1:
        raise ParseError(f"{path}: expected 1 ROI section, found {roi_sections}")
    c.update(loads)
    for lv in LEVELS.values():
        if f"{lv}_load_miss" in loads and f"{lv}_rfo_miss" in loads:
            c[f"{lv}_demand_miss"] = loads[f"{lv}_load_miss"] + loads[f"{lv}_rfo_miss"]
    return c


def parse_json(path: Path) -> dict:
    """Parse ROI counters of the non-warmup phase in ChampSim --json output."""
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)
    phases = [p for p in data if str(p.get("name", "")).lower() != "warmup"]
    if len(phases) != 1:
        raise ParseError(f"{path}: expected 1 simulation phase, found {len(phases)}")
    roi = phases[0].get("roi")
    if not isinstance(roi, dict):
        raise ParseError(f"{path}: no roi section")
    c: dict = {}
    cores = roi.get("cores") or []
    if cores:
        for k in ("instructions", "cycles"):
            if k in cores[0]:
                c[k] = int(cores[0][k])
    for name, stats in roi.items():
        lv = _level(name) if name not in ("cores", "DRAM") else None
        if not lv or not isinstance(stats, dict):
            continue
        for t in ("LOAD", "RFO"):
            miss = (stats.get(t) or {}).get("miss")
            if isinstance(miss, list):
                c[f"{lv}_{t.lower()}_miss"] = int(sum(miss))
        if f"{lv}_load_miss" in c and f"{lv}_rfo_miss" in c:
            c[f"{lv}_demand_miss"] = c[f"{lv}_load_miss"] + c[f"{lv}_rfo_miss"]
        for jk, k in (("prefetch requested", "pf_requested"), ("prefetch issued", "pf_issued"),
                      ("useful prefetch", "pf_useful"), ("useless prefetch", "pf_useless")):
            if jk in stats:
                c[f"{lv}_{k}"] = int(stats[jk])
    for ch in roi.get("DRAM") or []:
        for jk, k in (("RQ ROW_BUFFER_HIT", "dram_rq_row_hit"), ("RQ ROW_BUFFER_MISS", "dram_rq_row_miss"),
                      ("WQ ROW_BUFFER_HIT", "dram_wq_row_hit"), ("WQ ROW_BUFFER_MISS", "dram_wq_row_miss"),
                      ("REFRESHES ISSUED", "dram_refreshes")):
            if isinstance(ch.get(jk), (int, float)):
                _add(c, k, int(ch[jk]))
        if isinstance(ch.get("AVG DBUS CONGESTED CYCLE"), (int, float)):
            c["dram_avg_dbus_congested"] = float(ch["AVG DBUS CONGESTED CYCLE"])
    return c


def merge(json_c: dict | None, plain_c: dict | None) -> tuple[dict, list[str]]:
    """JSON wins for exact ints; plain fills gaps (pf_late). Returns (counters, mismatches)."""
    json_c, plain_c = json_c or {}, plain_c or {}
    out = {k: v for k, v in plain_c.items() if not k.startswith("_")}
    out.update(json_c)
    mismatches = []
    for k in sorted(set(json_c) & set(plain_c)):
        if k == "dram_avg_dbus_congested":  # printed rounded in plain text
            continue
        if json_c[k] != plain_c[k]:
            mismatches.append(f"{k}: json={json_c[k]} plain={plain_c[k]}")
    for lv in LEVELS.values():
        printed = plain_c.get(f"_{lv}_demand_miss_printed")
        if printed is not None and out.get(f"{lv}_demand_miss") not in (None, printed):
            mismatches.append(f"{lv}_demand_miss: computed={out[f'{lv}_demand_miss']} printed={printed}")
    return out, mismatches


def parse_job_dir(out_dir: Path) -> tuple[dict, list[str], list[str]]:
    """Returns (counters, mismatches, sources_used)."""
    sources, j, p = [], None, None
    sj, so = out_dir / "stats.json", out_dir / "stdout.log"
    if sj.is_file():
        j = parse_json(sj)
        sources.append("stats.json")
    if so.is_file():
        p = parse_plain(so)
        sources.append("stdout.log")
    if not sources:
        raise ParseError(f"{out_dir}: no stats.json or stdout.log")
    c, mm = merge(j, p)
    return c, mm, sources
