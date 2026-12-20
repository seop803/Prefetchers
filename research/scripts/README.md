# Baseline automation scripts

Reproducible ChampSim baseline experiments: config generation, an isolated
per-prefetcher build + run matrix, and a log parser. Full walkthrough (env
setup, every CLI flag, resume semantics, CSV/JSON schema, provenance rules)
is in [`../methodology.md`](../methodology.md#automation). This file covers
just the config/template relationship and the module layout.

## Generated config vs. source template

The single source of truth for "what a baseline run measures" is
[`../../champsim_config.json`](../../champsim_config.json) at the repo root
(cores, cache geometry, memory timing, `prefetch_activate`, ...). Nothing
here hand-edits that file per prefetcher.

`lib/config_gen.py` reads it, deep-copies it, and sets exactly one field —
`L2C.prefetcher` — to the module under test. `L2C.prefetcher`'s valid values
are discovered from `prefetcher/*/` directory names (this **is** the module
name, per `config/modules.py`'s resolution rule) — never from historical
result-directory names like `spp_basic`, which predate this automation and
are not module names.

The generated config is written to
`<output-root>/<final|smoke>/configs/<prefetcher>.json`, hashed (SHA-256),
and that hash is recorded in the run manifest. `--check` (see below) asserts
that any two generated configs are byte-identical outside of
`L2C.prefetcher`, and the same invariant is covered by
`tests/test_config_gen.py`.

## Modules

- `lib/config_gen.py` — template -> per-prefetcher config, config diffing.
- `lib/trace_discovery.py` — trace-root resolution, per-trace SHA-256/size.
- `lib/build.py` — isolated `config.sh` + `make` build per prefetcher.
- `lib/manifest.py` — the run manifest schema, atomic writes, resume state.
- `lib/provenance.py` — git/compiler/host info for the manifest.
- `lib/champsim_log.py` — stdout log -> structured counters.
- `lib/metrics.py` — accuracy/timeliness/coverage/MPKI formulas + the
  coverage-comparability gate.
- `lib/historical.py` — discovery of pre-automation logs under
  `research/results/raw/`.
- `run_experiments.py` — the CLI runner (build + run matrix).
- `parse_results.py` — the CLI parser (logs -> CSV/JSON).
- `tests/` — `python3 -m unittest discover -s research/scripts/tests`.

## Quick start

```sh
python3 research/scripts/run_experiments.py --check
python3 research/scripts/run_experiments.py --trace-root /path/to/traces --dry-run
python3 research/scripts/run_experiments.py --trace-root /path/to/traces --smoke
```

See [`../methodology.md`](../methodology.md#automation) for the full run,
`--resume`, single-workload/single-prefetcher runs, and the parser.
