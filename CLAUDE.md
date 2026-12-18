# CLAUDE.md — Prefetchers (ChampSim fork)

## Start of every session
Read `research/research_state.md` first. It holds the current phase, decisions,
verified commands and the next task. Update it before ending a session.

## Purpose
Hardware prefetcher research on single-core ChampSim (target: L2C). Long-term
goal: a runtime-aware, ML-assisted prefetch controller. PrefetchLab (`lab.py`,
`lab/`) automates build -> run -> parse -> analyze -> report without any AI/API.

## Communication
Korean with the user; English for code, comments and repository documents.
Final responses under 400 words unless a critical issue needs more.

## Token conservation
- Do not scan the whole repo; read only files relevant to the current task, in small sections.
- Never read traces, raw simulation logs, build outputs, `vcpkg*/`, `.prefetchlab/`.
- Inspect logs with grep/head/tail or a small Python extractor.
- Redirect verbose build/test output to files; inspect only errors/summaries.
- No subagents, no external research unless asked, no full simulations unless asked.
- Do not print whole files after editing; do not restate requirements.
- Make minor decisions yourself and record them in `research/research_state.md`.

## Preservation rules
- Do not modify prefetcher algorithms or simulator behavior unless explicitly asked.
- Never permanently edit `champsim_config.json`; PrefetchLab generates copies that
  change only `L2C.prefetcher` and `executable_name`.
- Never overwrite existing results in `research/results/`.
- Preserve uncommitted user changes. Do not commit/push unless asked.
- Never store credentials (tokens etc.) in files or memory.

## Key paths
- `champsim_config.json`, `config.sh`, `Makefile` — upstream ChampSim build
- `prefetcher/<module>/` — modules; aliases in `lab/config.py` (`stride`->`ip_stride`,
  `ampm`->`va_ampm_lite`, `spp`->`spp_dev`)
- `lab.py`, `lab/` — PrefetchLab; `experiments/*.yaml` — plans
- `lab.local.yaml` (untracked; copy of `lab.local.example.yaml`) — trace paths, make -j
- Traces: `~/champsim_traces/<workload>.champsimtrace.xz` (outside the repo; never read them)
- `.prefetchlab/` (ignored) — builds/, logs/, raw/, state/, temporary/
- `research/scripts/` — older baseline automation (kept; not used by PrefetchLab)
- `tests/prefetchlab/` — PrefetchLab tests

## Commands
```
python3 lab.py doctor
python3 lab.py plan  --plan experiments/EXP-001.yaml
python3 lab.py build --plan experiments/smoke.yaml [--dry-run] [--force] [-j N]
python3 lab.py build --prefetcher bop
python3 lab.py run --plan experiments/smoke.yaml [--workers N] [--budget 36h]
python3 lab.py resume --experiment EXP-001      # also: retry, status [--experiment ID]
python3 lab.py collect --experiment EXP-001     # -> research/results/EXP-001/
python3 lab.py validate --experiment EXP-001
python3 lab.py report --experiment EXP-001      # -> report.md, report.html, figures/ (+ export)
python3 lab.py export --experiment EXP-001      # copy to export_dir (D:\runtime aware prefetch research\experiments)
python3 lab.py publish --experiment EXP-001 --dry-run   # opt-in git publish (plan git.auto_commit)
python3 lab.py weekend --plan experiments/EXP-001.yaml  # what run_weekend.bat runs
```
Partial runs: add `--prefetchers bop,spp --workloads 429.mcf-217B` (baseline `no` auto-added).
Custom length: `--warmup 10M --simulation 50M` (separate experiment `<ID>-w10M-s50M`).
Cleanup: `lab.py clear --experiment X` (unfinished only) / `--all-jobs` (forget experiment).
Windows: `PrefetchLab.bat` = GUI (full/partial run + live monitor); `run_weekend.bat` =
headless (see research/weekend_runs.md). Never commit or
push unless the user enabled it; never `git add .`; never force-push.
```
python3 -m unittest discover -s tests/prefetchlab -t .
```
Normal simulator flow: `bin/champsim --warmup-instructions W --simulation-instructions S <trace>`.
