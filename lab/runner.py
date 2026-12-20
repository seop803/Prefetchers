"""Parallel simulation runner with resume, retry, time budget and graceful shutdown.

Shutdown semantics:
- Graceful drain (first Ctrl+C, or budget: next job's estimated finish would pass the
  deadline): no new jobs start; running jobs finish normally and are recorded.
- Hard stop (second Ctrl+C, SIGTERM, or hard deadline reached): running simulations get
  SIGTERM (SIGKILL after a grace period) and are marked INTERRUPTED. They restart from
  the beginning on resume (no simulator checkpointing); attempts are not consumed.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import shutil
import signal
import sqlite3
import subprocess
import threading
import time
from pathlib import Path

from . import scheduler as sq
from .config import ConfigError, LocalConfig, Plan

COMPLETION_MARKER = b"ChampSim completed all CPUs"


def parse_duration(text) -> float:
    """'36h', '90m', '2d', '45s', '1.5h'; a bare number means hours. Returns seconds."""
    if isinstance(text, (int, float)) and not isinstance(text, bool):
        return float(text) * 3600
    m = re.fullmatch(r"\s*([0-9]*\.?[0-9]+)\s*([smhd]?)\s*", str(text))
    if not m:
        raise ConfigError(f"invalid duration {text!r}; use e.g. 36h, 90m, 2d")
    value = float(m.group(1)) * {"s": 1, "m": 60, "h": 3600, "d": 86400, "": 3600}[m.group(2)]
    if value <= 0:
        raise ConfigError(f"duration must be positive: {text!r}")
    return value


def fmt_s(seconds) -> str:
    if seconds is None:
        return "?"
    seconds = int(seconds)
    h, rem = divmod(seconds, 3600)
    return f"{h}h{rem // 60:02d}m" if h else f"{rem // 60}m{rem % 60:02d}s"


def job_priority(plan: Plan, prefetcher: str, workload: str) -> int:
    """Workload-major order; within a workload the no-prefetch baseline runs first,
    so finished workloads form complete, analyzable groups."""
    wi = plan.workloads.index(workload)
    pi = 0 if prefetcher == "no" else 1 + plan.prefetchers.index(prefetcher)
    return wi * 100 + pi


def prepare_jobs(plan: Plan, local: LocalConfig, builder, build: bool = True, log=print,
                 build_only: set | None = None) -> list[sq.JobSpec]:
    """Resolve traces and builds into JobSpecs. Builds missing variants (sequentially);
    with `build_only`, other variants only get their (identity) hash computed."""
    from .builder import build_spec, compiler_info, source_fingerprint

    missing = [w for w in plan.workloads if local.trace_path(w) is None]
    if missing:
        raise ConfigError(f"missing traces: {', '.join(missing)} (see `lab.py doctor`)")
    fp, cc = source_fingerprint(), compiler_info()
    exes = {}
    for p in plan.prefetchers:
        spec = build_spec(p, source_fp=fp, compiler=cc)
        if (build_only is None or p in build_only) and not builder.is_built(spec):
            if not build:
                raise ConfigError(f"build for {p} ({spec.build_hash}) missing; run `lab.py build`")
            log(f"building {p} ({spec.build_hash}) ...")
            builder.build(spec)
        exes[p] = (spec.build_hash, str(builder.executable(spec)))
    traces = {w: local.trace_path(w) for w in plan.workloads}
    tfps = {w: sq.trace_fingerprint(t) for w, t in traces.items()}
    specs = []
    for job in plan.jobs():
        bh, exe = exes[job.prefetcher]
        specs.append(sq.JobSpec(
            experiment=plan.id, job_id=job.job_id, prefetcher=job.prefetcher, module=job.module,
            workload=job.workload, trace_path=str(traces[job.workload]), trace_fp=tfps[job.workload],
            build_hash=bh, exe=exe, warmup=plan.warmup, simulation=plan.simulation,
            priority=job_priority(plan, job.prefetcher, job.workload),
            params={"cores": plan.cores}))
    return specs


def job_out_dir(out_root: Path, row) -> Path:
    return out_root / row["experiment"] / f"{row['job_id']}__{row['job_key'][:8]}"


def sim_command(row, out_dir: Path) -> list[str]:
    return [row["exe"], "--warmup-instructions", str(row["warmup"]),
            "--simulation-instructions", str(row["simulation"]),
            f"--json={out_dir / 'stats.json'}", row["trace_path"]]


def stdout_completed(path: Path) -> bool:
    """Stream the log (never load it whole) looking for the completion marker."""
    tail = b""
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            if COMPLETION_MARKER in tail + chunk:
                return True
            tail = chunk[-len(COMPLETION_MARKER):]
    return False


def eta_seconds(queue: sq.Queue, experiment: str, workers: int) -> float | None:
    rows = [r for r in queue.jobs(experiment) if r["status"] in (*sq.RUNNABLE, sq.RUNNING)]
    if not rows:
        return 0.0
    ests = [queue.estimate(r) for r in rows]
    known = [e for e in ests if e is not None]
    if not known:
        return None
    avg = sum(known) / len(known)
    total = 0.0
    now = time.time()
    for r, e in zip(rows, ests):
        e = e if e is not None else avg
        if r["status"] == sq.RUNNING and r["started_at"]:
            e = max(0.0, e - (now - r["started_at"]))
        total += e
    return total / max(1, workers)


class RunnerBusy(RuntimeError):
    """Another live runner owns the experiment."""


def _raise_interrupt(*_):
    raise KeyboardInterrupt


@contextlib.contextmanager
def experiment_lock(queue: sq.Queue, experiment: str, heartbeat_s: float = 10.0):
    """Exclusive right to change an experiment, from before the first queue change until
    post-processing is finished. Yields the runner_id; raises RunnerBusy if taken.

    A thread keeps the heartbeat fresh while the main thread builds or writes reports.
    Outside Runner.run (which has its own handlers) SIGTERM/SIGHUP unwind like Ctrl+C, so
    the lock and build.lock are released."""
    main = threading.current_thread() is threading.main_thread()
    old = {s: signal.signal(s, _raise_interrupt) for s in (signal.SIGTERM, signal.SIGHUP)} if main else {}
    runner_id, stop, beat = None, threading.Event(), None

    def keep_alive():
        db = sqlite3.connect(str(queue.path), timeout=30, isolation_level=None)
        try:
            while not stop.wait(heartbeat_s):
                with contextlib.suppress(sqlite3.Error):  # e.g. busy: next beat retries
                    db.execute("UPDATE runners SET heartbeat=? WHERE runner_id=?", (time.time(), runner_id))
        finally:
            db.close()

    try:
        runner_id = queue.acquire_runner(experiment)
        if runner_id is None:
            raise RunnerBusy(f"another live runner is already executing {experiment}")
        beat = threading.Thread(target=keep_alive, daemon=True)
        beat.start()
        yield runner_id
    finally:
        stop.set()
        if beat is not None:
            beat.join()
        if runner_id is not None:
            queue.release_runner(runner_id)
        for s, handler in old.items():
            signal.signal(s, handler)


class Runner:
    def __init__(self, queue: sq.Queue, experiment: str, out_root: Path, workers: int = 2,
                 budget_s: float | None = None, drain_margin_s: float | None = None,
                 kill_grace_s: float = 30.0, poll_s: float = 0.5, safety: float = 1.1, log=print,
                 only=None):
        self.q, self.exp, self.out_root = queue, experiment, out_root
        self.only = only  # optional predicate(row) -> bool: run only this subset of jobs
        self.workers, self.budget_s, self.kill_grace_s = workers, budget_s, kill_grace_s
        self.poll_s, self.safety, self.log = poll_s, safety, log
        # Used when no runtime estimate exists yet: stop launching this close to the deadline.
        self.drain_margin_s = drain_margin_s if drain_margin_s is not None else (
            min(3600.0, 0.1 * budget_s) if budget_s else 0.0)
        self.running: dict[str, tuple] = {}
        self.draining = False
        self.hard_stop = False
        self.drain_reason = ""

    # -- signals --------------------------------------------------------------
    def _on_sigint(self, *_):
        if not self.draining:
            self.draining, self.drain_reason = True, "Ctrl+C"
            self.log("\n[drain] Ctrl+C: no new jobs; waiting for running jobs. Ctrl+C again to stop now.")
        else:
            self.hard_stop = True
            self.log("\n[stop] second Ctrl+C: terminating running jobs (marked INTERRUPTED).")

    def _on_sigterm(self, *_):
        self.draining = self.hard_stop = True

    # -- process handling -----------------------------------------------------
    def _launch(self, row, runner_id: str):
        out_dir = job_out_dir(self.out_root, row)
        if out_dir.exists():
            shutil.rmtree(out_dir)  # discard partial output of an interrupted/failed attempt
        out_dir.mkdir(parents=True)
        cmd = sim_command(row, out_dir)
        (out_dir / "job.json").write_text(json.dumps(
            {k: row[k] for k in row.keys() if k not in ("status", "pid", "runner_id")} | {"command": cmd},
            indent=2, default=str) + "\n")
        out = open(out_dir / "stdout.log", "wb")
        err = open(out_dir / "stderr.log", "wb")
        try:
            # New session: terminal Ctrl+C reaches only the runner, which decides.
            proc = subprocess.Popen(cmd, stdout=out, stderr=err, stdin=subprocess.DEVNULL,
                                    start_new_session=True)
        except OSError as e:
            out.close(), err.close()
            self.q.finish(row["job_key"], sq.FAILED, None, f"launch error: {e}")
            self.log(f"[fail] {row['job_id']}: launch error: {e}")
            return
        self.q.set_running_info(row["job_key"], proc.pid, str(out_dir))
        self.running[row["job_key"]] = (proc, out, err, row, out_dir, time.time())
        est = self.q.estimate(row)
        self.log(f"[start] {row['job_id']} (attempt {row['attempts'] + 1}/{row['max_attempts']}, "
                 f"est {fmt_s(est)})")

    def _reap(self):
        for key, (proc, out, err, row, out_dir, t0) in list(self.running.items()):
            rc = proc.poll()
            if rc is None:
                continue
            out.close(), err.close()
            del self.running[key]
            if rc == 0 and stdout_completed(out_dir / "stdout.log"):
                status, error = sq.DONE, None
            else:
                status, error = sq.FAILED, (f"exit code {rc}" if rc != 0 else "completion marker missing")
            final = self.q.finish(key, status, rc, error)
            c = self.q.counts(self.exp)
            total = sum(c.values())
            note = "" if final in (sq.DONE, sq.FAILED) else " -> will retry"
            self.log(f"[{final.lower()}] {row['job_id']} {fmt_s(time.time() - t0)}"
                     f"{' (' + error + ')' if error else ''}{note} | done {c[sq.DONE]}/{total}, "
                     f"failed {c[sq.FAILED]} | ETA {fmt_s(eta_seconds(self.q, self.exp, self.workers))}")

    def _kill_all(self, reason: str):
        for proc, *_ in self.running.values():
            _signal_group(proc, signal.SIGTERM)
        end = time.monotonic() + self.kill_grace_s
        while time.monotonic() < end and any(p.poll() is None for p, *_ in self.running.values()):
            time.sleep(0.1)
        for key, (proc, out, err, row, *_) in list(self.running.items()):
            if proc.poll() is None:
                _signal_group(proc, signal.SIGKILL)
                proc.wait()
            out.close(), err.close()
            self.q.finish(key, sq.INTERRUPTED, proc.returncode, reason)
            self.log(f"[interrupted] {row['job_id']} ({reason})")
        self.running.clear()

    def _may_start(self, row, deadline) -> bool:
        if deadline is None:
            return True
        remaining = deadline - time.monotonic()
        est = self.q.estimate(row)
        if est is not None:
            return est * self.safety <= remaining
        return remaining > self.drain_margin_s

    # -- main loop ------------------------------------------------------------
    def run(self, runner_id: str | None = None) -> dict:
        """`runner_id`: lock already held by the caller (experiment_lock); else taken here."""
        if runner_id is None:
            with experiment_lock(self.q, self.exp) as runner_id:
                return self.run(runner_id)
        old_int = signal.signal(signal.SIGINT, self._on_sigint)
        old_term = signal.signal(signal.SIGTERM, self._on_sigterm)
        # Closing the terminal/launcher window sends SIGHUP: treat as hard stop so child
        # simulations are terminated instead of being orphaned.
        old_hup = signal.signal(signal.SIGHUP, self._on_sigterm)
        deadline = time.monotonic() + self.budget_s if self.budget_s else None
        last_hb = 0.0
        try:
            recovered = self.q.recover_stale(self.exp)
            if recovered:
                self.log(f"[recover] {recovered} job(s) left RUNNING by a dead runner -> INTERRUPTED")
            while True:
                now = time.monotonic()
                if now - last_hb > 10:
                    self.q.heartbeat(runner_id)
                    last_hb = now
                self._reap()
                if self.hard_stop:
                    self._kill_all("stopped by user")
                    break
                if deadline is not None and now >= deadline:
                    self.draining, self.drain_reason = True, "hard deadline"
                    self._kill_all("hard deadline")
                    break
                while not self.draining and len(self.running) < self.workers:
                    row = self.q.next_runnable(self.exp, exclude=self.running.keys(), only=self.only)
                    if row is None:
                        break
                    if not self._may_start(row, deadline):
                        self.draining, self.drain_reason = True, "budget"
                        self.log(f"[drain] budget: {row['job_id']} (est {fmt_s(self.q.estimate(row))}) "
                                 f"would not finish before the deadline; no new jobs")
                        break
                    if self.q.claim(row["job_key"], runner_id):
                        self._launch(row, runner_id)
                if not self.running and (self.draining or
                                         self.q.next_runnable(self.exp, only=self.only) is None):
                    break
                time.sleep(self.poll_s)
        finally:
            if self.running:
                self._kill_all("runner exiting")
            signal.signal(signal.SIGINT, old_int)
            signal.signal(signal.SIGTERM, old_term)
            signal.signal(signal.SIGHUP, old_hup)
        c = self.q.counts(self.exp)
        c["drain_reason"] = self.drain_reason
        return c


def _signal_group(proc, sig):
    try:
        os.killpg(proc.pid, sig)
    except (ProcessLookupError, PermissionError):
        pass
