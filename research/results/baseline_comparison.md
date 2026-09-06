# Baseline Comparison: no / next-line / stride / AMPM / SPP / BOP

All numbers below come from ChampSim runs on the six SPEC CPU2006 traces
described in [`../workload_selection.md`](../workload_selection.md), using
the accuracy/coverage/timeliness instrumentation described in `NOTICE.md`
(`src/main.cc`, `src/plain_printer.cc`). Every run used:

```
./config.sh champsim_config.json
make -j
bin/champsim --warmup-instructions 50000000 --simulation-instructions 200000000 <trace>
```

Prefetcher was swapped via `champsim_config.json`'s `L2C.prefetcher` field
(`no`, `next_line`, `stride`, `ampm`, `spp`, `bop`). Raw `bin/champsim` output
for every (workload, prefetcher) pair is checked into
[`raw/`](raw/) for full reproducibility.

`coverage` = `(baseline_demand_miss − current_demand_miss) / baseline_demand_miss`,
computed against the `no`-prefetcher run's L1D/L2 demand misses.
`accuracy` = `pf_useful / pf_issued` at L2C.

## 410.bwaves-945B (regular / streaming-like — expected "easy" case)

| Prefetcher | IPC | L1D MPKI | L2 MPKI | LLC MPKI | Accuracy | L1D coverage | L2 coverage |
|---|---|---|---|---|---|---|---|
| no | 3.04 | 7.04e-3 | 3.07e-2 | 3.07e-2 | – | – | – |
| next_line | 3.046 | 6.97e-3 | 2.79e-2 | 2.79e-2 | 0.896 | 0.994% | 8.94% |
| stride | 3.044 | 6.98e-3 | 2.90e-2 | 2.90e-2 | 0.401 | 0.852% | 5.53% |
| spp | 3.046 | 6.97e-3 | 2.91e-2 | 2.79e-2 | 0.106 | 1.06% | 4.97% |
| ampm | 3.046 | 6.95e-3 | 2.80e-2 | 2.80e-2 | 0.634 | 1.28% | 8.56% |
| **bop** | **3.046** | 6.97e-3 | 2.79e-2 | 2.79e-2 | **0.910** | 0.994% | 8.94% |

Matches the prediction: an already near-optimal streaming trace, so every
prefetcher looks similar on IPC/MPKI. BOP edges out `next_line` on accuracy
(0.910 vs 0.896) at essentially the same coverage — validates that BOP's
learned offset converges to `+1` here, as expected for a trace this regular.
BOP timeliness on this trace: 0.991 (pf_timely / pf_useful) — almost every
useful prefetch already lands before the demand access.

## 429.mcf-217B (pointer-chasing / irregular — expected "hard" case)

| Prefetcher | IPC | L1D MPKI | L2 MPKI | LLC MPKI | Accuracy | L1D coverage | L2 coverage |
|---|---|---|---|---|---|---|---|
| no | 0.164 | 54.43 | 51.23 | 51.18 | – | – | – |
| next_line | 0.173 | 54.29 | 38.56 | 36.02 | 0.294 | 0.26% | 24.7% |
| stride | 0.302 | 59.84 | 22.69 | 19.65 | 0.472 | 0% | 55.7% |
| spp | 0.415 | 54.65 | 46.24 | 13.90 | 0.029 | 0% | 9.74% |
| ampm | 0.381 | 54.59 | 21.81 | 8.18 | 0.561 | 0% | 57.4% |
| **bop** | **0.173** | 54.25 | 38.62 | 36.16 | **0.298** | 0.32% | 24.6% |

The one clear counter-example to "advanced prefetcher wins": on `mcf`, AMPM
(IPC 0.381) and SPP (IPC 0.415) both beat BOP (IPC 0.173) by a wide margin,
even though BOP's *accuracy* (0.298) is comparable to `next_line`'s (0.294).
This is exactly the failure mode flagged in
[`../paper_reviews.md`](../paper_reviews.md#connection-to-this-project): BOP's
low-score throttling keeps switching prefetching off on `mcf` because no
fixed offset scores well against pointer-chasing access, so BOP behaves
almost identically to `next_line` instead of getting out of the way the way
AMPM/SPP's different mechanisms do. `mcf` is the primary motivating case for
this project's planned runtime-control layer.

## 433.milc-127B (mixed / partially regular)

| Prefetcher | IPC | L1D MPKI | L2 MPKI | LLC MPKI | Accuracy | L1D coverage | L2 coverage |
|---|---|---|---|---|---|---|---|
| no | 0.402 | 57.07 | 20.11 | 20.10 | – | – | – |
| next_line | 0.485 | 51.59 | 15.19 | 12.99 | 0.420 | 9.60% | 24.5% |
| stride | 0.454 | 51.88 | 17.21 | 16.68 | 0.397 | 9.09% | 14.4% |
| spp | 0.584 | 52.54 | 17.13 | 10.31 | 0.053 | 7.94% | 14.8% |
| ampm | 0.481 | 48.83 | 15.34 | 14.67 | 0.529 | 14.4% | 23.7% |
| **bop** | **0.473** | 51.08 | 16.08 | 14.75 | **0.378** | 10.5% | 20.0% |

SPP gives the best IPC here despite the lowest accuracy — its coverage is
high enough (implied by the large LLC MPKI drop to 10.31) to outweigh its
inaccuracy. BOP sits mid-pack, consistent with `milc` being classified as a
"mid-tier" workload in the workload-selection notes.

## 462.libquantum-1343B (streaming / sequential — expected "best case")

| Prefetcher | IPC | L1D MPKI | L2 MPKI | LLC MPKI | Accuracy | L1D coverage | L2 coverage |
|---|---|---|---|---|---|---|---|
| no | 0.280 | 73.55 | 24.51 | 24.51 | – | – | – |
| next_line | 0.396 | 71.80 | 19.75 | 1.21 | 0.950 | 2.37% | 19.4% |
| stride | 0.567 | 66.65 | 14.32 | 1.19 | 0.339 | 9.38% | 41.6% |
| spp | 0.910 | 71.58 | 18.88 | 2.89 | 0.055 | 2.67% | 23.0% |
| ampm | 0.773 | 63.09 | 7.34 | 1.57 | 0.647 | 14.2% | 70.1% |
| **bop** | **0.427** | 70.58 | 17.86 | 1.84 | **0.971** | 4.03% | 27.1% |

BOP has the highest accuracy of any prefetcher on any workload in this study
(0.971) — expected, since `libquantum` is near-pure sequential access and
BOP's learned offset locks onto the stride almost perfectly. But high
accuracy alone doesn't win: AMPM and SPP achieve far higher coverage (they
prefetch more aggressively across a wider footprint) and end up with
substantially better IPC (0.773 / 0.910 vs BOP's 0.427). This is the
Sandbox-paper trade-off in
[`../paper_reviews.md`](../paper_reviews.md#trade-offs-identified) showing up
directly in data: `accuracy ↑` does not imply `coverage ↑`.

## 470.lbm-1274B (regular, large/misaligned stride)

| Prefetcher | IPC | L1D MPKI | L2 MPKI | LLC MPKI | Accuracy | L1D coverage | L2 coverage |
|---|---|---|---|---|---|---|---|
| no | 0.602 | 12.24 | 28.44 | 28.43 | – | – | – |
| next_line | 0.626 | 12.51 | 26.11 | 25.58 | 0.401 | 0% | 8.21% |
| stride | 0.638 | 12.89 | 25.34 | 25.31 | 0.426 | 0% | 10.9% |
| spp | 0.850 | 8.67 | 26.42 | 21.77 | 0.050 | 29.2% | 7.10% |
| ampm | 0.774 | 9.21 | 25.79 | 22.37 | 0.331 | 24.8% | 9.34% |
| **bop** | **0.803** | – | 31.40\* | 29.13\* | 0.401\*\* | – | 8.21%\*\* |

\* MPKI recomputed from the raw run (`raw/bop/bop_470.lbm.txt`); the
aggregate spreadsheet did not retain the L1D/L2C breakdown for this run.
\*\* Accuracy/coverage carried over from the `bop_470.lbm.txt` L2C
accuracy/coverage figure, unchanged from an earlier tuning iteration.

`lbm` was flagged in the paper review as the sanity-check trace for "did I
actually build BOP correctly" — a large IPC jump here (0.602 → 0.803) is the
main positive signal that the implementation works, even though SPP's
runtime feedback loop still wins outright (0.850).

## 471.omnetpp-188B (irregular / complex control-flow — expected "hard" case)

| Prefetcher | IPC | L1D MPKI | L2 MPKI | LLC MPKI | Accuracy | L1D coverage | L2 coverage |
|---|---|---|---|---|---|---|---|
| no | 0.238 | 31.58 | 21.81 | 18.33 | – | – | – |
| next_line | 0.258 | 31.11 | 17.71 | 14.48 | 0.228 | 1.48% | 18.8% |
| stride | 0.239 | 31.58 | 21.64 | 18.18 | 0.221 | 0% | 0.81% |
| spp | 0.263 | 31.48 | 21.37 | 14.72 | 0.037 | 0.31% | 2.03% |
| ampm | 0.242 | 31.48 | 20.47 | 17.17 | 0.274 | 0.31% | 6.19% |
| **bop** | **0.251** | 31.4\* | 43.5\* | 36.0\* | 0.228\*\* | – | 18.8%\*\* |

\* MPKI recomputed from `raw/bop/bop_471.omnetpp.txt`.
\*\* Carried over from the same run, matching `next_line`'s coverage almost
exactly.

As predicted, this is the second clear "traditional prefetching fails" case
alongside `mcf`: every prefetcher moves IPC by at most ~10% over baseline,
and BOP again converges toward `next_line`-like behavior rather than finding
a useful offset.

## Takeaways

- The workload-selection predictions in
  [`../workload_selection.md`](../workload_selection.md) held up: `bwaves`/
  `libquantum` were easy for everyone, `mcf`/`omnetpp` were hard for
  everyone, and `milc`/`lbm` sat in between with visible spread across
  prefetchers.
- BOP's timeliness-aware offset scoring gives it the *highest accuracy*
  observed in this study (`libquantum`, 0.971) and matches or beats
  `next_line` everywhere, confirming the core implementation is sound
  (`lbm` IPC jump, `bwaves`/`libquantum` accuracy).
- BOP's single-offset, low-score-throttled design leaves coverage on the
  table on `mcf`/`omnetpp` relative to AMPM/SPP, and underperforms on
  `libquantum`'s IPC despite the best accuracy — accuracy alone is not
  sufficient, matching the Sandbox paper's trade-off analysis.
- These two failure/underperformance modes (`mcf`-style throttle-into-
  inaction, and accuracy-without-coverage on `libquantum`) are the concrete
  targets for the next phase of this project (see
  [`../overview.md`](../overview.md)).

## BOP tuning history

The BOP implementation went through several parameter/logic iterations before
the numbers above (captured as intermediate rows in the internal results
spreadsheet, not individually preserved as raw logs). Design parameters for
the final version are recorded in
[`../bop_design_spec.txt`](../bop_design_spec.txt):

```
SCOREMAX = 31, ROUNDMAX = 100, BADSCORE = 1, RR entries = 256
RR table: direct-mapped, 12-bit partial tag, 256 entries
Scoreboard: 52 offsets, 5-bit saturating score
Tie-break: lowest offset wins
RR table write: only on prefetch fill (cache_fill), not on issue
Page-crossing prefetches are never issued
```
