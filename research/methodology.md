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
`L2C.prefetcher` field (`no`, `next_line`, `stride`, `ampm`, `spp`, `bop`).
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
  `bin/champsim --baseline-demand-miss L2C:<count> ...`, or read directly off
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

Every run's full `bin/champsim` stdout is checked into
[`results/raw/`](results/raw/), organized by prefetcher configuration. The
aggregated comparison in
[`results/baseline_comparison.md`](results/baseline_comparison.md) is derived
directly from these raw files.

**These `results/raw/` logs are historical.** They predate the automation
below, were produced by hand, and their directory names (`spp_basic`,
`ampm_basic`, ...) are convenience labels chosen at the time, not verified
`L2C.prefetcher` module names — the actual module directories today are `no`,
`next_line`, `ip_stride`, `va_ampm_lite`, `spp_dev`, `bop` (see
`prefetcher/*/`). Treat every number in `results/raw/` as "what someone once
measured", not as reproduced from current source. Regenerating them is what
the automation below is for.

## Automation

`research/scripts/` builds, runs, and parses the same six-workload ×
six-prefetcher matrix in a way that can be rerun, resumed, and independently
verified. This section is the full walkthrough; `research/scripts/README.md`
covers just the config/template relationship and module layout.

### Environment setup / dependencies

Same as the upstream build (see the root `README.md`):

```sh
git submodule update --init
vcpkg/bootstrap-vcpkg.sh
vcpkg/vcpkg install
```

The automation itself only needs the Python 3 standard library — no extra
`pip install`.

### Configuration generation

Handled internally by `run_experiments.py` (via `lib/config_gen.py`): every
invocation regenerates `<output-root>/<final|smoke>/configs/<prefetcher>.json`
from the root `champsim_config.json` template, changing only
`L2C.prefetcher`. `--check` verifies this invariant without needing a build
or traces:

```sh
python3 research/scripts/run_experiments.py --check
```

This also prints the current `L2C.prefetch_activate` value verbatim (it
gates whether RFO misses invoke the L2 prefetcher callback) — this stage
records that setting, it does not change it.

### Dry run

Prints the full build+run plan (configs, build dirs, exact simulation
commands) without writing or executing anything:

```sh
python3 research/scripts/run_experiments.py --trace-root /path/to/traces --dry-run
```

### Smoke run

A fast sanity pass (0 warmup / 1,000,000 simulation instructions by default)
that writes into `<output-root>/smoke/` — a completely separate tree and
manifest (`smoke/manifest.json`) from the final baseline
(`<output-root>/final/manifest.json`). Smoke results are never picked up by
`parse_results.py`'s default (final) invocation, and must never be reported
as baseline numbers.

```sh
python3 research/scripts/run_experiments.py --trace-root /path/to/traces --smoke
```

### Full run

```sh
python3 research/scripts/run_experiments.py \
  --trace-root /path/to/traces \
  --output-root research/results/reproduced \
  --warmup-instructions 50000000 \
  --simulation-instructions 200000000 \
  --jobs 4
```

Refuses to run (exit nonzero) if the working tree is dirty, unless
`--allow-dirty` is passed — a dirty tree means the config/binary might not
match any committed source. This gate does not apply to `--smoke`,
`--build-only`, `--parse-only`, `--dry-run`, or `--check`.

Each prefetcher gets its own isolated build (own object dir, own binary, own
generated Makefile fragment — see `lib/build.py`), so a run can never
silently reuse a binary built for a different `L2C.prefetcher`.

### Resuming / re-running

- A run already recorded `success` in the manifest is skipped by default.
- A run recorded `failed` or `interrupted` is skipped unless `--resume` (or
  `--force`) is passed.
- `--force` reruns everything regardless of prior status.
- A `running` entry found on disk at startup (left behind by a process that
  was killed outright, e.g. `SIGKILL`, with no chance to clean up) is
  swept to `interrupted` before any decisions are made — it is never
  mistaken for still-in-progress work.
- `SIGINT`/`SIGTERM` during a run mark that run's manifest entry
  `interrupted` (not left dangling at `running`) before the process exits.

```sh
python3 research/scripts/run_experiments.py --trace-root /path/to/traces --resume
```

### Running a subset

```sh
python3 research/scripts/run_experiments.py --trace-root /path/to/traces \
  --workload 429.mcf-217B --prefetcher bop --prefetcher no
```

`--build-only` builds the selected prefetchers' binaries and stops.
`--parse-only` does nothing here (build/run are skipped); use
`parse_results.py` directly to (re)parse existing logs.

### Trace discovery

`--trace-root` is resolved in this order: the explicit flag, the
`CHAMPSIM_TRACE_ROOT` environment variable, a directory recovered from a
`CPU N runs <path>` line in an existing `results/raw/` log, then a
project-local `research/traces/` or `traces/` directory. No trace is ever
downloaded or committed by this automation.

### Result parser

```sh
python3 research/scripts/parse_results.py \
  --reproduced-root research/results/reproduced/final \
  --out-csv research/results/reproduced/final/metrics.csv \
  --out-json research/results/reproduced/final/metrics.json
```

By default this also includes every historical log under `results/raw/`
(pass `--no-historical` to exclude them). Historical and reproduced rows are
always distinguishable via the `provenance` column and are never merged into
a single baseline for coverage purposes (see below).

#### CSV / JSON schema

One row per (run, cache) for `cache` in `{L1D, L2C, LLC}`:

| column | meaning |
|---|---|
| `provenance` | `historical` or `reproduced` |
| `prefetcher` | module name (`reproduced`) or raw result-directory name (`historical`, **unverified**) |
| `prefetcher_verified` | `True` only for `reproduced` rows, where the name came from an actual `prefetcher/<name>/` directory |
| `workload` | logical trace name, e.g. `410.bwaves-945B` |
| `cache` | `L1D` / `L2C` / `LLC` |
| `source_log` | path to the stdout log this row was parsed from |
| `retired_instructions`, `cycles`, `ipc` | from the ROI's cumulative-IPC line |
| `load_miss`, `rfo_miss`, `demand_miss` | `demand_miss = load_miss + rfo_miss`, **never** the printed `TOTAL` miss count |
| `demand_mpki` | `demand_miss / retired_instructions * 1000` |
| `requested`, `issued`, `useful`, `useless`, `late` | raw prefetch counters; `None` (JSON `null` / empty CSV cell) if the log doesn't carry that counter (e.g. historical logs predate `PREFETCH TIMELINESS`, so `late` is missing there) |
| `filled` | always `None` — `cache_stats.h` has a `pf_fill` counter but no current printer (`plain_printer.cc`/`json_printer.cc`) emits it; recorded as missing rather than guessed |
| `accuracy` | `useful / issued` |
| `timeliness` | `(useful - late) / useful` |
| `issued_pki`, `useful_pki` | `issued` / `useful` per kilo-instruction |
| `coverage` | `(baseline_demand_miss - demand_miss) / baseline_demand_miss` against this row's provenance group's own `no`-prefetcher run of the same workload; **can be negative** (a regression) and is never clamped |
| `coverage_note` | `None` when coverage was computed; otherwise the specific reason it was refused |
| `trace_sha256`, `config_sha256`, `config_sha256_common` | provenance hashes (reproduced rows only; `None` for historical) |
| `parse_error` | `None`, or why this log couldn't be parsed (partial log, duplicate ROI section, inconsistent counters, ...) — all other fields are `None` in that case |

The JSON file is `{"parser_version": <int>, "rows": [<one object per CSV row>]}`.

#### Provenance semantics

- **`reproduced`** rows come from a `run_experiments.py` manifest entry with
  `status: success`; `prefetcher_verified` is always `True` because the name
  was validated against `prefetcher/*/` at run time.
- **`historical`** rows come from `results/raw/*/*.txt`; `prefetcher` is the
  raw directory name and `prefetcher_verified` is always `False`. A
  historical row is never promoted to `reproduced` — there is no code path
  that changes a row's `provenance`, regardless of how confident a later
  reader might be that, e.g., `no_prefetcher` really was `L2C.prefetcher =
  "no"`.

#### Coverage rules

Coverage for a `(provenance, workload)` group is computed only against a
`prefetcher == "no"` row in the **same** provenance group, and only when
`lib.metrics.check_coverage_comparable()` passes:

- both runs' trace SHA-256 match,
- both runs used the same `warmup_instructions` / `simulation_instructions`,
- both runs' `config_sha256_common` match (the generated config with
  `L2C.prefetcher` normalized out — i.e. cores/cache/memory parameters are
  provably identical, not just assumed identical).

If any of these fail, or the group has no verified `no`-prefetcher baseline
(this is always true for the `historical` group today, since its baseline
directory is named `no_prefetcher`, not `no`, and carries no recorded config
hash to verify against), `coverage` is `None` and `coverage_note` says why.
This is intentionally stricter than the hand-computed coverage figures in
[`results/baseline_comparison.md`](results/baseline_comparison.md) — those
predate this verification and should be read as historical, not
re-derived.
