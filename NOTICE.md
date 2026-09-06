# NOTICE

This repository is a derivative work of [ChampSim](https://github.com/ChampSim/ChampSim),
licensed under the Apache License, Version 2.0 (see `LICENSE`). It is
maintained independently by seop803 as part of a runtime-aware / ML-assisted
hardware prefetching research project; it is not affiliated with or endorsed
by the ChampSim project or its contributors.

Per Apache-2.0 §4(b), the files listed below have been modified from the
upstream ChampSim source with source-code change notices; the JSON configuration change is recorded here.
All original copyright and license headers have been retained.

## Modified files

| File | Change |
|---|---|
| `README.md` | Replaced upstream introduction with project scope, build instructions and attribution. |
| `src/json_printer.cc` | Export the late-prefetch counter in JSON. |
| `champsim_config.json` | Set `L2C.prefetcher` to `"bop"` to enable the custom Best-Offset Prefetcher for experiments. |
| `inc/cache_stats.h` | Added a `pf_late` counter to `cache_stats` (prefetches that were still in-flight in the MSHR when the demand access arrived). |
| `src/cache_stats.cc` | Propagated `pf_late` through the stats-difference operator. |
| `src/cache.cc` | Increment `pf_late` in `handle_miss()` when a demand access hits an in-flight prefetch MSHR entry. |
| `src/main.cc` | Added a `--baseline-demand-miss CACHE:COUNT` CLI option and an end-of-run "Prefetcher Evaluation Metrics" summary (per-cache accuracy and, when a baseline is supplied, coverage). |
| `src/plain_printer.cc` | Added per-cache `PREFETCH ACCURACY`, `PREFETCH TIMELINESS`, and `DEMAND MISS (LOAD+RFO)` lines to the plain-text stats report. |

## New files (not derived from ChampSim)

- `prefetcher/bop/bop.cc`, `prefetcher/bop/bop.h` — an original implementation
  of the Best-Offset Prefetcher (Michaud, HPCA 2016), written for this
  project and plugged into ChampSim's `champsim::modules::prefetcher`
  interface. Design parameters are documented in
  `research/bop_design_spec.txt`.
- `research/` — paper reviews, workload-selection rationale, and experiment
  results produced for this project (see `research/README.md`).

## Why these changes were made

The instrumentation changes (accuracy / coverage / timeliness reporting) exist
to evaluate the custom BOP prefetcher against ChampSim's built-in prefetchers
(`no`, `next_line`, `stride`, `ampm`, `spp`) on a fixed set of SPEC CPU2006
workloads — see `research/results/baseline_comparison.md` for the resulting
data and `research/workload_selection.md` for why those workloads were chosen.

Review updates (2026-09-06): validate baseline CLI inputs before simulation,
export JSON lateness, guard BOP geometry, remove debug output, and generate
historical comparisons from archived counters. See research/implementation_audit.md.
