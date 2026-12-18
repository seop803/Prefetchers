#!/usr/bin/env python3
"""PrefetchLab CLI: doctor, plan, build, run, resume, retry, status, collect, validate, report, export, publish, weekend."""

from __future__ import annotations

import argparse
import importlib.util
import shutil
import sys
from pathlib import Path

from lab.config import (KNOWN_WORKLOADS, PREFETCHER_ALIASES, REPO_ROOT, ConfigError,
                        load_local, load_plan, normalize_path)


def _status(ok: bool, msg: str, hint: str = "") -> bool:
    print(f"[{'OK' if ok else '!!'}] {msg}" + (f"\n      -> {hint}" if hint and not ok else ""))
    return ok


def cmd_doctor(args) -> int:
    ok = True
    ok &= _status(sys.version_info >= (3, 10), f"Python {sys.version.split()[0]}", "Python 3.10+ required")
    for tool in ("make", "g++", "git"):
        ok &= _status(shutil.which(tool) is not None, f"command: {tool}", f"install {tool}")
    for mod in ("yaml",):
        ok &= _status(importlib.util.find_spec(mod) is not None, f"python module: {mod}",
                      "pip install -r requirements-lab.txt")
    for rel in ("champsim_config.json", "config.sh", "Makefile", "src", "inc", "prefetcher"):
        ok &= _status((REPO_ROOT / rel).exists(), f"repo: {rel}", "run from the ChampSim fork root")
    for name, module in PREFETCHER_ALIASES.items():
        ok &= _status((REPO_ROOT / "prefetcher" / module).is_dir(), f"prefetcher {name} -> prefetcher/{module}")
    vcpkg = any((REPO_ROOT / "vcpkg_installed").glob("*/lib"))
    ok &= _status(vcpkg, "vcpkg_installed libraries", "run vcpkg install (see ChampSim README)")

    try:
        local = load_local(args.local)
    except ConfigError as e:
        _status(False, f"local config: {e}")
        return 1
    if local.source:
        _status(True, f"local config: {local.source}")
    else:
        _status(False, "local config: lab.local.yaml not found (defaults used)",
                "cp lab.local.example.yaml lab.local.yaml and set trace_root")
    tr = local.trace_root
    _status(bool(tr and tr.is_dir()), f"trace_root: {tr}", "set trace_root in lab.local.yaml")
    missing = [w for w in KNOWN_WORKLOADS if local.trace_path(w) is None]
    for w in KNOWN_WORKLOADS:
        p = local.trace_path(w)
        _status(p is not None, f"trace {w}: {p or 'MISSING'}")
    if missing:
        print(f"      -> {len(missing)} trace(s) missing; place them under trace_root as "
              "<workload>.champsimtrace.xz or map them under `traces:`. Nothing is downloaded.")

    local.output_dir.mkdir(parents=True, exist_ok=True)
    free_gb = shutil.disk_usage(local.output_dir).free / 1e9
    ok &= _status(free_gb > 10, f"free disk at {local.output_dir}: {free_gb:.1f} GB", "need >10 GB")
    print("doctor: environment ready" if ok and not missing else
          "doctor: issues found (traces only needed for running simulations)")
    return 0 if ok else 1


def cmd_plan(args) -> int:
    plan, _ = _load_plan_raw(args)
    local = load_local(args.local)
    if getattr(args, "json", False):  # machine-readable, used by the GUI; no hashing/builds
        import json
        base = load_plan(args.plan)
        print(json.dumps({"id": plan.id, "base_id": base.id, "name": plan.name,
                          "description": plan.description,
                          "default_warmup": base.warmup, "default_simulation": base.simulation,
                          "warmup": plan.warmup, "simulation": plan.simulation,
                          "prefetchers": plan.prefetchers, "workloads": plan.workloads,
                          "workers": plan.workers, "budget_hours": plan.budget_hours,
                          "missing_traces": [w for w in plan.workloads if local.trace_path(w) is None],
                          "export_dir": str(local.export_dir) if local.export_dir else None}))
        return 0
    from lab.builder import Builder, build_spec, compiler_info, source_fingerprint
    fp, cc = source_fingerprint(), compiler_info()
    builder = Builder(local)
    jobs = plan.jobs()
    print(f"Experiment : {plan.id} ({plan.name})")
    if plan.description:
        print(f"Description: {plan.description}")
    print(f"Warmup     : {plan.warmup:,}")
    print(f"Simulation : {plan.simulation:,}")
    print(f"Prefetchers: {', '.join(f'{p}({m})' for p, m in zip(plan.prefetchers, plan.modules()))}")
    print(f"Workloads  : {', '.join(plan.workloads)}")
    print(f"Jobs       : {len(jobs)} ({len(plan.prefetchers)} x {len(plan.workloads)}), workers={plan.workers}")
    print("Builds     :")
    for p in plan.prefetchers:
        spec = build_spec(p, source_fp=fp, compiler=cc)
        print(f"  {p:10s} {spec.build_hash}  {'cached' if builder.is_built(spec) else 'NEEDS BUILD'}")
    missing = [w for w in plan.workloads if local.trace_path(w) is None]
    print(f"Traces     : {len(plan.workloads) - len(missing)}/{len(plan.workloads)} found"
          + (f" (missing: {', '.join(missing)})" if missing else ""))
    return 0


def cmd_build(args) -> int:
    from lab.builder import Builder, BuildError, build_spec, compiler_info, source_fingerprint
    local = load_local(args.local)
    if args.jobs:
        local.make_jobs = args.jobs
    if args.plan:
        prefetchers = load_plan(args.plan).prefetchers
    else:
        if args.prefetcher not in PREFETCHER_ALIASES:
            print(f"error: unknown prefetcher {args.prefetcher!r}; known: {', '.join(PREFETCHER_ALIASES)}")
            return 2
        prefetchers = [args.prefetcher]

    fp, cc = source_fingerprint(), compiler_info()
    builder = Builder(local)
    failed = []
    for p in prefetchers:  # sequential on purpose
        spec = build_spec(p, source_fp=fp, compiler=cc)
        cached = builder.is_built(spec) and not args.force
        if args.dry_run:
            print(f"[dry-run] {p:10s} {spec.build_hash} -> {builder.build_dir(spec)} "
                  f"{'(cached)' if cached else '(would build)'}")
            if not cached:
                configure, make = builder.commands(spec, builder.tmp_dir / f"build-{spec.build_hash}-PID")
                print(f"          {' '.join(configure)}\n          {' '.join(make)}")
            continue
        if cached:
            print(f"{p:10s} {spec.build_hash} cached")
            continue
        print(f"{p:10s} {spec.build_hash} building (make -j{local.make_jobs}) ...", flush=True)
        try:
            d = builder.build(spec, force=args.force)
            print(f"{p:10s} {spec.build_hash} OK -> {d}")
        except BuildError as e:
            print(f"{p:10s} {spec.build_hash} FAILED: {e}")
            failed.append(p)
    return 1 if failed else 0


def _queue(local):
    from lab.scheduler import Queue
    return Queue(local.output_dir / "state" / "prefetchlab.db")


_COUNT_UNITS = {"K": 10**3, "M": 10**6, "B": 10**9, "G": 10**9}


def parse_count(text) -> int:
    """Instruction count: 200000000, 200_000_000, 200M, 1.5B, 500K."""
    t = str(text).strip().upper().replace("_", "").replace(",", "")
    if not t:
        raise ConfigError("empty instruction count")
    mult = _COUNT_UNITS.get(t[-1], 1)
    num = t[:-1] if t[-1] in _COUNT_UNITS else t
    try:
        value = float(num) * mult
    except ValueError:
        raise ConfigError(f"invalid instruction count {text!r} (use e.g. 50M, 200000000)") from None
    if value < 0 or value != int(value):
        raise ConfigError(f"invalid instruction count {text!r}")
    return int(value)


def fmt_count(n: int) -> str:
    for unit, mult in (("B", 10**9), ("M", 10**6), ("K", 10**3)):
        if n and n % mult == 0:
            return f"{n // mult}{unit}"
    return str(n)


def _load_plan_raw(args):
    """Plan YAML with --warmup/--simulation overrides applied. A run with non-default
    lengths becomes its own experiment `<ID>-w<warmup>-s<sim>` so its results are never
    mixed with default-length results."""
    import copy
    import yaml
    from lab.config import parse_plan
    base = load_plan(args.plan)  # first: a missing/invalid plan is a ConfigError, not a traceback
    raw = yaml.safe_load(Path(args.plan).read_text(encoding="utf-8"))
    w = parse_count(args.warmup) if getattr(args, "warmup", None) else base.warmup
    s = parse_count(args.simulation) if getattr(args, "simulation", None) else base.simulation
    if s <= 0:
        raise ConfigError("--simulation must be > 0")
    if (w, s) == (base.warmup, base.simulation):
        return base, raw
    raw = copy.deepcopy(raw)
    raw["experiment"]["id"] = f"{base.id}-w{fmt_count(w)}-s{fmt_count(s)}"
    raw["experiment"]["name"] = f"{base.name} (warmup {fmt_count(w)}, sim {fmt_count(s)})"
    raw.setdefault("simulation", {})
    raw["simulation"]["warmup"], raw["simulation"]["simulation"] = w, s
    plan = parse_plan(raw)
    plan.source = base.source
    return plan, raw


def _selection(args, plan):
    """Partial-run selection from --prefetchers/--workloads. Returns (pfs, wls) sets or
    (None, None) for a full run. The `no` baseline is added unless --no-baseline."""
    def parse(value, known, what):
        if not value:
            return None
        items = [x.strip() for x in value.split(",") if x.strip()]
        bad = [x for x in items if x not in known]
        if bad:
            raise ConfigError(f"--{what}: not in plan: {', '.join(bad)} (plan has: {', '.join(known)})")
        return set(items)
    pfs = parse(getattr(args, "prefetchers", None), plan.prefetchers, "prefetchers")
    wls = parse(getattr(args, "workloads", None), plan.workloads, "workloads")
    if pfs is not None and not getattr(args, "no_baseline", False) and "no" in plan.prefetchers:
        pfs.add("no")
    return pfs, wls


def _only(pfs, wls):
    if pfs is None and wls is None:
        return None
    return lambda r: (pfs is None or r["prefetcher"] in pfs) and (wls is None or r["workload"] in wls)


def _execute(args, local, plan, plan_path: str, raw: dict, queue, reset_failed=False) -> int:
    from lab.builder import Builder
    from lab.runner import Runner, fmt_s, parse_duration, prepare_jobs
    pfs, wls = _selection(args, plan)
    if pfs is not None or wls is not None:
        print(f"partial run: prefetchers={','.join(p for p in plan.prefetchers if pfs is None or p in pfs)} "
              f"workloads={','.join(w for w in plan.workloads if wls is None or w in wls)}")
    specs = prepare_jobs(plan, local, Builder(local), build=not args.no_build, build_only=pfs)
    reg = queue.register(plan.id, plan_path, raw, specs, max_attempts=1 + plan.retry)
    if reset_failed:
        print(f"retry: {queue.reset_failed(plan.id)} FAILED job(s) reset to PENDING")
    workers = args.workers or plan.workers
    budget = args.budget if args.budget is not None else plan.budget_hours
    budget_s = parse_duration(budget) if budget is not None else None
    margin = parse_duration(args.drain_margin) if args.drain_margin else None
    c = queue.counts(plan.id)
    print(f"{plan.id}: {reg['total']} jobs ({reg['new']} new) | done {c['DONE']}, "
          f"to run {c['PENDING'] + c['INTERRUPTED']}, failed {c['FAILED']} | workers={workers} "
          f"budget={fmt_s(budget_s) if budget_s else 'none'}")
    runner = Runner(queue, plan.id, local.output_dir / "raw", workers=workers,
                    budget_s=budget_s, drain_margin_s=margin, only=_only(pfs, wls))
    try:
        res = runner.run()
    except RuntimeError as e:
        print(f"error: {e}")
        return 3
    print(f"finished: done {res['DONE']}, failed {res['FAILED']}, interrupted {res['INTERRUPTED']}, "
          f"pending {res['PENDING']}" + (f" (stopped: {res['drain_reason']})" if res["drain_reason"] else ""))
    if res["PENDING"] or res["INTERRUPTED"]:
        print(f"resume with: python3 lab.py resume --experiment {plan.id}")
    if res["DONE"] and not args.no_post:
        _post_process(args, plan.id)
    return 0 if res["FAILED"] == 0 else 1


def _post_process(args, experiment: str) -> None:
    """After a run: collect -> report -> export. Failures are reported, not raised."""
    import argparse
    ns = argparse.Namespace(local=args.local, experiment=experiment, out=None, results=None, dest=None,
                            no_export=False)
    print("== post-processing: collect, report, export ==")
    for name, fn in (("collect", cmd_collect), ("report", cmd_report)):
        try:
            fn(ns)
        except Exception as e:  # keep the run result; post-processing can be redone manually
            print(f"[post] {name} failed: {e} (rerun: python3 lab.py {name} --experiment {experiment})")
            return


def cmd_export(args) -> int:
    from lab.exporter import export_experiment
    local = load_local(args.local)
    dest_root = Path(args.dest).expanduser() if args.dest else local.export_dir
    if dest_root is None:
        print("export: no export_dir in lab.local.yaml and no --dest given; skipped")
        return 0
    src = REPO_ROOT / "research" / "results" / args.experiment
    dest = export_experiment(src, dest_root)
    print(f"exported -> {dest} (index: {dest_root / 'INDEX.md'})")
    return 0


def cmd_run(args) -> int:
    plan, raw = _load_plan_raw(args)
    if plan.id != load_plan(args.plan).id:
        print(f"custom length: warmup {plan.warmup:,}, simulation {plan.simulation:,} "
              f"-> experiment {plan.id}")
    local = load_local(args.local)
    return _execute(args, local, plan, str(args.plan), raw, _queue(local))


def _from_db(args, reset_failed=False) -> int:
    import json
    from lab.config import parse_plan
    local = load_local(args.local)
    queue = _queue(local)
    row = queue.experiment(args.experiment)
    if row is None:
        print(f"error: unknown experiment {args.experiment!r}; known: {', '.join(queue.experiments()) or 'none'}")
        return 2
    raw = json.loads(row["plan_json"])
    return _execute(args, local, parse_plan(raw), row["plan_path"], raw, queue, reset_failed)


def cmd_resume(args) -> int:
    return _from_db(args)


def cmd_retry(args) -> int:
    return _from_db(args, reset_failed=True)


def _status_json(queue, exp: str) -> dict:
    import json
    import time
    from lab.runner import eta_seconds
    row = queue.experiment(exp)
    if row is None:
        return {"experiment": exp, "known": False}
    plan = json.loads(row["plan_json"])
    workers = (plan.get("execution") or {}).get("workers", 2)
    live = [dict(r) for r in queue.db.execute("SELECT * FROM runners WHERE experiment=?", (exp,))
            if queue.runner_alive(r)]
    jobs = [{k: r[k] for k in ("job_id", "prefetcher", "workload", "status", "attempts",
                                "max_attempts", "started_at", "duration", "error")}
            for r in queue.jobs(exp)]
    return {"experiment": exp, "known": True, "now": time.time(), "counts": queue.counts(exp),
            "runner": {"pid": live[0]["pid"], "started": live[0]["started"]} if live else None,
            "eta_s": eta_seconds(queue, exp, workers), "workers": workers, "jobs": jobs}


def cmd_status(args) -> int:
    from lab.runner import eta_seconds, fmt_s
    local = load_local(args.local)
    queue = _queue(local)
    if getattr(args, "json", False):
        import json
        if not args.experiment:
            print(json.dumps({"experiments": [
                {"id": e, "running": _status_json(queue, e).get("runner") is not None}
                for e in queue.experiments()]}))
        else:
            print(json.dumps(_status_json(queue, args.experiment)))
        return 0
    exps = [args.experiment] if args.experiment else queue.experiments()
    if not exps:
        print("no experiments registered yet")
        return 0
    for exp in exps:
        if queue.experiment(exp) is None:
            print(f"error: unknown experiment {exp!r}")
            return 2
        jobs = queue.jobs(exp)
        c = queue.counts(exp)
        live = [r for r in queue.db.execute("SELECT * FROM runners WHERE experiment=?", (exp,))
                if queue.runner_alive(r)]
        import json
        workers = (json.loads(queue.experiment(exp)["plan_json"]).get("execution") or {}).get("workers", 2)
        print(f"== {exp}: {len(jobs)} jobs | " + ", ".join(f"{k} {v}" for k, v in c.items())
              + f" | runner {'ACTIVE pid ' + str(live[0]['pid']) if live else 'none'}"
              + f" | ETA({workers}w) {fmt_s(eta_seconds(queue, exp, workers))}")
        by_wl: dict[str, list] = {}
        for r in jobs:
            by_wl.setdefault(r["workload"], []).append(r)
        for wl, rows in by_wl.items():
            done = sum(r["status"] == "DONE" for r in rows)
            print(f"  {wl:22s} {done}/{len(rows)} {'COMPLETE' if done == len(rows) else ''}")
        if args.experiment:
            for r in jobs:
                if r["status"] != "PENDING":
                    extra = f" {fmt_s(r['duration'])}" if r["duration"] else ""
                    extra += f" ({r['error']})" if r["error"] else ""
                    print(f"    {r['status']:11s} {r['job_id']}{extra}")
    return 0


def _analyze(args):
    """Load experiment jobs from the queue and run parsing + validation."""
    import json
    from lab import validator as V
    local = load_local(args.local)
    queue = _queue(local)
    exp = queue.experiment(args.experiment)
    if exp is None:
        raise ConfigError(f"unknown experiment {args.experiment!r}; known: "
                          f"{', '.join(queue.experiments()) or 'none'}")
    jobs = []
    for r in queue.jobs(args.experiment):
        j = dict(r)
        j["params"] = json.loads(j["params"] or "{}")
        jobs.append(j)
    source_fps, builds = {}, {}
    for j in jobs:
        meta = local.output_dir / "builds" / j["build_hash"] / "metadata.json"
        if j["build_hash"] not in source_fps and meta.is_file():
            m = json.loads(meta.read_text())
            source_fps[j["build_hash"]] = m.get("source_fingerprint")
            builds[j["prefetcher"]] = {k: m.get(k) for k in (
                "build_hash", "module", "source_fingerprint", "config_sha256", "executable_sha256",
                "git", "compiler", "timestamp")}
    rows, issues = V.analyze(jobs, source_fps)
    return local, exp, jobs, builds, rows, issues


def _print_validation(doc) -> None:
    c = doc["counts"]
    print(f"{doc['experiment']}: {doc['jobs']} jobs, {doc['included']} included | "
          f"{'COMPLETE' if doc['complete'] else 'INCOMPLETE'} | errors {c['error']}, "
          f"warnings {c['warning']}, info {c['info']}, not done {c['incomplete']}")
    for i in doc["issues"]:
        if i["level"] in ("error", "warning"):
            print(f"  [{i['level']}] {i['job_id']} {i['code']}: {i['message']}")


def cmd_validate(args) -> int:
    from lab import validator as V
    _, exp, _, _, rows, issues = _analyze(args)
    doc = V.validation_doc(exp["id"], rows, issues)
    _print_validation(doc)
    return 1 if doc["counts"]["error"] else 0


def cmd_collect(args) -> int:
    import datetime as dt
    import json
    from lab import validator as V
    from lab.builder import git_info
    local, exp, jobs, builds, rows, issues = _analyze(args)
    out = Path(args.out) if args.out else REPO_ROOT / "research" / "results" / exp["id"]
    V.ensure_output_dir(out)
    doc = V.validation_doc(exp["id"], rows, issues)
    V.write_csv(rows, out / "summary.csv")
    (out / "validation.json").write_text(json.dumps(doc, indent=2) + "\n")
    manifest = {
        "generator": V.GENERATOR,
        "experiment": exp["id"],
        "plan_path": exp["plan_path"],
        "plan": json.loads(exp["plan_json"]),
        "generated": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
        "complete": doc["complete"],
        "jobs_total": len(rows),
        "jobs_done": sum(r["status"] == "DONE" for r in rows),
        "jobs_included": doc["included"],
        "excluded": [{"job_id": r["job_id"], "status": r["status"], "errors": r["n_errors"]}
                     for r in rows if not r["included"]],
        "git": git_info(),
        "builds": builds,
        "traces": {j["workload"]: {"path": j["trace_path"], "fingerprint": j["trace_fp"]} for j in jobs},
        "raw_dirs": {j["job_id"]: j["out_dir"] for j in jobs if j["out_dir"]},
        "metric_definitions": V.METRIC_DEFINITIONS,
        "na_marker": V.NA,
        "files": ["summary.csv", "validation.json", "manifest.json"],
    }
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2, default=str) + "\n")
    _print_validation(doc)
    print(f"wrote {out}/{{summary.csv, validation.json, manifest.json}}")
    if not args.out:
        from lab.research_docs import ensure_templates, update_experiment_index
        ensure_templates(REPO_ROOT / "research")
        print(f"updated {update_experiment_index(REPO_ROOT / 'research')}")
    return 1 if doc["counts"]["error"] else 0


def cmd_publish(args) -> int:
    import json
    from lab.git_manager import GitSettings, PublishError, make_plan, publish
    local = load_local(args.local)
    res_dir = REPO_ROOT / "research" / "results" / args.experiment
    man_path = res_dir / "manifest.json"
    if not man_path.is_file():
        print(f"error: {man_path} not found; run collect/report first")
        return 2
    man = json.loads(man_path.read_text())
    settings = GitSettings.from_sources((man.get("plan") or {}).get("git"), local.git)
    plan = make_plan(REPO_ROOT, local.output_dir, args.experiment, settings, man)
    try:
        res = publish(REPO_ROOT, plan, settings, dry_run=args.dry_run)
    except PublishError as e:
        print(f"publish: {e} (local results are untouched)")
        return 1
    return 0 if res.get("push") != "failed" else 1


def cmd_archive_log(args) -> int:
    """Copy a weekend log next to exported results (<export_dir>/logs/)."""
    import shutil
    local = load_local(args.local)
    src = Path(args.file)
    if not local.export_dir or not src.is_file():
        return 0
    dest = local.export_dir / "logs"
    dest.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(src, dest / src.name)
    print(f"log archived: {dest / src.name}")
    return 0


def cmd_weekend(args) -> int:
    """Unattended pipeline used by run_weekend.bat: doctor -> run/resume -> collect ->
    validate -> report -> export -> (opt-in) publish -> final status."""
    import argparse as _ap
    import json
    import time
    t0 = time.time()
    print(f"=== PrefetchLab weekend run: {args.plan} | workers {args.workers} | budget {args.budget} ===")
    print("--- doctor ---")
    if cmd_doctor(args) != 0:
        print("=== ABORTED: doctor reported environment problems (see [!!] lines above) ===")
        return 2
    plan, _ = _load_plan_raw(args)
    local = load_local(args.local)
    queue = _queue(local)
    existing = queue.experiment(plan.id) is not None
    queue.close()
    print(f"--- {'resume (existing experiment; DONE jobs are kept)' if existing else 'new experiment'}: {plan.id} ---")
    pfs, wls = _selection(args, plan)
    ns = _ap.Namespace(local=args.local, plan=args.plan, workers=args.workers, budget=args.budget,
                       drain_margin=None, no_build=False, no_post=False,
                       prefetchers=args.prefetchers, workloads=args.workloads, no_baseline=args.no_baseline,
                       warmup=args.warmup, simulation=args.simulation)
    rc = cmd_run(ns)

    if plan.git.get("auto_commit"):
        print("--- publish (enabled in plan) ---")
        cmd_publish(_ap.Namespace(local=args.local, experiment=plan.id, dry_run=False))
    else:
        print("--- publish skipped (plan git.auto_commit is false) ---")

    queue = _queue(local)
    sel = _only(pfs, wls)
    c = {s: 0 for s in ("PENDING", "RUNNING", "DONE", "FAILED", "INTERRUPTED")}
    for r in queue.jobs(plan.id):
        if sel is None or sel(r):
            c[r["status"]] += 1
    queue.close()
    val = REPO_ROOT / "research" / "results" / plan.id / "validation.json"
    errors = json.loads(val.read_text())["counts"]["error"] if val.is_file() else "NA"
    total = sum(c.values())
    state = ("COMPLETE" if c["DONE"] == total else
             "FAILED JOBS" if c["FAILED"] else "INCOMPLETE (run again to resume)")
    scope = "selected jobs" if sel else "all jobs"
    print(f"=== {plan.id} ({scope}): {state} | done {c['DONE']}/{total}, failed {c['FAILED']}, "
          f"interrupted {c['INTERRUPTED']}, pending {c['PENDING']} | validation errors {errors} | "
          f"elapsed {(time.time() - t0) / 3600:.2f} h ===")
    if local.export_dir:
        print(f"results: {local.export_dir}/{plan.id}/report.html")
    if rc == 3:
        return 3
    return 0 if state == "COMPLETE" else (1 if c["FAILED"] else 4)


def cmd_report(args) -> int:
    from lab.reporter import build_report
    out = Path(args.results) if args.results else REPO_ROOT / "research" / "results" / args.experiment
    res = build_report(out)
    a = res["analysis"]
    print(f"{a.experiment}: {len(res['figures'])} figure(s), geomean set {len(a.geo_workloads)} "
          f"workload(s), {len(a.regressions)} regression case(s)")
    print(f"wrote {out}/report.md, report.html, figures/")
    if not args.results and not getattr(args, "no_export", False):
        cmd_export(argparse.Namespace(local=args.local, experiment=args.experiment, dest=None))
    return 0


def cmd_stop(args) -> int:
    """Signal the live runner of an experiment: SIGINT = drain (finish running jobs),
    SIGTERM (--now) = stop immediately (running jobs -> INTERRUPTED)."""
    import os
    import signal
    import socket
    local = load_local(args.local)
    queue = _queue(local)
    live = [r for r in queue.db.execute("SELECT * FROM runners WHERE experiment=?", (args.experiment,))
            if queue.runner_alive(r)]
    if not live:
        print(f"no live runner for {args.experiment}")
        return 1
    r = live[0]
    if r["host"] != socket.gethostname():
        print(f"runner is on another host ({r['host']}); cannot signal it")
        return 1
    os.kill(r["pid"], signal.SIGTERM if args.now else signal.SIGINT)
    print(f"sent {'SIGTERM (stop now)' if args.now else 'SIGINT (drain)'} to runner pid {r['pid']}")
    return 0


def cmd_clear(args) -> int:
    """Reset queue state. Default: unfinished jobs only (INTERRUPTED/FAILED/stale RUNNING
    -> PENDING, partial outputs deleted, orphaned simulations terminated; DONE kept).
    --all-jobs: forget the experiment entirely (queue rows + raw outputs). Collected
    results (research/results/<exp>) and exports are never deleted here."""
    import shutil as _sh
    local = load_local(args.local)
    queue = _queue(local)
    exps = queue.experiments() if args.experiment == "ALL" else [args.experiment]
    if args.experiment != "ALL" and queue.experiment(args.experiment) is None:
        print(f"error: unknown experiment {args.experiment!r}; known: {', '.join(queue.experiments()) or 'none'}")
        return 2
    busy = [e for e in exps if queue.live_runner(e)]
    if busy:
        print(f"refused: runner still active for {', '.join(busy)} "
              f"(stop it first: python3 lab.py stop --experiment {busy[0]} --now)")
        return 3
    raw_root = (local.output_dir / "raw").resolve()
    freed = 0

    def rm(path: Path):
        nonlocal freed
        path = path.resolve()
        if raw_root not in path.parents or not path.is_dir():   # never outside .prefetchlab/raw
            return
        freed += sum(f.stat().st_size for f in path.rglob("*") if f.is_file())
        _sh.rmtree(path)

    for exp in exps:
        killed = queue.recover_stale(exp)
        if args.all_jobs:
            n = queue.delete_experiment(exp)
            rm(raw_root / exp)
            print(f"{exp}: removed from queue ({n} job rows), raw outputs deleted"
                  + (f", {killed} orphaned simulation(s) stopped" if killed else ""))
        else:
            queue.reset_unfinished(exp)
            keep = {Path(r["out_dir"]).resolve() for r in queue.jobs(exp)
                    if r["status"] == "DONE" and r["out_dir"]}
            exp_dir = raw_root / exp
            removed = 0
            if exp_dir.is_dir():
                for d in exp_dir.iterdir():
                    if d.is_dir() and d.resolve() not in keep:
                        rm(d)
                        removed += 1
            c = queue.counts(exp)
            print(f"{exp}: unfinished jobs reset -> PENDING {c['PENDING']}, DONE kept {c['DONE']}; "
                  f"{removed} partial output dir(s) deleted"
                  + (f", {killed} orphaned simulation(s) stopped" if killed else ""))
    queue.vacuum()
    print(f"freed {freed / 1e6:.1f} MB; collected results and exports were not touched")
    return 0


def _add_length_opts(p):
    p.add_argument("--warmup", help="override warmup instructions (e.g. 10M); default: plan")
    p.add_argument("--simulation", help="override simulation instructions (e.g. 50M); default: plan")


def _add_select_opts(p):
    p.add_argument("--prefetchers", help="partial run: comma list of plan prefetchers ('no' added "
                                         "automatically as baseline)")
    p.add_argument("--workloads", help="partial run: comma list of plan workloads")
    p.add_argument("--no-baseline", action="store_true", help="do not auto-add the 'no' baseline")


def _add_exec_opts(p):
    _add_select_opts(p)
    p.add_argument("--no-post", action="store_true", help="skip collect/report/export after the run")
    p.add_argument("--workers", type=int, help="parallel simulations (default: plan, else 2)")
    p.add_argument("--budget", help="time budget, e.g. 36h, 90m (default: plan budget_hours)")
    p.add_argument("--drain-margin", help="stop launching unestimated jobs this close to the deadline")
    p.add_argument("--no-build", action="store_true", help="fail instead of building missing variants")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="lab.py", description="PrefetchLab experiment automation")
    ap.add_argument("--local", type=Path, default=None, help="local config (default: lab.local.yaml)")
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("doctor", help="check environment, config, traces, disk")

    p = sub.add_parser("plan", help="show experiment matrix and build requirements")
    p.add_argument("--plan", required=True, type=Path)
    p.add_argument("--json", action="store_true", help="machine-readable plan summary (GUI)")
    _add_length_opts(p)

    b = sub.add_parser("build", help="build simulator variants")
    g = b.add_mutually_exclusive_group(required=True)
    g.add_argument("--plan", type=Path)
    g.add_argument("--prefetcher")
    b.add_argument("--dry-run", action="store_true")
    b.add_argument("--force", action="store_true", help="rebuild even if cached")
    b.add_argument("-j", "--jobs", type=int, help="override make parallelism")

    r = sub.add_parser("run", help="run (or continue) an experiment plan")
    r.add_argument("--plan", required=True, type=Path)
    _add_length_opts(r)
    _add_exec_opts(r)
    for name, hlp in (("resume", "continue a registered experiment"),
                      ("retry", "reset FAILED jobs to PENDING and continue")):
        x = sub.add_parser(name, help=hlp)
        x.add_argument("--experiment", required=True)
        _add_exec_opts(x)
    s = sub.add_parser("status", help="show experiment progress")
    s.add_argument("--experiment")
    s.add_argument("--json", action="store_true", help="machine-readable output (GUI)")
    c = sub.add_parser("collect", help="parse results into research/results/<exp>/")
    c.add_argument("--experiment", required=True)
    c.add_argument("--out", help="output directory (default: research/results/<exp>)")
    v = sub.add_parser("validate", help="check result data without writing files")
    v.add_argument("--experiment", required=True)
    rp = sub.add_parser("report", help="analysis report from collected results")
    rp.add_argument("--experiment", required=True)
    rp.add_argument("--results", help="results directory (default: research/results/<exp>)")
    rp.add_argument("--no-export", action="store_true", help="do not copy to export_dir")
    ex = sub.add_parser("export", help="copy results + raw outputs to export_dir (lab.local.yaml)")
    ex.add_argument("--experiment", required=True)
    ex.add_argument("--dest", help="override export_dir")
    pb = sub.add_parser("publish", help="commit results to the results branch (opt-in via plan git.*)")
    pb.add_argument("--experiment", required=True)
    pb.add_argument("--dry-run", action="store_true", help="check and describe only")
    wk = sub.add_parser("weekend", help="unattended pipeline (used by run_weekend.bat)")
    wk.add_argument("--plan", required=True, type=Path)
    wk.add_argument("--workers", type=int, default=2)
    wk.add_argument("--budget", default="36h")
    _add_length_opts(wk)
    _add_select_opts(wk)
    cl = sub.add_parser("clear", help="reset unfinished jobs (or --all-jobs: forget the experiment)")
    cl.add_argument("--experiment", required=True, help="experiment id, or ALL")
    cl.add_argument("--all-jobs", action="store_true",
                    help="also drop DONE jobs and all raw outputs (results/exports are kept)")
    st = sub.add_parser("stop", help="ask the live runner to drain (or --now: stop immediately)")
    st.add_argument("--experiment", required=True)
    st.add_argument("--now", action="store_true")
    al = sub.add_parser("archive-log", help=argparse.SUPPRESS)
    al.add_argument("--file", required=True)

    args = ap.parse_args(argv)
    # Windows launchers may pass `experiments\x.yaml`, `D:\...` or `\\wsl.localhost\...`.
    if getattr(args, "plan", None):
        args.plan = str(normalize_path(args.plan))
    if getattr(args, "local", None):
        args.local = normalize_path(args.local)
    if getattr(args, "workers", None) is not None and args.workers < 1:
        print("error: --workers must be >= 1")
        return 2
    cmds = {"doctor": cmd_doctor, "plan": cmd_plan, "build": cmd_build, "run": cmd_run,
            "resume": cmd_resume, "retry": cmd_retry, "status": cmd_status,
            "collect": cmd_collect, "validate": cmd_validate, "report": cmd_report,
            "export": cmd_export, "publish": cmd_publish, "weekend": cmd_weekend,
            "archive-log": cmd_archive_log, "stop": cmd_stop, "clear": cmd_clear}
    try:
        return cmds[args.cmd](args)
    except ConfigError as e:
        print(f"config error: {e}")
        return 2
    except Exception as e:  # BuildError etc.: concise message instead of a traceback
        if type(e).__name__ != "BuildError":
            raise
        print(f"build error: {e}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
