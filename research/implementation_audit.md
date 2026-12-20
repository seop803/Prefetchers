# Implementation audit (2026-09-06)

Reviewed revision: `8acf4e6`, including the project change `b8f735c`.
The implementation brief in `bop_design_spec.txt` is the source of intended
behavior; an original Claude Code task transcript was not available.

## Findings and disposition

| Finding | Disposition |
|---|---|
| Handwritten BOP rows disagree with archived logs, including milc, libquantum, lbm and omnetpp. Some rows mix TOTAL MPKI with demand MPKI. Negative coverage was clipped to zero. | Rebuild all 36 rows from LOAD+RFO counters with a checked-in script. Keep original logs untouched. |
| README uses nonexistent `stride`, `ampm`, `spp`, and `no_l2c` paths. | Use current module names and correct the example. Historical module identity remains unverified. |
| `--baseline-demand-miss L2C:...` does not match the actual `cpu0_L2C` cache name. Malformed values were parsed after simulation, with partial numeric strings accepted. | Validate exact names, unsigned counts and duplicates before simulation. |
| JSON drops `pf_late`. | Export the raw counter so timeliness can be derived outside stdout. |
| BOP uses fixed 64-byte blocks / 4-KiB pages without checking configuration. | Fail initialization on incompatible geometry. Remove the global one-time debug print. |
| Results are presented as proof of correct BOP learning and exact reproduction. | Remove those claims. Logs alone do not prove convergence, throttling causes or paper fidelity. |

## BOP limitations that require a new experimental variant

The current implementation is a **BOP-inspired constrained variant**, not
an independently validated reproduction of the paper. These behavioral
choices remain unchanged to preserve the checked-in brief and distinguish
historical results from a future corrected experiment:

1. **OFF-state learning can become stale.** The first phase permits cold-start
   prefetches. Later, a score <= 1 suppresses every prefetch, while only
   prefetch fills populate RR. Once outstanding requests drain, learning
   continues against a frozen table. A new phase with no matching RR tags
   can stay OFF indefinitely. Continuing the scoring loop is not continued
   observation of recent requests. A periodic probe policy or demand-driven
   RR updates can restore adaptation, but each relaxes an explicit brief
   requirement (strict OFF or fill-only writes). Evaluate such a change as
   a named variant; do not silently combine its results with these logs.
2. **Many candidates cannot score.** A 4-KiB page contains 64 cache lines.
   The same-page test in learning makes all offsets >= 64 unscoreable,
   although they consume slots in the 52-candidate round. This matches the
   existing code but limits the effective candidate set. Page protection
   on issue and on learning are distinct policies.
3. **RR completion feedback is selective.** When MSHR occupancy reaches
   50%, BOP requests a lower-level-only fill; ChampSim requests no response
   to this cache for that request. It therefore does not feed the L2 RR
   callback. A demand merging into a prefetch also changes its type, so the
   callback's `prefetch` flag can become false. The brief's "prefetch
   completion" is not equivalent to every issued request completing.
4. **RFO is filtered by configuration.** BOP accepts LOAD and RFO, but the
   checked-in L2 activation mask is `LOAD,PREFETCH`; RFO does not reach the
   learning callback. A future LOAD+RFO experiment must explicitly change
   the activation mask and rerun all comparable baselines.
5. **Metadata and triggering are variant assumptions.** The module uses
   low 20 metadata bits for RR index/tag and assumes downstream modules
   preserve them. It issues on demand hits as well as misses and may bypass
   L2; neither behavior should be described as a miss-only, always-L2 BOP.

## Measurement and provenance limits

- `pf_useful` follows upstream cache events, including in-flight merges.
  `pf_late` counts the local-prefetch MSHR-merge subset, not remaining latency
  or prefetches which were never useful. Warmup-issued requests can cross
  the ROI boundary, so useful/issued is not a tracked cohort probability.
- Cache prefetch counters are cache-wide. In multicore stdout they are
  repeated under CPU headings; do not sum those copies. This audit and
  the results parser are restricted to the archived single-core runs.
- Non-BOP archived logs lack timeliness counters. Report missing data as
  missing; do not infer zero lateness.
- The archived output starts at the simulation ROI. It does not record the
  build revision, complete configuration, warmup count or trace hash.
  For reruns, archive all of these plus the exact command and full stdout.
- The upstream baseline is commit `06de8d3`. Its history is preserved, as
  are LICENSE and copyright headers. This is a derivative repository,
  regardless of whether GitHub displays a formal fork relationship.

## Validation

Run `python3 research/scripts/summarize_results.py --check` to validate the
36 logs, counter identities, trace pairing and generated table. This checks
arithmetic and source consistency, not the truth of historical execution
claims. Validation performed in this review:

- Configuration generation with `./config.sh champsim_config.json`: passed.
- Existing Python suite: 228 tests run, 1 skipped, no failures.
- New results-parser regression suite: 3 tests passed.
- Generated comparison: all 36 logs checked successfully.
- Full C++ build: blocked. vcpkg bootstrap succeeded, but dependency
  installation failed because `pkg-config` is absent; the environment
  disallowed the package manager's required UID/group operations. A build
  attempt consequently stopped at missing `fmt/core.h`. C++ compilation
  and runtime validation remain outstanding.
- Full SPEC reruns: not performed; traces are not included here.
