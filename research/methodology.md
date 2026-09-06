# Methodology

## Simulator

[ChampSim](https://github.com/ChampSim/ChampSim) (this repository is a fork —
see `NOTICE.md` for exactly what was changed and why).

## Build & run

```sh
./config.sh champsim_config.json
make -j
bin/champsim --warmup-instructions 50000000 --simulation-instructions 200000000 <trace>
```

The L2 prefetcher under test is selected via `champsim_config.json`'s
`L2C.prefetcher` field (`no`, `next_line`, `ip_stride`, `va_ampm_lite`, `spp_dev`, `bop`).
Each (workload × prefetcher) combination is run independently; ChampSim is
rebuilt (`./config.sh` + `make`) between prefetcher changes since the
prefetcher module is selected at configuration/build time, not at runtime.

## Metrics

Added on top of ChampSim's stock stats output (see `NOTICE.md` for the exact
diff):

- **Accuracy** = `pf_useful / pf_issued` (per cache level).
- **Timeliness** = `pf_timely / pf_useful`, where `pf_timely = pf_useful −
  pf_late` and `pf_late` counts a useful prefetch that was *still in-flight*
  in the MSHR when the demand access arrived (as opposed to already sitting
  in the cache).
- **Coverage** = `(baseline_demand_miss − current_demand_miss) /
  baseline_demand_miss`, where `baseline_demand_miss` is the LOAD+RFO demand
  miss count from a `no`-prefetcher run of the same trace. Passed in via
  `bin/champsim --baseline-demand-miss cpu0_L2C:<count> ...`, or read directly off
  the `no`-prefetcher run's own `DEMAND MISS (LOAD+RFO)` line when computing
  it by hand.

These three metrics are exactly the axes the paper review
([`paper_reviews.md`](paper_reviews.md)) identified as being in tension with
each other (Sandbox's accuracy↔coverage↔timeliness trade-off, BOP's
timeliness-driven offset scoring) — they're tracked here so later
runtime-control work has a concrete, per-run signal to arbitrate on instead
of only the final IPC number.

## Workload set

Six SPEC CPU2006 traces, chosen for behavioral diversity rather than
convenience. Full rationale in
[`workload_selection.md`](workload_selection.md); traces are the standard
ChampSim-format `*.champsimtrace.xz` files and are **not** committed to this
repository (see `research/results/raw/README.md` for why and how to obtain
them).

## Reproducibility

The checked-in logs are historical ROI excerpts. They do not establish
which exact source revision, configuration or warmup count was used.
The commands above describe how to run the current checkout, not proof
of the historical setup. Current module names are `no`, `next_line`,
`ip_stride`, `va_ampm_lite`, `spp_dev`, and `bop`; historical labels such
as `stride_basic` do not prove identity with those current modules.

Regenerate or verify the comparison without simulator dependencies:

```sh
python3 research/scripts/summarize_results.py
python3 research/scripts/summarize_results.py --check
```

Archive the exact source revision, configuration JSON, trace SHA-256,
command, warmup count and full stdout for each future run. For definition
and implementation caveats, read [the audit](implementation_audit.md).
Coverage remains signed; negative values represent more demand misses.
Demand MPKI uses LOAD+RFO misses and actual ROI retired instructions.
