# Prefetchers

A [ChampSim](https://github.com/ChampSim/ChampSim) fork for runtime-aware,
ML-assisted hardware prefetching research. This repository is currently in
its **baseline** stage: an original Best-Offset Prefetcher (BOP)
implementation, evaluated against ChampSim's built-in prefetchers on a
literature-motivated set of SPEC CPU2006 workloads.

- **What changed vs. upstream ChampSim**, and why: [`NOTICE.md`](NOTICE.md)
- **Project goal, current stage, and what's next**: [`research/overview.md`](research/overview.md)
- **Why these workloads**: [`research/workload_selection.md`](research/workload_selection.md)
- **Literature review** (BOP, Sandbox, and the rest of the reading list): [`research/paper_reviews.md`](research/paper_reviews.md)
- **Results**: no-prefetch vs. next-line/stride/AMPM/SPP vs. BOP, all six workloads: [`research/results/baseline_comparison.md`](research/results/baseline_comparison.md) (historical; see below to reproduce)
- **New prefetcher implementation**: [`prefetcher/bop/`](prefetcher/bop/) (design brief: [`research/bop_design_spec.txt`](research/bop_design_spec.txt); paper-vs-brief-vs-code behavioral contract, including a separate `prefetcher/bop_recovery/` variant: [`research/bop_behavioral_contract.md`](research/bop_behavioral_contract.md)). BOP's learning logic (`inc/bop_core.h`) is ChampSim-independent and unit-tested: `make test TEST_NUM=900` or `test/bin/000-test-main "[bop-core]"` after `./config.sh champsim_config.json && make`.
- **Reproducing the baseline matrix**: `python3 research/scripts/run_experiments.py --check` (sanity-checks the automation itself), then see [`research/methodology.md#automation`](research/methodology.md#automation) for `--dry-run`/`--smoke`/full-run/`--resume` and the result parser.

## License

ChampSim is licensed under Apache-2.0 (see [`LICENSE`](LICENSE)); this fork
keeps that license for the derivative work as well. See
[`NOTICE.md`](NOTICE.md) for the list of modified files and new files added
on top of upstream ChampSim, per Apache-2.0 §4(b)/(c).

If you use ChampSim itself in your work, please cite it (see upstream's
request, reproduced here since this is a derivative work):

    Gober, N., Chacon, G., Wang, L., Gratz, P. V., Jimenez, D. A., Teran, E., Pugsley, S., & Kim, J. (2022). The Championship Simulator: Architectural Simulation for Education and Competition. https://doi.org/10.48550/arXiv.2210.14324

---

## Building and running (upstream ChampSim instructions)

### Download dependencies

ChampSim uses [vcpkg](https://vcpkg.io) to manage its dependencies, included
here as a submodule:
```sh
git submodule update --init
vcpkg/bootstrap-vcpkg.sh
vcpkg/vcpkg install
```

### Compile

ChampSim takes a JSON configuration script; see `champsim_config.json` for a
fully-specified example (currently configured to build the L2 prefetcher as
`bop`, this fork's implementation). All options in it are optional and fall
back to defaults if omitted.
```sh
./config.sh champsim_config.json
make
```

### Run a simulation

```sh
bin/champsim --warmup-instructions 50000000 --simulation-instructions 200000000 ~/path/to/traces/410.bwaves-945B.champsimtrace.xz
```

The warmup/simulation instruction counts are the number of instructions
retired; printed statistics cover only the simulation phase. To compute
prefetch coverage against a `no`-prefetcher baseline, also pass
`--baseline-demand-miss L2C:<baseline_demand_miss_count>` (see
[`research/methodology.md`](research/methodology.md)).

### Switching prefetchers

Set `L2C.prefetcher` in the configuration file to `no`, `next_line`,
`stride`, `ampm`, `spp`, or `bop`, then re-run `./config.sh` and `make` (the
prefetcher module is selected at build time).

### Adding your own prefetcher

```sh
mkdir prefetcher/mypref
cp prefetcher/no_l2c/no.cc prefetcher/mypref/mypref.cc
# edit prefetcher/mypref/mypref.cc, then set "prefetcher": "mypref" in
# champsim_config.json's L2C section, and rebuild.
```

### Traces

This fork's experiments use standard ChampSim-format traces (`*.champsimtrace.xz`);
see [`research/results/raw/README.md`](research/results/raw/README.md) for
which traces and where to find them. For other traces: DPC-3 SPEC CPU traces
(https://dpc3.compas.cs.stonybrook.edu/champsim-traces/speccpu/) or CRC-2
traces (http://bit.ly/2t2nkUj); tracing your own programs is covered in
`tracer/`.
