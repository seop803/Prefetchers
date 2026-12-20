# PrefetchLab research state

## Current phase
Code review fixes after Phase 6 — COMPLETE (2026-12-19).
Tests: 104 OK (`python3 -m unittest discover -s tests/prefetchlab -t .`).
Usage guide: `research/prefetchlab_guide.md`.

## Modules (lab/)
config (plans, lab.local.yaml) · builder (content-addressed builds) · scheduler (SQLite
queue) · runner (parallel jobs, budget) · parser + validator (ROI counters, metrics, CSV)
· analyzer + plotter + reporter (report.md/html, 8 figures) · exporter (copy to D:) ·
research_docs (experiment index, templates) · git_manager (opt-in publish).
CLI: doctor plan build run resume retry status collect validate report export publish
weekend. Launcher: `run_weekend.bat` (repo root + copy in `D:\runtime aware prefetch research\`).

## Environment
- Repo `/home/ankoon/project/ChampSim` (WSL Ubuntu), traces `~/champsim_traces` (6 present).
- WSL has NO internet (IPv4 timeout, IPv6 unreachable): install Python deps from wheels
  downloaded on Windows (`pip download --platform manylinux2014_x86_64 --python-version 3.10`).
  Installed: PyYAML, matplotlib 3.9.4, numpy 2.2.6 (pip --user). pandas not used.
- export_dir (lab.local.yaml) = `/mnt/d/runtime aware prefetch research/experiments`.

## Key decisions
Build (P1)
- Aliases: stride->ip_stride, ampm->va_ampm_lite, spp->spp_dev; others same. Unquoted
  YAML `no` normalized to "no". Only cores=1.
- Build hash = sha256(builder ver, generated-config hash, source fingerprint, compiler
  version, CXX/CC/*FLAGS env)[:16]; make -j not identity. Source fingerprint = content
  hash of src inc prefetcher replacement branch btb config + config.sh Makefile *.options
  vcpkg.json (uncommitted edits count; research/docs/lab do not).
- Build in temp dir, verify exe, write metadata, atomic rename to `.prefetchlab/builds/<hash>`;
  failed builds leave only `logs/build-*-FAILED.log`. Root `_configuration.mk` moved aside
  and restored. Global build lock; sequential builds.
Run (P2)
- job_key = sha256(experiment, workload, trace_fp, build_hash, warmup, sim, params)[:20];
  identity change -> old jobs inactive; DONE never rerun. trace_fp = size + sha256(head+tail MiB).
- Order workload-major, `no` first. DONE = exit 0 AND "ChampSim completed all CPUs".
- Output `.prefetchlab/raw/<exp>/<job_id>__<key8>/` {stdout.log, stderr.log, stats.json, job.json}.
- Retry: max_attempts = 1 + plan.retry. One live runner per experiment (heartbeat 10 s,
  dead after 300 s or pid gone); dead runner's RUNNING -> INTERRUPTED.
- Ctrl+C once = drain; twice/SIGTERM = hard stop (INTERRUPTED, no attempt consumed).
  Budget: hard deadline kills (SIGTERM, SIGKILL +30 s); soft: skip start if est*1.1 >
  remaining, or remaining < drain margin (min(1h, 10%)) when no estimate.
Metrics (P3)
- No C++ changes. JSON for exact ints; pf_late from plain `[pf_late=N]` (printed
  pf_timely clipped -> unused). ROI only (single ROI header / non-warmup phase).
- Demand miss = LOAD+RFO miss. Instructions = actual ROI retired. Baseline = `no` job with
  same experiment/workload/trace_fp/warmup/sim/params. NA for missing/zero denominators;
  no clipping. included=1 iff job and baseline DONE without errors.
- Validation levels: error / warning (ROI_BOUNDARY = useful > issued, PF_LATE_MISSING,
  BASELINE_*) / info (NEGATIVE_COVERAGE) / incomplete. collect refuses foreign result dirs.
- Matches baseline_comparison.md (429.mcf) within rounding; that table clips L1D coverage at 0%.
Report (P4)
- Geomean on common workload set only; refuses mixed experiments/settings. Thresholds:
  regression <1.0; high acc >=0.70; low speedup <1.02; high L2C cov >=0.30; low timely <0.70.
- Traffic = DRAM RQ+WQ row-buffer hits+misses per instruction (proxy). Template prose, no
  causal wording (tested). Deterministic output (manifest time, fixed SVG salt).
Export (user request)
- `<export_dir>/<exp>/` {report.html, report.md, summary.csv, validation.json, manifest.json,
  figures/, raw/<job_id>/...} + INDEX.md + logs/. Only marker dirs (.prefetchlab-export)
  replaced. `report` auto-exports; run/resume/retry auto collect -> report -> export
  (`--no-post`). User files in D:\...\ never touched.
Launcher + Git (P5)
- `lab.py weekend --plan P --workers 2 --budget 36h`: doctor -> run (auto-resume) ->
  collect/validate -> report -> export -> publish only if plan git.auto_commit -> status.
  Exit: 0 complete, 1 failed jobs, 2 doctor/config, 3 runner active, 4 incomplete,
  5 validation/post-processing failed, 6 publish failed/blocked.
- `run_weekend.bat`: CRLF; edit WSL_DISTRO/REPO/PLAN/BUDGET/WORKERS; args [plan budget
  workers]; uses `wsl.exe --exec bash -lc` (plain `wsl cmd` expands $VARS in an outer
  shell). Log `.prefetchlab/logs/weekend-<ts>.log` (tee) copied to `<export_dir>/logs/`.
  No power-setting changes; sleep caveats in research/weekend_runs.md.
- Idle sleep (2026-12-19): EXP-001 stalled ~14 min in when Windows idle-slept (Modern
  Standby). GUI and BAT now start `tools/keep_awake.pyw` (SetThreadExecutionState), which
  ends with the run. lab.py / lab/ unchanged.
- git_manager: settings from plan `git.auto_commit/auto_push` + lab.local.yaml `git:
  {remote, branch (default prefetchlab-results), max_file_mb 5}`. Push needs explicit
  remote (never default to origin = upstream ChampSim; user fork is remote `fork`).
  Commits in worktree `.prefetchlab/worktrees/<branch>` (new branch from HEAD if absent);
  stages explicit list (results/<exp>/{5 files, figures/*.png|svg} + experiment_index.md);
  checks: forbidden globs, gitignored, >max MB, credential regex (ghp_, github_pat_, AKIA,
  private keys). No force/merge/rebase; push failure keeps local commit; GIT_TERMINAL_PROMPT=0.
GUI + partial runs (post-P5, 2026-12-18)
- `--prefetchers a,b` / `--workloads x,y` on run/resume/retry/weekend: subset of the plan
  (validated against it); `no` baseline auto-added unless `--no-baseline`; only selected
  variants are built; Runner/next_runnable take an `only(row)` predicate; weekend final
  status counts only the selection. Other jobs stay PENDING in the same experiment.
- `plan --json`, `status --json` (counts, live runner pid/start, ETA, per-job rows),
  `stop --experiment X [--now]` (SIGINT drain / SIGTERM hard stop to the live runner).
- Runner treats SIGHUP like SIGTERM (window closed -> children terminated).
  recover_stale kills orphaned simulations of a dead runner (pid checked against the job
  exe via /proc cmdline, process group SIGTERM then SIGKILL) before marking INTERRUPTED.
- `tools/prefetchlab_gui.pyw` (Windows tkinter, stdlib only) + `PrefetchLab.bat`
  (pythonw; copy in D:\runtime aware prefetch research\). Full/partial mode with
  checkboxes, workers/budget, Start = detached `wsl.exe --exec bash -lc "... weekend ...
  > log"` (survives closing the GUI), polls `status --json` every 5 s: progress bar,
  workload x prefetcher colored grid with per-job elapsed/duration, ETA, log tail
  (UNC read), Stop buttons, open report / results folder. Reattaches on reopen.
  Flat card style (clam + custom Label buttons/chips/segmented control), window sized to
  screen; jobs left RUNNING by a dead runner are shown as "stale".
- `--warmup/--simulation` (accept 50M, 1.5B, 500K) on plan/run/weekend. Non-default
  lengths -> separate experiment `<ID>-w<W>-s<S>` (plan_json stores the lengths, so
  resume works; results/exports in their own folder). GUI fields blank = plan default.
- `clear --experiment X|ALL`: refuses if a runner is live; recover_stale (kills
  orphans) then resets non-DONE jobs to PENDING (attempts 0) and deletes raw output dirs
  not owned by DONE jobs. `--all-jobs`: removes the experiment from the queue + raw
  outputs. Never deletes research/results or exports. VACUUMs the DB. GUI: "Clean up
  unfinished" / "Reset experiment".
- research_docs: experiment_index.md auto table between markers (ID, title, date, status,
  source SHA, results link), updated by `collect`; hypotheses.md / decisions.md templates
  created only if missing, no content invented.

Phase 6 (2026-12-18)
- Plan/--local paths are normalized in lab.py main (`config.normalize_path`, WSL only):
  `experiments\x.yaml`, `D:\...` -> /mnt/d/..., `\\wsl.localhost\<distro>\...` -> /...
- `_load_plan_raw` validates via load_plan first: missing plan = config error, exit 2
  (was FileNotFoundError traceback, exit 1). Tests: tests/prefetchlab/test_phase6.py.
- E2E harness (not in repo): fake repo in /tmp/plfake whose fake config.sh/Makefile
  "build" a fake champsim that replays real SMOKE stdout/stats.json; trace content
  selects ok / fail_once / fail_always / sleep. Real smoke verified in isolation with
  `--local` (output_dir /tmp/plreal/out) + `collect --out` (no repo results touched).

Code review fixes (2026-12-19; tests/prefetchlab/test_pipeline_status.py)
- Final state (`lab.py _judge`): DONE alone is never COMPLETE. Needs >=1 target job, all
  selected jobs DONE, a validation.json of this run (`run_id`), 0 errors in the selected
  jobs, report + export OK. Report is still written with validation errors (lists them).
  Auto-publish only if post-processing passed with 0 errors in the whole experiment.
  run/resume/retry: 5 on post-processing failure, judged on the selection; still 0 when
  stopped with jobs left. DONE simulations are kept in every case.
- Lock: `runner.experiment_lock` taken before build/register, held through publish;
  heartbeat thread covers long builds; SIGTERM/SIGHUP outside Runner.run unwind like
  Ctrl+C. Busy -> exit 3, queue untouched. `clear` takes the same lock.
- Plan `validation: {required_metrics, require_baseline}` (EXP-001 only; default lenient
  for historical logs). Required counter missing = error; pf_useful=0 with pf_late present
  = info TIMELINESS_ZERO_USEFUL.
- require_baseline = strict: missing/invalid baseline = error; BASELINE_INCOMPATIBLE if
  common source (`common_source_fingerprint` in build metadata: all but the L2C prefetcher
  module) or architecture (builds/<hash>/config.json minus L2C.prefetcher, executable_name)
  differs or is unknown -> included=0, speedup/coverage NA. Older builds without the
  common fingerprint need an identical full source fingerprint. Build hashes unchanged.
- BAT/GUI show codes 5/6; GUI command keeps the weekend exit code and logs `[exit] code N`.
- Verified: real SMOKE data passes strict rules (read-only); BAT and GUI command return
  0/2/5/6/99 resp. 5 on Windows with a fake lab.py. No real simulation was run.

## Verified in Phase 6 (2026-12-18)
- Fake E2E (3 pf x 3 wl): doctor, plan, config copies differ only in L2C.prefetcher +
  executable_name, original config unchanged; build cache reuse + source-edit rebuild;
  queue, 3 parallel workers; hard Ctrl+C -> INTERRUPTED (no attempt consumed) -> resume;
  fail_once retried; fail_always FAILED -> `retry`; DONE never rerun (invocation count);
  second runner refused; `stop` drain; hard budget deadline (no orphans), weekend exit 4;
  metrics identical to real SMOKE; corrupted stats.json -> PARSE_ERROR, excluded,
  validate exit 1; CSV/report.md/html/8 figures/export; publish --dry-run; weekend
  (publish without git user.email -> reported, local results kept).
- Real smoke (4 jobs, isolated output dir): 4/4 DONE in ~2.5 min incl. builds; summary
  identical to research/results/SMOKE except wall_clock_s (same build hashes).
- Windows: run_weekend.bat with `experiments\nope.yaml` and `D:\...\nope.yaml` -> path
  normalized, exit 2; `wsl.exe ... plan --plan C:\Users\<korean>\...\x.yaml` and UNC OK.
- Not verified on Windows: GUI with a real run, real weekend run via .bat, sleep/hibernate.

## Verified (2026-12-18, Phase 5)
- Real: bop/no builds; SMOKE E2E run 4/4 DONE (1m29s); collect/validate 0 errors; report
  (8 figs); export to D:; `publish --experiment SMOKE --dry-run` (22 files, no changes);
  `publish --experiment EXP-001 --dry-run` -> "manifest not found" (not run yet);
  run_weekend.bat from Windows with a missing plan -> doctor OK, exit 2, log archived.
- Fake/temp only: hard deadline, Ctrl+C, dead runner, real git commit/push/rejection.

## Known issues
- Hard deadline / Ctrl+C / weekend full run exercised only with the fake simulator.
- `run`/`resume` exit 0 when stopped with jobs left (only weekend returns 4);
  `validate` exit 0 when INCOMPLETE (errors only -> 1).
- `resume`/`retry` use the plan stored in the DB. EXP-001 was registered before its
  `validation:` section: start it once via weekend/run (--plan) to apply the strict rules.
- Manual `collect`/`report`/`publish` take no lock and manual publish is not gated.
- run_weekend.bat: a plan path containing `'` breaks the bash quoting.
- Report only seen on SMOKE (no+bop) and synthetic data.
- Stale `build.lock` after a hard kill must be removed manually.
- `collect` rewrites manifest timestamp; rerun `report` afterwards to keep them in sync
  (run/weekend do this automatically).
- Retried jobs restart immediately (no backoff). `doctor` exit 0 even with missing traces.
- Closing the run_weekend.bat window = hard stop (recoverable on next start). Before the
  SIGHUP fix, a closed window left EXP-001 simulations orphaned (2026-12-18 22:40 run);
  the next start terminates them via recover_stale.
- GUI verified for layout/plan/status loading and detached launch with a dummy command;
  not yet with a real run.

## Remaining phases (do not start without request)
- Resource tuning (workers vs. memory) not done.

## Results
- EXP-001 complete (2026-12-20): 36/36 jobs, 0 errors, 0 warnings. Geomean speedup: spp 1.627,
  ampm 1.469, bop 1.294, stride 1.284, next_line 1.126. See `research/results/EXP-001/report.md`.
- WSL cannot reach GitHub: commit in WSL, push with Windows git over the UNC path.

## Next task
Review the EXP-001 report and choose the next experiment.
