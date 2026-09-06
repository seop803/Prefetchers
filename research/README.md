# Research Notes

This directory holds the research materials behind the code in this
repository — why these workloads, why these prefetchers, what was measured,
and what the literature review says about where each design breaks. It is
kept separate from ChampSim's own `docs/` (Sphinx build docs for the
simulator itself).

- [`overview.md`](overview.md) — project goal and current stage.
- [`methodology.md`](methodology.md) — how experiments are run and measured.
- [`workload_selection.md`](workload_selection.md) — why these six SPEC
  CPU2006 traces, with per-workload behavioral predictions.
- [`paper_reviews.md`](paper_reviews.md) — literature review (reading list +
  full reviews of BOP and Sandbox prefetching).
- [`bop_design_spec.txt`](bop_design_spec.txt) — the design brief/parameters
  used to implement `prefetcher/bop/`.
- [`bop_behavioral_contract.md`](bop_behavioral_contract.md) — paper vs.
  brief vs. implementation, item by item, for BOP's learning/state-machine
  behavior; what the OFF-state-learning bug is and how it was reproduced;
  why `prefetcher/bop_recovery/` exists as a separate module rather than a
  silent change to `bop`.
- [`implementation_audit.md`](implementation_audit.md) — an earlier,
  independent audit of the historical results/instrumentation (not authored
  in this session; read and cross-checked against current source before
  being relied on here).
- [`results/baseline_comparison.md`](results/baseline_comparison.md) —
  no-prefetch / next-line / stride / AMPM / SPP / BOP compared across all six
  workloads, with [raw ChampSim output](results/raw/) for every run.
  **Historical** — see the reproducibility automation below to regenerate
  from current source.
- [`scripts/`](scripts/) — reproducible build/run/parse automation for the
  baseline matrix (config generation, an isolated per-prefetcher build, a
  resumable experiment runner, and a log parser). Walkthrough:
  [`methodology.md#automation`](methodology.md#automation).
