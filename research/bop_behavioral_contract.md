# BOP behavioral contract

This document separates three things that earlier project notes
(`research/results/baseline_comparison.md`, `research/paper_reviews.md`)
sometimes ran together: what Michaud's BOP paper actually specifies, what
this project's own brief (`bop_design_spec.txt`) asked for, and what the
code before this pass actually did. **No primary-source access to Michaud,
"Best-Offset Hardware Prefetching" (HPCA 2016) or an author-provided
reference implementation was available in this session** — every "paper"
cell below is `unverified` unless stated otherwise, and should not be read
as a confirmed claim about the paper. Do not treat this project's C++ as a
validated reproduction of the paper; it is a BOP-*inspired* design built to
the brief in `bop_design_spec.txt`.

Two module directories now implement this contract with one deliberate
difference, both built on the same ChampSim-independent core
(`inc/bop_core.h`):

- **`bop`** (`prefetcher/bop/`) — `RecoveryMode::NONE`. This is the
  **baseline implementation for this portfolio's existing and future BOP
  numbers**: RR is written only from `prefetcher_cache_fill()`, exactly as
  `bop_design_spec.txt` item 4 specifies. Behaviorally and numerically
  identical to the pre-refactor `bop` (verified: see "Refactor
  equivalence" below) — existing results in `results/baseline_comparison.md`
  and any future run of `bop` still describe this code path.
- **`bop_recovery`** (`prefetcher/bop_recovery/`) — `RecoveryMode::SAMPLED_DEMAND`.
  Diverges from brief item 4 on purpose (see "OFF-state learning" below).
  **Not used for any baseline number in this repository.** Treat its output
  as a distinct, unvalidated variant until it has its own experiment run.

## Contract table

| Item | Paper (Michaud HPCA'16) | Project brief (`bop_design_spec.txt`) | Implementation before this pass | Final decision (this pass) |
|---|---|---|---|---|
| RR insertion event | `unverified` | "RR table write는 prefetch 완료(cache_fill) 시점에만 수행" | Only in `prefetcher_cache_fill()`, gated on `prefetch` flag | **`bop`: unchanged** (fill-only). **`bop_recovery`: also on every demand access while OFF** — named, separate module (see below) |
| RR index / tag | `unverified` | "direct-mapped, 256 entry, 12-bit partial tag" | `index = line & 0xFF`, `tag = (line >> 8) & 0xFFF` | Unchanged; now a parameter (`Params::rr_table_size`, `rr_tag_bits`) instead of hardcoded, validated at construction (power-of-two size, tag_bits in [1,32]) |
| RR replacement | `unverified` | direct-mapped (implied by "256 entry, direct-mapped") | one way per index, last write wins, no LRU | Unchanged |
| Offset candidate list | `unverified` (paper is reported elsewhere to use a specific 52-value list; this project did not have that source to check against) | not specified beyond "52개 offset" | Fixed list of 52 values, largest 270 | Unchanged (kept as `Params::offsets`, still defaults to the same 52 values) |
| Positive/negative offset | `unverified` | not specified | Only positive offsets (list has no negative values) | Unchanged; not evaluated in this pass |
| Offset evaluation frequency | `unverified` | "Demand access마다 round-robin으로 offset 하나씩 테스트" | Exactly one candidate per demand (LOAD/RFO) access | Unchanged; unit-tested (`test/cpp/src/900-bop-core.cc`) |
| Score update | `unverified` | not specified beyond scoring existing | `+1` on RR hit at the current candidate's lookback line, no decay, no negative scoring | Unchanged |
| SCOREMAX | `unverified` | author-chosen: 31 (5-bit) | 31, ends phase immediately when reached | Unchanged; parameterized, still defaults to 31 |
| ROUNDMAX (meaning) | `unverified` | author-chosen: 100 rounds (one round = one full sweep of all offsets) | Phase ends after 100 full sweeps with no offset reaching SCOREMAX | Unchanged |
| BADSCORE | `unverified` | author-chosen: 1 | Phase's winning score `<= 1` -> OFF (see below) | Unchanged value; ON/OFF logic restructured but not changed (see next row) |
| Prefetch OFF state | `unverified` | "BADSCORE 이하면 prefetch OFF, learning은 계속 진행" | `best_score <= BADSCORE` -> `best_offset = INITIAL_BEST_OFFSET` but issuance is gated off by a separate `prefetch_is_enabled()` check; **cold start (phase 0) is always ON regardless of score**, an addition the pre-refactor code's own comment called "deadlock prevention" | Unchanged logic, now `Core::is_enabled()`; the cold-start override is preserved and documented as a project-specific addition, not a paper or brief requirement |
| OFF state's learning source | `unverified` | brief says learning continues during OFF, but RR is fill-only (item 4) — the brief does not reconcile this with "OFF means no prefetches issue, so no fills happen" | Learning loop (`test_one_offset`) *did* keep running while OFF, but RR received zero new entries (no prefetches -> no fills), so learning was running against a table that could no longer change. This is **a bug relative to the brief's own intent** ("learning은 계속 진행" implies learning should be able to notice new patterns), not merely a strict reading of it | **`bop`: left as-is** — the brief's literal fill-only rule is honored, and the resulting staleness is documented and reproduced by a deterministic test rather than silently accepted or silently fixed. **`bop_recovery`: fixed** via demand-driven RR writes while OFF (a documented divergence from brief item 4) |
| Initial offset | `unverified` | "초기 D는 논문의 값" (brief defers to the paper, which was not available) | `INITIAL_BEST_OFFSET = 1` | Unchanged; the brief's deferral to the paper is still unresolved (`unverified`) — offset 1 was picked as *a* reasonable default (also the smallest candidate), not confirmed against the paper |
| Tie-breaking | `unverified` | "동점 처리 = 낮은 offset 우선" (explicit) | Lowest offset wins ties | Unchanged; unit-tested directly |
| Page-boundary policy | `unverified` | "페이지 경계를 넘는 prefetch는 발행하지 않음" (issue-side only) | Issue-side: blocked. Learning-side: the RR lookback (`previous_line`) is *also* required to be same-page as the demand, which the brief never mentions | **Both policies confirmed intentional and unchanged** (see "Page and offset policy" below for why offsets >= blocks-per-page are still kept in the round list despite never being able to score) |
| Hit/miss issue trigger | `unverified` | not specified | `CACHE::try_hit()` calls `prefetcher_cache_operate()` for every access in `pref_activate_mask` **before** hit/miss is resolved — so BOP tests an offset and can issue a prefetch on a demand **hit**, not only a miss | Unchanged; documented explicitly (see "ChampSim event path" below) |
| LOAD/RFO handling | `unverified` | not specified | `bop`'s callback accepts `access_type::LOAD` and `access_type::RFO` | Unchanged in the module itself, **but currently moot**: `champsim_config.json`'s `L2C.prefetch_activate = "LOAD,PREFETCH"` excludes RFO, so `CACHE::should_activate_prefetcher()` never calls into BOP for an RFO access at all. The module-level RFO branch is dead code under the current config |
| Fill destination | `unverified` | not specified | `prefetch_line(addr, fill_this_level, metadata)` where `fill_this_level = (MSHR occupancy < 0.5)`; `false` means "lower-level-only" (skip filling this cache) | Unchanged (see "ChampSim event path") |
| MSHR/PQ pressure | `unverified` | not specified | `prefetch_line()` drops the request if the PQ is full (`internal_PQ.size() >= PQ_SIZE`); BOP does not check the return value | Unchanged: **BOP still has no feedback path for a rejected request** — it does not retry, does not penalize the offset, does not distinguish an accepted-but-never-filled prefetch from a PQ-rejected one |
| Metadata encode/decode | `unverified` | not specified | 20 bits used: 12-bit tag `<<` 8 + 8-bit index, round-tripped through `prefetch_metadata` / `prefetcher_cache_fill`'s `metadata_in` | Unchanged; unit-tested directly, and now parameterized on `rr_index_bits` (`log2(rr_table_size)`) instead of the literal `8` |

## Refactor equivalence

`bop`'s adapter (`prefetcher/bop/bop.cc`, `bop.h`) was rewritten to delegate
all state and logic to `bop_core::Core` (`inc/bop_core.h`), configured with
`RecoveryMode::NONE` and the same defaults (256-entry RR, 12-bit tag, 52
offsets, SCOREMAX 31, ROUNDMAX 100, BADSCORE 1, initial offset 1). This was
checked, not assumed:

```
$ ./config.sh champsim_config.json && make -j
$ bin/champsim --warmup-instructions 0 --simulation-instructions 1000000 \
    410.bwaves-945B.champsimtrace.xz
cpu0->cpu0_L2C PREFETCH ACCURACY: 0.4671 (pf_useful=71 / pf_issued=152)
cpu0->cpu0_L2C PREFETCH TIMELINESS: 0.7465 (pf_timely=53 / pf_useful=71) [pf_late=18]
cpu0->cpu0_L2C DEMAND MISS (LOAD+RFO): 156
```

These numbers are byte-for-byte identical to the pre-refactor implementation
on the same trace/instruction count. This is the evidence for "refactor
preserved `bop`'s behavior", not an assumption.

## OFF-state learning: the bug, reproduced

The staleness scenario in the task brief is real and is exactly what
`inc/bop_core.h` implements under `RecoveryMode::NONE`:

```
score <= BADSCORE at phase end
  -> is_enabled() == false
  -> on_demand_access() never returns issue=true
  -> prefetcher_cache_fill() is therefore never called for this instance
  -> RR receives zero new entries from this point on
  -> a later, perfectly regular access pattern is invisible to RR
  -> every future phase also ends with a low/zero score
  -> permanently OFF
```

`test/cpp/src/900-bop-core.cc`'s
`"bop_core RecoveryMode::NONE stays OFF forever once outstanding prefetches
drain (the documented bug)"` reproduces this deterministically: drive a
fixed-seed random (uncorrelated) stream to force OFF, then feed a fresh,
perfectly regular stride-1 stream for five more full phases, and assert
`is_enabled()` never becomes true and `rr_inserts_from_fill` stays at 0.

This is not a hypothetical edge case for `mcf`/`omnetpp`-like traces
specifically — it is a structural property of the fill-only RR write rule
combined with an OFF gate on issuance: *any* trace that goes OFF loses the
ability to detect a subsequent regular phase, by construction, regardless
of which trace it is. Whether this actually happens partway through a real
200M-instruction SPEC run (as opposed to only near the very start, before
the recorded telemetry snippet below) was not checked in this pass — that
requires the full-trace runs this stage explicitly does not perform.

A brief real-trace telemetry check (`CHAMPSIM_BOP_TELEMETRY=1`, `mcf`,
first 5,000,000 instructions) found BOP staying ON throughout that window,
which is consistent with the bug (it simply hadn't been triggered yet in
that window) but is not evidence either way about the full run.

### Fix candidates considered

1. **Periodic probe (issue a prefetch anyway while OFF, on a timer).**
   Rejected for this pass: adds prefetch traffic (and therefore possible
   cache pollution / bandwidth cost) purely to test recovery, which is a
   bigger behavioral change than the other two options, and does not obviously
   simplify to "the same brief, minus one broken assumption" the way (3) does.
2. **Bounded recovery phase (e.g. re-enter a cold-start-like phase after N
   consecutive OFF phases, regardless of score).** Rejected for this pass:
   requires new state (a consecutive-OFF-phase counter) and a second special
   case in `is_enabled()`/`finish_learning_phase()` beyond the existing
   cold-start override, for a benefit (bounded periodic re-tries) that
   overlaps significantly with (3) at more implementation complexity.
3. **Sampled/demand-driven RR update while OFF (implemented as `bop_recovery`).**
   Chosen: no new prefetch traffic (nothing is issued while OFF), no new
   state (reuses the existing RR table), and the smallest possible code
   change (`on_demand_access()` gains one conditional `rr_insert()` call).
   Cost: it diverges from `bop_design_spec.txt` item 4's literal "fill-only"
   rule, and is arguably more hardware cost than (2) in the sense that it
   moves a write port onto the RR table's demand-access path rather than
   only its fill path, in HW terms an extra port or extra contention on an
   existing one. This is a genuine open cost, not a free win: `bop_recovery`
   is a separate module specifically so this trade-off is never applied to
   `bop`'s numbers without a reader noticing.

`bop_recovery`'s recovery is also demonstrated deterministically
(`"bop_core RecoveryMode::SAMPLED_DEMAND recovers after the same OFF-state
scenario"` in the same test file): the identical drive-to-OFF setup,
followed by the identical fresh regular pattern, does flip `is_enabled()`
back to true within the test's bound.

**No performance claim is made for `bop_recovery`.** It has not been run
against any SPEC trace end-to-end, and even if it had been, this stage does
not draw performance conclusions from it. It exists to make the recovery
question testable, not to assert BOP is now "fixed" in a way that improves
IPC or coverage.

## Page and offset policy

`BLOCKS_PER_PAGE = PAGE_SIZE / BLOCK_SIZE = 4096 / 64 = 64` for this
project's fixed geometry (`bop::prefetcher_initialize()` throws if
ChampSim's actual configured `BLOCK_SIZE`/`PAGE_SIZE` ever disagree with
these compile-time constants — this check already existed before this pass;
see `git log` on `prefetcher/bop/bop.cc`).

Of the default 52 offsets, 26 are `>= 64` (64, 75, 80, 81, 90, 96, 100, 108,
120, 125, 128, 135, 144, 150, 160, 162, 180, 192, 200, 216, 225, 240, 243,
250, 256, 270) — **exactly half the candidate list**. Checked directly:

- **Learning-side**: `same_page(demand_line, demand_line - offset)` requires
  `offset < 64` to have any chance of being true for a demand near a page's
  start, and is *structurally impossible* to satisfy once `offset >= 64`
  (subtracting 64+ lines always lands on a different or non-existent page
  for any address, since a page is only 64 lines). These offsets can be
  round-robin-selected and consume a round, but score is not increment-able for them.
- **Issue-side**: the same `same_page()` check independently blocks issuing
  at `demand_line + offset` when it crosses into the next page — this is
  the brief's explicit requirement and is unaffected by the above.
- **Round consumption**: confirmed by test
  (`"candidate offsets >= blocks-per-page consume a round but can never
  score"`) — an unscoreable offset still occupies its turn in the
  round-robin sweep, so roughly half of every learning phase's "bandwidth"
  is spent on candidates that cannot win under this project's fixed 4-KiB
  page / 64-byte block geometry.

**Decision: left unchanged.** Filtering offsets `>= blocks_per_page` out of
the round-robin list would change `bop`'s learning dynamics (faster
convergence among the remaining 26 candidates, different tie-break
outcomes) and would not be the same prefetcher `results/baseline_comparison.md`
was measured against. This is exactly the kind of change the task asks not
to make silently. It is recorded here as a known, bounded inefficiency
(never a correctness bug — a wasted candidate simply never wins, it doesn't
cause a wrong answer) and is a legitimate candidate for a future,
separately-named variant (e.g. `bop_pagefiltered`) if it's ever worth
building.

Whether the *paper's* candidate list also includes offsets past a page
boundary, and if so how it handles them, is `unverified` — no primary
source was available to check.

## ChampSim event path

Traced directly in `src/cache.cc` (this project's copy) rather than assumed:

- **`prefetch_line()`'s return value**: `true` if the request was queued
  onto the internal PQ, `false` if the PQ was already at `PQ_SIZE`
  (`CACHE::prefetch_line`, `src/cache.cc`). `sim_stats.pf_requested` is
  incremented unconditionally; `sim_stats.pf_issued` only on the `true`
  path. **Neither `bop` nor `bop_recovery` inspect this return value** — a
  PQ-full rejection is silently dropped with no feedback into the RR table
  or the scoreboard. This is unchanged from before the refactor and is now
  visible in telemetry only indirectly (there is no
  `prefetch_rejected_by_pq` counter in this pass — see "Telemetry" below
  for what was and wasn't added).
- **Fill destination**: `fill_this_level = (get_mshr_occupancy_ratio() < 0.5)`
  is passed to `prefetch_line()`; ChampSim negates it internally
  (`!fill_this_level` becomes the PQ entry's `skip` / `local_pref` routing).
  Under light MSHR load, the prefetch fills this cache (L2C); under heavy
  load, it's requested "lower-level-only" — this cache does not consume a
  way for it.
- **Lower-level-only fill's L2 callback**: a lower-level-only prefetch does
  *not* call `CACHE::handle_fill()` on this cache (it never occupies this
  cache's MSHR/way), so `prefetcher_cache_fill()` is **not** invoked here
  for it. BOP gets no RR-learning signal at all for prefetches it explicitly
  routed around this cache.
- **Demand merging into an in-flight prefetch — type change**:
  `CACHE::mshr_type::merge()` (`src/cache.cc`) sets
  `retval = (successor.type == PREFETCH) ? predecessor : successor`. When a
  demand (successor) merges into an existing in-flight prefetch
  (predecessor), the merged MSHR entry's `type` becomes the demand's type
  (LOAD/RFO), **not** PREFETCH.
- **Fill's `prefetch` flag after such a merge**: `CACHE::handle_fill()`
  passes `(fill_mshr.type == access_type::PREFETCH)` as `prefetcher_cache_fill`'s
  `prefetch` argument. After a demand-into-prefetch merge, this is `false`
  — even though `fill_mshr.data_promise->pf_metadata` (passed as
  `metadata_in`) still carries the *original* prefetch's RR-encoding
  (`data_promise` is inherited from `predecessor`, unconditionally, in
  `merge()`). **Concretely: this is arguably the single most timely case a
  prefetcher could learn from (a prefetch that arrived just as it was
  needed), and both `bop` and `bop_recovery` currently discard it** — `if
  (prefetch) core_.on_prefetch_fill(...)` skips it because `prefetch` reads
  false, despite `metadata_in` being perfectly valid. This was not fixed in
  this pass (fixing it means changing `handle_fill()`'s general contract,
  which is out of BOP's own module and affects every prefetcher, well
  beyond this stage's scope) but is now visible: `bop`/`bop_recovery`'s
  telemetry could be extended to detect it (see "Telemetry", `TODO` note)
  by comparing `metadata_in`-decoded validity against the `prefetch` flag,
  though this pass does not add that specific counter.
- **BOP's RFO code vs. `prefetch_activate`**: covered in the contract table
  above — RFO is dead code under the current `LOAD,PREFETCH` mask.
- **Demand hits also invoke BOP**: `CACHE::try_hit()` calls
  `should_activate_prefetcher()` / `impl_prefetcher_cache_operate()`
  unconditionally, before it knows whether the access is a hit or a miss.
  BOP's callback has no `cache_hit`-based branch (the parameter is accepted
  and ignored, `(void)cache_hit;`), so it learns and can issue on both.
- **Rejected-request RR feedback**: none, as above — this is unchanged and
  was not added in this pass.

## Telemetry

Opt-in via the `CHAMPSIM_BOP_TELEMETRY` environment variable (checked once,
in `prefetcher_initialize()`); when unset, `bop`/`bop_recovery` never call
`bop_core::emit_phase_summary()`, so there is no extra I/O and no branch
taken that a normal run wouldn't already take (`bop_core::Core`'s counters
themselves are always maintained — a handful of integer increments per
event — regardless of whether telemetry is read). One line is emitted per
*completed learning phase* (not per access), to `stderr`:

```
[BOP cpu0_L2C] phase=18 offset=1 score=15 state=ON reason=ROUNDMAX \
  on_tx=0 off_tx=0 rr_ins=50965(fill=50965,probe=0) rr_hit=1041/28293 \
  issued=87294 suppressed=1374
```

Counters available via `Core::telemetry()` (`inc/bop_core.h`,
`bop_core::Telemetry`): phases completed and by which reason (SCOREMAX vs.
ROUNDMAX), ON/OFF transition counts, RR lookups/hits/inserts (split by
fill vs. recovery-probe source), learning- and issue-side page-boundary
rejections, address-overflow rejections, and demand/issue/suppression
counts. Not added in this pass (documented here rather than silently
omitted): a counter for the "demand merged into a timely in-flight
prefetch, metadata valid but `prefetch` flag false" case described above,
and a `prefetch_rejected_by_pq` counter for `prefetch_line()` returning
`false`.

## What this pass did not do

- No SPEC-scale run of `bop` or `bop_recovery` (this stage's traces are
  synthetic/deterministic core-level inputs and one short real-trace smoke
  check for telemetry wiring, not a baseline-quality experiment).
- No performance or IPC claim for either module.
- No fix for the lower-level-only-fill / demand-merge RR blind spots
  described above (documented, not patched).
- No verification against the actual BOP paper or an author reference
  implementation (unavailable in this session) — every "paper" cell above
  is `unverified`.
