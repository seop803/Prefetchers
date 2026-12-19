# Weekend runs with PrefetchLab

## GUI (recommended)

Double-click `PrefetchLab.bat` (repository root or `D:\runtime aware prefetch research\`).
Choose a plan, **Full run** or **Partial run** (tick prefetchers/workloads; the `no`
baseline is always included), workers and budget, then Start. The run is a detached WSL
process: closing the GUI does not stop it, and reopening the GUI reattaches to the
monitor (progress, ETA, colored workload x prefetcher grid, log). "Stop after running
jobs" = drain (like one Ctrl+C); "Stop now" = hard stop (like two Ctrl+C).
Partial runs share the experiment database: a later full run only executes the jobs
that are not DONE yet.

Warmup / Simulation fields: blank = plan default. Values like `10M`, `1.5B`, `500K` are
accepted. A non-default length runs as its own experiment (`EXP-001-w10M-s50M`), so
its results never mix with default-length results; pick it in "Monitoring" to view it.

Cleanup (only while nothing is running):
- **Clean up unfinished**: interrupted/failed jobs back to pending, their partial outputs
  deleted, leftover simulator processes stopped. Finished jobs are kept.
- **Reset experiment**: the experiment is removed from the queue together with all raw
  simulator outputs; the next run starts from zero. Collected results, reports and the
  copies in `D:\runtime aware prefetch research\experiments` are kept.
CLI: `python3 lab.py clear --experiment EXP-001 [--all-jobs]`.

## Start (headless)

Double-click `run_weekend.bat` (in the repository root, or the copy in
`D:\runtime aware prefetch research\`). Optional arguments:

```
run_weekend.bat [plan] [budget] [workers]
run_weekend.bat experiments/pilot.yaml 8h 2
```

Defaults: `experiments/EXP-001.yaml`, `36h`, `2` workers. Edit `WSL_DISTRO` and `REPO`
at the top of the file if the distribution or repository path changes.

Pipeline (`python3 lab.py weekend`): doctor -> run (resumes automatically if the
experiment exists; DONE jobs are never rerun) -> collect + validate -> report -> export
to `export_dir` -> publish only if the plan enables `git.auto_commit` -> final status.

## Exit codes / final status

| Code | Meaning |
|---|---|
| 0 | COMPLETE: all selected jobs DONE, validated without errors, report/export written |
| 1 | Finished, some jobs FAILED (`lab.py retry --experiment ID`) |
| 2 | Aborted by doctor or configuration error |
| 3 | Another runner is active for this experiment |
| 4 | INCOMPLETE: budget or Ctrl+C stop (run the launcher again to resume), or no target jobs |
| 5 | Simulations DONE, but validation/collect/report/export failed; results kept, see log |
| 6 | Validated, but publish failed or was blocked |
| 10/11 | WSL missing / repository path not found |

Logs: `.prefetchlab/logs/weekend-<timestamp>.log` in WSL, copied to
`<export_dir>/logs/` after the run. Per-job stdout/stderr stay in `.prefetchlab/raw/`.

## Stopping

- Ctrl+C once: no new jobs; running simulations finish and are recorded.
- Ctrl+C twice: running simulations are terminated and marked INTERRUPTED; they restart
  from the beginning on the next start (no simulator checkpointing).
- Closing the window kills the session like a hard stop; on the next start, jobs left
  RUNNING by the dead runner are recovered as INTERRUPTED.

## Sleep, hibernate and restarts (read before a long run)

The GUI and `run_weekend.bat` block **idle sleep** while a run is active
(`tools/keep_awake.pyw`); the request ends with the run. Locking (Win+L) and display-off are
fine. Windows power settings are **not** changed. Check these manually:

- Sleep/hibernate suspends the WSL VM and every simulation. Nothing is lost, but no
  progress is made, and the time budget may expire right after wake-up (the deadline
  is measured inside WSL and wall time spent asleep can count toward it).
- Keep the PC plugged in (on battery, Modern Standby may ignore the request) and the lid
  open. Manual sleep/hibernate is not blocked. If a launcher prints a WARNING that idle
  sleep is not blocked, set "Sleep: Never" (when plugged in) yourself for the run.
- Windows Update may restart the PC. After a restart, double-click the launcher again;
  completed jobs are kept and interrupted ones rerun.
- `wsl --shutdown` or closing the WSL distribution stops all jobs (recoverable as above).

## Git publication (opt-in)

Disabled by default (`git.auto_commit: false`, `git.auto_push: false` in each plan).
When enabled, results are committed in a separate worktree
(`.prefetchlab/worktrees/<branch>`) on a results branch (default
`prefetchlab-results`); the working tree and current branch are not touched. Pushing
also requires `git.remote` in `lab.local.yaml`. Check with:

```
python3 lab.py publish --experiment EXP-001 --dry-run
```
