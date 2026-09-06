# Raw results

Full `bin/champsim` stdout for every (workload × prefetcher) run behind
[`../baseline_comparison.md`](../baseline_comparison.md), one file per run,
organized by prefetcher configuration:

- `no_prefetcher/` — `L2C.prefetcher = "no"` (baseline)
- `next_line_basic/` — `L2C.prefetcher = "next_line"`
- `stride_basic/` — `L2C.prefetcher = "stride"`
- `ampm_basic/` — `L2C.prefetcher = "ampm"`
- `spp_basic/` — `L2C.prefetcher = "spp"`
- `bop/` — `L2C.prefetcher = "bop"` (this repository's implementation)

## Traces

These runs use the standard ChampSim-format SPEC CPU2006 traces:
`410.bwaves-945B`, `429.mcf-217B`, `433.milc-127B`, `462.libquantum-1343B`,
`470.lbm-1274B`, `471.omnetpp-188B` (`*.champsimtrace.xz`, ~4 GB total). The
trace files themselves are **not** included in this repository — they are
large, and their redistribution terms are separate from ChampSim's own
Apache-2.0 license. See the
[ChampSim trace directory](https://github.com/ChampSim/ChampSim/blob/master/docs/src/input.rst)
or the [ChampSim traces list](https://github.com/ChampSim/traces) for how to
obtain matching traces, then point `bin/champsim` at them directly to
reproduce these runs.
