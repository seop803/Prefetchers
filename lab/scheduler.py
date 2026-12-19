"""SQLite-backed persistent job queue for PrefetchLab.

Status lifecycle:
  PENDING -> RUNNING -> DONE
                     -> FAILED       (attempts exhausted; `retry` resets to PENDING)
                     -> PENDING      (failed but retries left)
                     -> INTERRUPTED  (Ctrl+C / deadline / dead runner; rerun on resume,
                                      does not consume an attempt)
"""

from __future__ import annotations

import hashlib
import json
import os
import socket
import sqlite3
import statistics
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path

PENDING, RUNNING, DONE, FAILED, INTERRUPTED = "PENDING", "RUNNING", "DONE", "FAILED", "INTERRUPTED"
STATUSES = (PENDING, RUNNING, DONE, FAILED, INTERRUPTED)
RUNNABLE = (PENDING, INTERRUPTED)
HEARTBEAT_STALE_S = 300

SCHEMA = """
CREATE TABLE IF NOT EXISTS experiments (
    id TEXT PRIMARY KEY, plan_path TEXT, plan_json TEXT, created REAL, updated REAL);
CREATE TABLE IF NOT EXISTS jobs (
    job_key TEXT PRIMARY KEY, experiment TEXT NOT NULL, job_id TEXT NOT NULL,
    prefetcher TEXT, module TEXT, workload TEXT, trace_path TEXT, trace_fp TEXT,
    build_hash TEXT, exe TEXT, warmup INTEGER, simulation INTEGER, params TEXT,
    priority INTEGER, active INTEGER DEFAULT 1,
    status TEXT NOT NULL, attempts INTEGER DEFAULT 0, max_attempts INTEGER DEFAULT 1,
    runner_id TEXT, pid INTEGER, started_at REAL, finished_at REAL, duration REAL,
    returncode INTEGER, out_dir TEXT, error TEXT);
CREATE INDEX IF NOT EXISTS jobs_exp ON jobs(experiment, active, status, priority);
CREATE TABLE IF NOT EXISTS runners (
    runner_id TEXT PRIMARY KEY, experiment TEXT, host TEXT, pid INTEGER,
    started REAL, heartbeat REAL);
"""


@dataclass
class JobSpec:
    experiment: str
    job_id: str
    prefetcher: str
    module: str
    workload: str
    trace_path: str
    trace_fp: str
    build_hash: str
    exe: str
    warmup: int
    simulation: int
    priority: int
    params: dict = field(default_factory=dict)

    @property
    def job_key(self) -> str:
        ident = json.dumps({
            "experiment": self.experiment, "workload": self.workload, "trace_fp": self.trace_fp,
            "build_hash": self.build_hash, "warmup": self.warmup, "simulation": self.simulation,
            "params": self.params,
        }, sort_keys=True)
        return hashlib.sha256(ident.encode()).hexdigest()[:20]


def trace_fingerprint(path: Path, chunk: int = 1 << 20) -> str:
    """size + sha256(first MiB + last MiB). Cheap for multi-GB traces; mtime ignored
    so copying a trace does not invalidate results."""
    size = path.stat().st_size
    h = hashlib.sha256()
    with open(path, "rb") as f:
        h.update(f.read(chunk))
        if size > chunk:
            f.seek(max(chunk, size - chunk))
            h.update(f.read(chunk))
    return f"{size}:{h.hexdigest()[:24]}"


def pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def kill_orphan(pid: int, exe: str, grace_s: float = 5.0) -> bool:
    """Terminate an orphaned simulation if pid still runs `exe` (guards against pid reuse)."""
    import signal
    try:
        argv = [a.decode(errors="replace") for a in Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\0")]
    except OSError:
        return False
    if exe not in argv[:2]:  # argv[0] for binaries, argv[1] for interpreted scripts
        return False
    def running(p):  # zombies (exited, not yet reaped) count as stopped
        try:
            return Path(f"/proc/{p}/stat").read_text().rsplit(")", 1)[1].split()[0] != "Z"
        except (OSError, IndexError):
            return False

    for sig in (signal.SIGTERM, signal.SIGKILL):
        try:
            os.killpg(pid, sig)  # simulations are session leaders (start_new_session)
        except (ProcessLookupError, PermissionError):
            try:
                os.kill(pid, sig)
            except (ProcessLookupError, PermissionError):
                return True
        end = time.time() + grace_s
        while time.time() < end and running(pid):
            time.sleep(0.1)
        if not running(pid):
            return True
    return not running(pid)


class Queue:
    def __init__(self, db_path: Path):
        self.path = db_path
        db_path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(db_path), timeout=30, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript(SCHEMA)

    def close(self):
        self.db.close()

    def _tx(self):
        return _Tx(self.db)

    # ---- experiments / jobs -------------------------------------------------
    def register(self, experiment: str, plan_path: str, plan_json: dict, specs: list[JobSpec],
                 max_attempts: int) -> dict:
        """Upsert jobs for an experiment. Jobs whose identity changed (new build, new
        trace, new params) become inactive; DONE jobs with unchanged identity are kept."""
        now = time.time()
        added = 0
        with self._tx():
            self.db.execute(
                "INSERT INTO experiments(id, plan_path, plan_json, created, updated) VALUES(?,?,?,?,?) "
                "ON CONFLICT(id) DO UPDATE SET plan_path=excluded.plan_path, "
                "plan_json=excluded.plan_json, updated=excluded.updated",
                (experiment, plan_path, json.dumps(plan_json), now, now))
            keys = [s.job_key for s in specs]
            self.db.execute("UPDATE jobs SET active=0 WHERE experiment=?", (experiment,))
            for s in specs:
                cur = self.db.execute(
                    "UPDATE jobs SET active=1, priority=?, max_attempts=?, exe=?, trace_path=? "
                    "WHERE job_key=?", (s.priority, max_attempts, s.exe, s.trace_path, s.job_key))
                if cur.rowcount == 0:
                    self.db.execute(
                        "INSERT INTO jobs(job_key, experiment, job_id, prefetcher, module, workload, "
                        "trace_path, trace_fp, build_hash, exe, warmup, simulation, params, priority, "
                        "status, max_attempts) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (s.job_key, experiment, s.job_id, s.prefetcher, s.module, s.workload,
                         s.trace_path, s.trace_fp, s.build_hash, s.exe, s.warmup, s.simulation,
                         json.dumps(s.params, sort_keys=True), s.priority, PENDING, max_attempts))
                    added += 1
        return {"total": len(keys), "new": added}

    def experiment(self, experiment: str):
        return self.db.execute("SELECT * FROM experiments WHERE id=?", (experiment,)).fetchone()

    def experiments(self) -> list[str]:
        return [r[0] for r in self.db.execute("SELECT id FROM experiments ORDER BY updated DESC")]

    def jobs(self, experiment: str, active_only: bool = True) -> list[sqlite3.Row]:
        q = "SELECT * FROM jobs WHERE experiment=?" + (" AND active=1" if active_only else "")
        return self.db.execute(q + " ORDER BY priority", (experiment,)).fetchall()

    def counts(self, experiment: str) -> dict:
        c = {s: 0 for s in STATUSES}
        for r in self.db.execute("SELECT status, COUNT(*) FROM jobs WHERE experiment=? AND active=1 "
                                 "GROUP BY status", (experiment,)):
            c[r[0]] = r[1]
        return c

    # ---- runners ------------------------------------------------------------
    def runner_alive(self, row) -> bool:
        if row["host"] != socket.gethostname():
            return time.time() - row["heartbeat"] < HEARTBEAT_STALE_S
        return pid_alive(row["pid"]) and time.time() - row["heartbeat"] < HEARTBEAT_STALE_S

    def acquire_runner(self, experiment: str) -> str | None:
        """Register a runner; None if another live runner owns the experiment."""
        rid = f"{socket.gethostname()}:{os.getpid()}:{int(time.time() * 1000)}:{uuid.uuid4().hex[:8]}"
        with self._tx():
            for row in self.db.execute("SELECT * FROM runners WHERE experiment=?", (experiment,)).fetchall():
                if self.runner_alive(row):
                    return None
                self.db.execute("DELETE FROM runners WHERE runner_id=?", (row["runner_id"],))
            now = time.time()
            self.db.execute("INSERT INTO runners VALUES(?,?,?,?,?,?)",
                            (rid, experiment, socket.gethostname(), os.getpid(), now, now))
        return rid

    def heartbeat(self, runner_id: str):
        self.db.execute("UPDATE runners SET heartbeat=? WHERE runner_id=?", (time.time(), runner_id))

    def release_runner(self, runner_id: str):
        self.db.execute("DELETE FROM runners WHERE runner_id=?", (runner_id,))

    def recover_stale(self, experiment: str) -> int:
        """RUNNING jobs whose runner is gone -> INTERRUPTED. Simulations they left behind
        (orphaned when the runner was killed) are terminated first, so a rerun never
        overlaps an old process writing to the same output directory."""
        live = {r["runner_id"] for r in self.db.execute("SELECT * FROM runners").fetchall()
                if self.runner_alive(r)}
        n = 0
        with self._tx():
            for r in self.db.execute("SELECT job_key, runner_id, pid, exe FROM jobs WHERE experiment=? AND status=?",
                                     (experiment, RUNNING)).fetchall():
                if r["runner_id"] not in live:
                    if r["pid"] and r["exe"]:
                        kill_orphan(r["pid"], r["exe"])
                    self.db.execute("UPDATE jobs SET status=?, error=?, pid=NULL WHERE job_key=?",
                                    (INTERRUPTED, "runner died", r["job_key"]))
                    n += 1
        return n

    # ---- job transitions ----------------------------------------------------
    def next_runnable(self, experiment: str, exclude=(), only=None) -> sqlite3.Row | None:
        """Highest-priority runnable job; `only(row) -> bool` restricts to a subset."""
        rows = self.db.execute(
            f"SELECT * FROM jobs WHERE experiment=? AND active=1 AND status IN "
            f"({','.join('?' * len(RUNNABLE))}) ORDER BY priority", (experiment, *RUNNABLE)).fetchall()
        for r in rows:
            if r["job_key"] not in exclude and (only is None or only(r)):
                return r
        return None

    def claim(self, job_key: str, runner_id: str) -> bool:
        """Atomic RUNNABLE -> RUNNING; False if someone else got it."""
        cur = self.db.execute(
            f"UPDATE jobs SET status=?, runner_id=?, started_at=?, finished_at=NULL, duration=NULL, "
            f"returncode=NULL, error=NULL WHERE job_key=? AND status IN ({','.join('?' * len(RUNNABLE))})",
            (RUNNING, runner_id, time.time(), job_key, *RUNNABLE))
        return cur.rowcount == 1

    def set_running_info(self, job_key: str, pid: int, out_dir: str):
        self.db.execute("UPDATE jobs SET pid=?, out_dir=? WHERE job_key=?", (pid, out_dir, job_key))

    def finish(self, job_key: str, status: str, returncode, error: str | None = None):
        """Record the outcome. FAILED with attempts left goes back to PENDING."""
        now = time.time()
        with self._tx():
            row = self.db.execute("SELECT started_at, attempts, max_attempts FROM jobs WHERE job_key=?",
                                  (job_key,)).fetchone()
            duration = now - row["started_at"] if row["started_at"] else None
            attempts = row["attempts"]
            if status == FAILED:
                attempts += 1
                if attempts < row["max_attempts"]:
                    status = PENDING
            self.db.execute(
                "UPDATE jobs SET status=?, attempts=?, finished_at=?, duration=?, returncode=?, error=?, "
                "pid=NULL WHERE job_key=?", (status, attempts, now, duration, returncode, error, job_key))
        return status

    def reset_failed(self, experiment: str) -> int:
        return self.db.execute(
            "UPDATE jobs SET status=?, attempts=0, error=NULL WHERE experiment=? AND active=1 AND status=?",
            (PENDING, experiment, FAILED)).rowcount

    # ---- cleanup ------------------------------------------------------------
    def live_runner(self, experiment: str):
        for r in self.db.execute("SELECT * FROM runners WHERE experiment=?", (experiment,)).fetchall():
            if self.runner_alive(r):
                return r
        return None

    def reset_unfinished(self, experiment: str) -> list[str]:
        """All non-DONE jobs (incl. inactive leftovers) -> PENDING with fresh attempts.
        Returns their out_dir values so the caller can delete partial outputs.
        Caller must ensure no live runner (recover_stale first)."""
        rows = self.db.execute("SELECT job_key, out_dir FROM jobs WHERE experiment=? AND status!=?",
                               (experiment, DONE)).fetchall()
        with self._tx():
            self.db.execute("DELETE FROM jobs WHERE experiment=? AND active=0 AND status!=?", (experiment, DONE))
            self.db.execute("UPDATE jobs SET status=?, attempts=0, error=NULL, pid=NULL, runner_id=NULL, "
                            "started_at=NULL, finished_at=NULL, duration=NULL, returncode=NULL, out_dir=NULL "
                            "WHERE experiment=? AND status!=?", (PENDING, experiment, DONE))
        return [r["out_dir"] for r in rows if r["out_dir"]]

    def delete_experiment(self, experiment: str) -> int:
        """Caller must hold the runner lock; the lock row itself is released by its owner."""
        with self._tx():
            n = self.db.execute("DELETE FROM jobs WHERE experiment=?", (experiment,)).rowcount
            self.db.execute("DELETE FROM experiments WHERE id=?", (experiment,))
        return n

    def vacuum(self):
        self.db.execute("VACUUM")

    # ---- estimates ----------------------------------------------------------
    def estimate(self, job) -> float | None:
        """Median duration of past DONE runs: same module+workload+instr counts, else
        same workload scaled by instruction count, else any job scaled by instructions."""
        instr = job["warmup"] + job["simulation"]
        rows = self.db.execute(
            "SELECT duration FROM jobs WHERE status=? AND duration IS NOT NULL AND module=? "
            "AND workload=? AND warmup=? AND simulation=?",
            (DONE, job["module"], job["workload"], job["warmup"], job["simulation"])).fetchall()
        if rows:
            return statistics.median(r[0] for r in rows)
        for where, args in (("workload=?", (job["workload"],)), ("1=1", ())):
            rows = self.db.execute(
                f"SELECT duration, warmup+simulation FROM jobs WHERE status=? AND duration IS NOT NULL "
                f"AND warmup+simulation>0 AND {where}", (DONE, *args)).fetchall()
            if rows:
                return statistics.median(d / n for d, n in rows) * instr
        return None


class _Tx:
    def __init__(self, db):
        self.db = db

    def __enter__(self):
        self.db.execute("BEGIN IMMEDIATE")

    def __exit__(self, exc_type, *_):
        self.db.execute("ROLLBACK" if exc_type else "COMMIT")
