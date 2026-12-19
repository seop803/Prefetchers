# PrefetchLab guide

All commands run inside WSL from the repo root (`cd ~/project/ChampSim`), unless marked
**Windows**. Detailed design notes: `research/research_state.md`; weekend caveats:
`research/weekend_runs.md`.

## 1. First-time setup
```bash
cd ~/project/ChampSim
pip install --user -r requirements-lab.txt   # WSL has no internet: install wheels downloaded on Windows
cp lab.local.example.yaml lab.local.yaml     # set trace_root, make_jobs, workers, export_dir
python3 lab.py doctor                         # all [OK]; lists missing traces
python3 -m unittest discover -s tests/prefetchlab -t .
```
ChampSim itself must already build (vcpkg installed, see upstream README).

## 2. Register traces
Traces are never downloaded. Either put them under `trace_root` as
`<workload>.champsimtrace.xz`, or map them in `lab.local.yaml`:
```yaml
trace_root: ~/champsim_traces
traces:
  429.mcf-217B: 429.mcf-217B.champsimtrace.xz      # relative to trace_root, or absolute
```
Check: `python3 lab.py doctor` (one `[OK] trace ...` line per workload).

## 3. Smoke test (4 jobs, ~2 min)
```bash
python3 lab.py plan  --plan experiments/smoke.yaml
python3 lab.py run   --plan experiments/smoke.yaml     # builds, runs, collect -> report -> export
```
Finished jobs are never rerun; rerunning the command only re-collects.

## 4. Weekend run
**Windows**: double-click `run_weekend.bat` (default plan `experiments/EXP-001.yaml`, 36h,
2 workers) or `run_weekend.bat experiments\pilot.yaml 8h 2`. Windows-style plan paths
(`experiments\x.yaml`, `D:\...\x.yaml`, `\\wsl.localhost\...`) are accepted.
GUI: `PrefetchLab.bat` (full/partial run, live progress, stop).
Same pipeline from WSL:
```bash
python3 lab.py weekend --plan experiments/EXP-001.yaml --workers 2 --budget 36h
```
Exit codes: 0 complete, 1 failed jobs, 2 doctor/config, 3 runner active, 4 incomplete,
5 validation/post-processing failed, 6 publish failed or blocked.
Partial: `--prefetchers bop,spp --workloads 429.mcf-217B` (baseline `no` added).
Other lengths: `--warmup 10M --simulation 50M` (separate experiment `<ID>-w10M-s50M`).

## 5. Resume / retry / stop
```bash
python3 lab.py resume --experiment EXP-001     # interrupted + pending jobs (also: rerun the .bat)
python3 lab.py retry  --experiment EXP-001     # also resets FAILED jobs
python3 lab.py stop   --experiment EXP-001 [--now]   # drain (or hard stop) the live runner
python3 lab.py clear  --experiment EXP-001     # reset unfinished jobs (DONE kept)
```
Ctrl+C once = finish running jobs; twice = stop now (no attempt consumed).

## 6. Status
```bash
python3 lab.py status                       # all experiments
python3 lab.py status --experiment EXP-001  # per-job rows, ETA; --json for scripts
```

## 7. Report
```bash
python3 lab.py collect  --experiment EXP-001   # -> research/results/EXP-001/{summary.csv,validation.json,manifest.json}
python3 lab.py validate --experiment EXP-001   # exit 1 on data errors
python3 lab.py report   --experiment EXP-001   # report.md, report.html, figures/ (+ export to D:)
python3 lab.py export   --experiment EXP-001   # copy only
```
run/resume/retry/weekend do collect -> report -> export automatically (`--no-post` to skip).

## 8. Publish dry-run (Git)
```bash
python3 lab.py publish --experiment EXP-001 --dry-run   # lists files/commit; changes nothing
```
Real publishing needs plan `git.auto_commit: true` (and `auto_push: true` plus `git.remote`
in `lab.local.yaml`, never `origin`). Never force-pushes.

## 9. Add a new prefetcher
1. Create `prefetcher/<module>/` (ChampSim module; do not touch other modules).
2. Register the plan name in `PREFETCHER_ALIASES` in `lab/config.py`, e.g. `"mypf": "my_pf"`.
3. Add `"mypf"` (quoted) to a plan's `prefetchers:` list.
4. `python3 lab.py doctor` (checks `prefetcher/<module>` exists), then
   `python3 lab.py build --prefetcher mypf` and a partial run:
   `python3 lab.py run --plan experiments/<plan>.yaml --prefetchers mypf`.
Source edits change the build hash, so affected variants rebuild automatically.

## 10. Add a new workload
1. Copy the trace to `trace_root` as `<workload>.champsimtrace.xz` (or map it under `traces:`).
2. Add the name to `KNOWN_WORKLOADS` in `lab/config.py`.
3. Add it to a plan's `workloads:` list; check with `python3 lab.py doctor` and `plan`.
Existing DONE jobs are kept; only the new workload's jobs run.
