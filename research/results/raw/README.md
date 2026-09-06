# Raw results

Historical simulation-ROI output for the 36 runs behind
[`../baseline_comparison.md`](../baseline_comparison.md). Original logs are
preserved unchanged. Directory names (`no_prefetcher`, `next_line_basic`,
`stride_basic`, `ampm_basic`, `spp_basic`, `bop`) are historical labels;
the exact configurations and build revisions were not archived. They
cannot establish a mapping to the current checkout's modules. Non-BOP
logs do not include timeliness counters.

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
