/*
 * Deterministic unit tests for bop_core::Core (inc/bop_core.h), the
 * ChampSim-independent BOP learning/state machine. These tests never touch
 * CACHE, a trace, or a full simulation -- they inject demand-access,
 * fill-feedback, and (for bop_recovery) demand-driven-probe events directly.
 *
 * Expected values in these tests are derived from the algorithm's own
 * specification (research/bop_behavioral_contract.md,
 * research/bop_design_spec.txt), not from observing what the current
 * implementation happens to output. Where that derivation isn't obvious
 * from the assertion alone, a comment explains the reasoning.
 */
#include <catch.hpp>
#include <cstdint>
#include <random>

#include "bop_core.h"

namespace {

// Simulates the real ChampSim feedback loop for one demand access: issue a
// prefetch if the core decides to, and -- since RecoveryMode::NONE only
// learns from prefetch fills -- immediately "fill" it so the RR table gets
// the anchor line. This models an idealized always-fills-before-next-access
// case; it is not a timing model, just enough for the learning logic itself
// to be exercised the way prefetcher_cache_fill() would drive it.
bop_core::Core::Decision step(bop_core::Core& core, uint64_t line)
{
  auto decision = core.on_demand_access(line);
  if (decision.issue)
    core.on_prefetch_fill(core.encode_rr_metadata(line));
  return decision;
}

void feed_stream(bop_core::Core& core, uint64_t start, uint64_t stride, std::size_t count)
{
  for (std::size_t i = 0; i < count; ++i)
    step(core, start + i * stride);
}

constexpr uint64_t kBlocksPerPage = 64; // matches PAGE_SIZE/BLOCK_SIZE = 4096/64, bop's actual geometry

} // namespace

// ---------------------------------------------------------------------
// RR table: 256 entries, direct-mapped, 12-bit partial tag (design spec #1)
// ---------------------------------------------------------------------

TEST_CASE("bop_core RR table has 256 entries with an 8-bit index and 12-bit tag", "[bop-core][rr-table]")
{
  bop_core::Core core{kBlocksPerPage};
  REQUIRE(core.params().rr_table_size == 256);
  REQUIRE(core.params().rr_tag_bits == 12);

  // index = line & 0xFF (8 bits), tag = (line >> 8) & 0xFFF (12 bits): total
  // 20 metadata bits, matching the RR-encoded prefetch metadata width.
  REQUIRE(core.rr_index(0x1'23) == 0x23);
  REQUIRE(core.rr_tag(0x1'23) == 0x1);
  REQUIRE(core.rr_index(0xABC'45) == 0x45);
  REQUIRE(core.rr_tag(0xABC'45) == 0xABC);
}

TEST_CASE("bop_core RR valid bit starts false for every entry", "[bop-core][rr-table]")
{
  bop_core::Core core{kBlocksPerPage};
  for (uint64_t line = 0; line < 256; ++line)
    REQUIRE_FALSE(core.rr_lookup(line));
}

TEST_CASE("bop_core RR is direct-mapped: a same-index insert evicts the previous tag", "[bop-core][rr-table][collision]")
{
  // Purpose: prove the RR replacement policy is direct-mapped (one way per
  // index, last writer wins), not associative.
  bop_core::Core core{kBlocksPerPage};

  const uint64_t line_a = 5;              // index 5, tag 0
  const uint64_t line_b = 5 + 7 * 256;     // index (5 + 7*256) & 0xFF == 5, tag 7

  REQUIRE(core.rr_index(line_a) == core.rr_index(line_b));
  REQUIRE(core.rr_tag(line_a) != core.rr_tag(line_b));

  core.rr_insert(line_a);
  REQUIRE(core.rr_lookup(line_a));

  core.rr_insert(line_b); // collides into the same index, overwriting line_a's tag
  REQUIRE_FALSE(core.rr_lookup(line_a));
  REQUIRE(core.rr_lookup(line_b));
}

TEST_CASE("bop_core RR metadata encode/decode round-trips through on_prefetch_fill", "[bop-core][metadata]")
{
  bop_core::Core core{kBlocksPerPage};
  const uint64_t anchor_line = 0x7'89; // index 0x89, tag 0x7

  const uint32_t metadata = core.encode_rr_metadata(anchor_line);
  REQUIRE_FALSE(core.rr_lookup(anchor_line)); // not inserted yet

  core.on_prefetch_fill(metadata);
  REQUIRE(core.rr_lookup(anchor_line));
  REQUIRE(core.telemetry().rr_inserts_from_fill == 1);

  // A line with the same index but a different tag must NOT match.
  REQUIRE_FALSE(core.rr_lookup(anchor_line + 256));
}

// ---------------------------------------------------------------------
// Scoreboard: 52 offsets, 5-bit saturating score, round-robin scheduling
// ---------------------------------------------------------------------

TEST_CASE("bop_core has 52 offset candidates by default", "[bop-core][scoreboard]")
{
  bop_core::Core core{kBlocksPerPage};
  REQUIRE(core.num_offsets() == 52);
  REQUIRE(core.offset_at(0) == 1); // offset 1 is candidate 0 (lowest, tie-break favorite)
}

TEST_CASE("bop_core evaluates exactly one offset candidate per demand access", "[bop-core][scoreboard][round-robin]")
{
  bop_core::Core core{kBlocksPerPage};
  REQUIRE(core.current_offset_index() == 0);
  step(core, 1000);
  REQUIRE(core.current_offset_index() == 1); // advanced by exactly one candidate
  step(core, 1001);
  REQUIRE(core.current_offset_index() == 2);
}

TEST_CASE("bop_core cycles through all 52 candidates before incrementing round_count", "[bop-core][scoreboard][round-robin]")
{
  bop_core::Core core{kBlocksPerPage};
  REQUIRE(core.round_count() == 0);
  for (std::size_t i = 0; i < 51; ++i) {
    step(core, 2000 + i);
    REQUIRE(core.round_count() == 0); // still finishing the first round
  }
  step(core, 2000 + 51); // the 52nd access: wraps current_offset_index_ back to 0
  REQUIRE(core.current_offset_index() == 0);
  REQUIRE(core.round_count() == 1);
}

TEST_CASE("bop_core ends the learning phase exactly at ROUNDMAX rounds with no scoring", "[bop-core][phase][roundmax]")
{
  bop_core::Params p;
  p.roundmax = 3;
  bop_core::Core core{kBlocksPerPage, p};

  // With nothing in the RR table, no candidate ever scores, so the phase
  // can only end via ROUNDMAX, after exactly roundmax * num_offsets demands.
  const std::size_t demands_per_phase = p.roundmax * core.num_offsets();
  for (std::size_t i = 0; i < demands_per_phase - 1; ++i) {
    step(core, 100'000 + i);
    REQUIRE(core.completed_learning_phases() == 0);
  }
  step(core, 100'000 + demands_per_phase - 1);
  REQUIRE(core.completed_learning_phases() == 1);
  REQUIRE(core.telemetry().phases_ended_by_roundmax == 1);
  REQUIRE(core.telemetry().last_phase_end_reason == bop_core::Telemetry::PhaseEndReason::ROUNDMAX);
}

TEST_CASE("bop_core ends the learning phase immediately when a score reaches SCOREMAX", "[bop-core][phase][scoremax]")
{
  bop_core::Params p;
  p.offsets = {1, 2}; // small candidate set so offset 1 comes up on every odd demand
  p.scoremax = 2;      // reach SCOREMAX after 2 scoring hits
  p.roundmax = 1000;   // must not be the thing that ends the phase here
  bop_core::Core core{kBlocksPerPage, p};

  // Cold start (phase 0) always issues at best_offset (initially 1) and
  // immediately fills, so every demand line becomes an RR anchor.
  step(core, 500);                      // tests offset 1 (no RR yet); issues+fills anchor 500
  REQUIRE(core.completed_learning_phases() == 0);
  step(core, 501);                      // tests offset 2; 501-2=499 not anchored -> no score
  step(core, 502);                      // tests offset 1; 502-1=501 anchored -> score(offset1)=1
  REQUIRE(core.score_at(0) == 1);
  step(core, 503);                      // tests offset 2 again
  step(core, 504);                      // tests offset 1; 504-1=503 anchored -> score(offset1)=2 == SCOREMAX
  REQUIRE(core.completed_learning_phases() == 1);
  REQUIRE(core.telemetry().phases_ended_by_scoremax == 1);
  REQUIRE(core.telemetry().last_selected_offset == 1);
  REQUIRE(core.telemetry().last_best_score == 2);
}

TEST_CASE("bop_core score never exceeds SCOREMAX", "[bop-core][scoreboard][saturation]")
{
  bop_core::Params p;
  p.offsets = {1};
  p.scoremax = 5;
  p.roundmax = 1000;
  bop_core::Core core{kBlocksPerPage, p};

  step(core, 900); // anchors 900, no score (nothing in RR yet)
  for (int phase = 0; phase < 3; ++phase) {
    // Each subsequent access re-scores offset 1 (previous demand is always
    // the anchor for a stride-1 stream), so this would overshoot SCOREMAX
    // without the phase ending exactly at SCOREMAX every time.
    for (uint64_t i = 0; i < p.scoremax; ++i)
      step(core, 901 + phase * 100 + i);
    REQUIRE(core.telemetry().last_best_score <= p.scoremax);
  }
}

TEST_CASE("bop_core tie-break picks the lowest offset", "[bop-core][phase][tie-break]")
{
  bop_core::Params p;
  p.offsets = {5, 3, 8}; // deliberately not sorted; 3 must still win
  p.roundmax = 40;        // enough rounds that scores clear BADSCORE before the phase ends
  bop_core::Core core{kBlocksPerPage, p};

  // A stride-1 cold-start stream anchors every line, so offsets 3, 5, and 8
  // all find "demand - offset" present in RR and score identically every
  // round (after a brief warm-up) -- exercising the tie-break, not just
  // "the only offset that scores".
  feed_stream(core, 10'000, 1, p.roundmax * core.num_offsets());

  REQUIRE(core.completed_learning_phases() == 1);
  REQUIRE(core.best_offset() == 3);
}

TEST_CASE("bop_core resets all scores at phase transition", "[bop-core][phase]")
{
  bop_core::Params p;
  p.offsets = {1, 2, 3};
  p.roundmax = 2;
  bop_core::Core core{kBlocksPerPage, p};

  feed_stream(core, 20'000, 1, p.roundmax * core.num_offsets());
  REQUIRE(core.completed_learning_phases() == 1);
  for (std::size_t i = 0; i < core.num_offsets(); ++i)
    REQUIRE(core.score_at(i) == 0);
  REQUIRE(core.current_offset_index() == 0);
  REQUIRE(core.round_count() == 0);
}

// ---------------------------------------------------------------------
// ON/OFF state (design spec #7; behavioral contract "OFF-state learning")
// ---------------------------------------------------------------------

TEST_CASE("bop_core cold start (phase 0) is always enabled at the initial offset", "[bop-core][on-off]")
{
  bop_core::Core core{kBlocksPerPage};
  REQUIRE(core.is_enabled());
  REQUIRE(core.best_offset() == core.params().initial_offset);
}

TEST_CASE("bop_core goes OFF when a completed phase's best score is at or below BADSCORE", "[bop-core][on-off]")
{
  bop_core::Params p;
  p.offsets = {1, 2, 3, 4};
  p.roundmax = 5;
  bop_core::Core core{kBlocksPerPage, p};

  // A uniformly-random stream (fixed seed) should not correlate with any
  // fixed lookback offset, so every candidate's score should stay at or
  // below BADSCORE and the phase should end OFF.
  std::mt19937_64 rng{0xC0FFEE};
  std::uniform_int_distribution<uint64_t> dist(0, uint64_t{1} << 40);
  for (std::size_t i = 0; i < p.roundmax * core.num_offsets(); ++i)
    step(core, dist(rng));

  REQUIRE(core.completed_learning_phases() == 1);
  REQUIRE(core.best_score() <= p.badscore);
  REQUIRE_FALSE(core.is_enabled());
  REQUIRE(core.telemetry().off_transitions == 1);
}

TEST_CASE("bop_core RecoveryMode::NONE stays OFF forever once outstanding prefetches drain (the documented bug)",
          "[bop-core][on-off][off-state-bug]")
{
  bop_core::Params p;
  p.offsets = {1, 2, 3, 4};
  p.roundmax = 5;
  p.recovery_mode = bop_core::RecoveryMode::NONE;
  bop_core::Core core{kBlocksPerPage, p};

  // 1) Drive into OFF with an uncorrelated stream, exactly like the previous test.
  std::mt19937_64 rng{0xC0FFEE};
  std::uniform_int_distribution<uint64_t> dist(0, uint64_t{1} << 40);
  for (std::size_t i = 0; i < p.roundmax * core.num_offsets(); ++i)
    step(core, dist(rng));
  REQUIRE_FALSE(core.is_enabled());
  // Phase 0 is the cold-start phase (always ON regardless of score -- see
  // the "prefetch OFF state" row in the behavioral contract), so it *did*
  // issue and fill on nearly every demand above. The bug is about what
  // happens starting from the first real OFF phase onward, not phase 0.
  const auto fills_once_off = core.telemetry().rr_inserts_from_fill;

  // "Outstanding prefetch drains": once OFF, on_demand_access() never
  // returns issue=true, so step() never calls on_prefetch_fill() again --
  // RR should receive no *further* entries from this point on.
  //
  // The workload now becomes perfectly regular (a fresh address region,
  // stride 1). Under RecoveryMode::NONE, RR is written only from fills, and
  // no prefetches are being issued -- so the new pattern is invisible to
  // the RR table no matter how long it continues. This is exactly the
  // staleness documented in research/bop_behavioral_contract.md.
  for (std::size_t phase = 0; phase < 5; ++phase)
    feed_stream(core, 5'000'000 + phase * 1000, 1, p.roundmax * core.num_offsets());

  REQUIRE_FALSE(core.is_enabled());
  REQUIRE(core.telemetry().on_transitions == 0); // never recovers
  REQUIRE(core.telemetry().rr_inserts_from_fill == fills_once_off); // RR stopped growing the moment it went OFF
}

TEST_CASE("bop_core RecoveryMode::SAMPLED_DEMAND recovers after the same OFF-state scenario",
          "[bop-core][on-off][recovery]")
{
  bop_core::Params p;
  p.offsets = {1, 2, 3, 4};
  p.roundmax = 5;
  p.recovery_mode = bop_core::RecoveryMode::SAMPLED_DEMAND;
  bop_core::Core core{kBlocksPerPage, p};

  std::mt19937_64 rng{0xC0FFEE};
  std::uniform_int_distribution<uint64_t> dist(0, uint64_t{1} << 40);
  for (std::size_t i = 0; i < p.roundmax * core.num_offsets(); ++i)
    step(core, dist(rng));
  REQUIRE_FALSE(core.is_enabled());
  const auto probes_before = core.telemetry().rr_inserts_from_recovery_probe;

  // The new regular pattern is now visible to RR even while OFF, because
  // every demand access (not just fills) writes its own line into RR.
  bool recovered = false;
  for (std::size_t phase = 0; phase < 5 && !recovered; ++phase) {
    feed_stream(core, 5'000'000 + phase * 1000, 1, p.roundmax * core.num_offsets());
    recovered = core.is_enabled();
  }

  REQUIRE(core.telemetry().rr_inserts_from_recovery_probe > probes_before);
  REQUIRE(recovered);
  REQUIRE(core.telemetry().on_transitions >= 1);
}

// ---------------------------------------------------------------------
// Page-boundary policy (design spec #6; behavioral contract "page and offset")
// ---------------------------------------------------------------------

TEST_CASE("bop_core never issues a prefetch that crosses a page boundary", "[bop-core][page-boundary]")
{
  bop_core::Core core{kBlocksPerPage}; // 64 lines/page, cold start best_offset=1
  const uint64_t last_line_of_page_0 = kBlocksPerPage - 1; // line 63

  const auto decision = core.on_demand_access(last_line_of_page_0);
  REQUIRE_FALSE(decision.issue); // 63+1=64 is page 1, not page 0
  REQUIRE(core.telemetry().issue_page_boundary_rejections == 1);
}

TEST_CASE("bop_core does not issue near address 0 or otherwise underflow the lookback subtraction", "[bop-core][underflow]")
{
  bop_core::Core core{kBlocksPerPage};
  // demand_line (0) < offset (1): the guarded subtraction must be skipped,
  // not wrap around to a huge unsigned value that could alias into RR.
  REQUIRE_NOTHROW(core.on_demand_access(0));
  REQUIRE(core.telemetry().rr_lookups == 0); // no lookback attempted at all for line 0, offset 1
}

TEST_CASE("bop_core rejects a would-be prefetch that overflows the address space", "[bop-core][overflow]")
{
  bop_core::Core core{kBlocksPerPage}; // cold start, best_offset=1
  const auto decision = core.on_demand_access(std::numeric_limits<uint64_t>::max());
  REQUIRE_FALSE(decision.issue);
  REQUIRE(core.telemetry().issue_overflow_rejections == 1);
}

TEST_CASE("bop_core learning lookback skips a candidate whose anchor would cross a page", "[bop-core][page-boundary][learning]")
{
  // Insert an RR entry at line 63 (last line of page 0). A demand at line 64
  // (first line of page 1) with offset candidate 1 would look back to line
  // 63 -- numerically adjacent, but on a different page.
  bop_core::Params p;
  p.offsets = {1};
  bop_core::Core solo{kBlocksPerPage, p};
  solo.rr_insert(63);
  const auto before = solo.score_at(0);
  solo.on_demand_access(64); // offset-1 candidate: previous_line=63, different page -> must not score
  REQUIRE(solo.score_at(0) == before);
  REQUIRE(solo.telemetry().learning_page_boundary_skips == 1);
}

TEST_CASE("candidate offsets >= blocks-per-page consume a round but can never score (documented, unchanged policy)",
          "[bop-core][page-boundary][offsets-ge-page]")
{
  // research/bop_behavioral_contract.md, "Page and offset policy": offsets
  // >= blocks_per_page are kept in the round-robin candidate list (matching
  // the original brief and historical `bop` results) even though same_page()
  // makes them structurally unable to ever score. This test locks in that
  // specific, deliberate inefficiency so a future change to it is a visible,
  // reviewed decision -- not an accidental behavior change.
  bop_core::Params p;
  p.offsets = {1, 100}; // 100 >= kBlocksPerPage (64): can never pass same_page()
  p.roundmax = 3;
  bop_core::Core core{kBlocksPerPage, p};

  feed_stream(core, 1'000'000, 1, p.roundmax * core.num_offsets());
  REQUIRE(core.completed_learning_phases() == 1);
  // offset 100 consumed exactly as many round-robin turns as offset 1 did,
  // but must have contributed zero learning-page-boundary-skip-free scoring.
  REQUIRE(core.telemetry().last_selected_offset == 1); // only the scoreable candidate can win
}

// ---------------------------------------------------------------------
// Config / geometry validation
// ---------------------------------------------------------------------

TEST_CASE("bop_core rejects invalid construction parameters", "[bop-core][config]")
{
  REQUIRE_THROWS_AS(bop_core::Core(0), std::invalid_argument); // blocks_per_page == 0

  bop_core::Params empty_offsets;
  empty_offsets.offsets.clear();
  REQUIRE_THROWS_AS(bop_core::Core(kBlocksPerPage, empty_offsets), std::invalid_argument);

  bop_core::Params odd_rr_size;
  odd_rr_size.rr_table_size = 200; // not a power of two
  REQUIRE_THROWS_AS(bop_core::Core(kBlocksPerPage, odd_rr_size), std::invalid_argument);

  bop_core::Params bad_tag_bits;
  bad_tag_bits.rr_tag_bits = 0;
  REQUIRE_THROWS_AS(bop_core::Core(kBlocksPerPage, bad_tag_bits), std::invalid_argument);
}

TEST_CASE("bop_core re-initialization (assigning a fresh Core) fully resets state", "[bop-core][reinit]")
{
  bop_core::Core core{kBlocksPerPage};
  feed_stream(core, 42, 1, 500);
  REQUIRE(core.telemetry().demand_accesses == 500);

  core = bop_core::Core{kBlocksPerPage}; // what prefetcher_initialize() does to core_
  REQUIRE(core.telemetry().demand_accesses == 0);
  REQUIRE(core.completed_learning_phases() == 0);
  REQUIRE(core.round_count() == 0);
  REQUIRE(core.current_offset_index() == 0);
  REQUIRE_FALSE(core.rr_lookup(42));
}

TEST_CASE("bop_core instances are fully independent of each other", "[bop-core][isolation]")
{
  bop_core::Core a{kBlocksPerPage};
  bop_core::Core b{kBlocksPerPage};

  feed_stream(a, 0, 1, 10'000);   // drives 'a' through several phases
  b.rr_insert(7);

  REQUIRE(a.telemetry().demand_accesses == 10'000);
  REQUIRE(b.telemetry().demand_accesses == 0);
  REQUIRE_FALSE(a.rr_lookup(7)); // a never saw line 7; b's insert must not leak into a
  REQUIRE(b.rr_lookup(7));
  REQUIRE(b.completed_learning_phases() == 0);
}

// ---------------------------------------------------------------------
// Synthetic pattern tests
// ---------------------------------------------------------------------

TEST_CASE("synthetic pattern: sequential access converges on offset 1", "[bop-core][pattern][sequential]")
{
  bop_core::Core core{kBlocksPerPage};
  feed_stream(core, 1'000, 1, 3 * 100 * core.num_offsets());
  REQUIRE(core.best_offset() == 1);
  REQUIRE(core.is_enabled());
}

TEST_CASE("synthetic pattern: fixed stride 4 converges on offset 4", "[bop-core][pattern][stride4]")
{
  // Every multiple of 4 in the default offset list (4, 8, 12, ...) scores
  // identically against a pure stride-4 stream (see reasoning in the
  // "tie-break" test above); offset 4 must win as the smallest of them.
  bop_core::Core core{kBlocksPerPage};
  feed_stream(core, 2'000, 4, 3 * 100 * core.num_offsets());
  REQUIRE(core.best_offset() == 4);
  REQUIRE(core.is_enabled());
}

TEST_CASE("synthetic pattern: random access does not falsely converge", "[bop-core][pattern][random]")
{
  bop_core::Core core{kBlocksPerPage};
  std::mt19937_64 rng{777}; // fixed seed: deterministic
  std::uniform_int_distribution<uint64_t> dist(0, uint64_t{1} << 40);
  for (int phase = 0; phase < 3; ++phase) {
    for (std::size_t i = 0; i < 100 * core.num_offsets(); ++i)
      step(core, dist(rng));
  }
  REQUIRE_FALSE(core.is_enabled());
  REQUIRE(core.best_score() <= core.params().badscore);
}

TEST_CASE("synthetic pattern: stride 1 then stride 8 adapts to the new phase", "[bop-core][pattern][phase-change]")
{
  bop_core::Core core{kBlocksPerPage};
  feed_stream(core, 10'000, 1, 3 * 100 * core.num_offsets());
  REQUIRE(core.best_offset() == 1);

  // Switch to a disjoint address region with stride 8 so old RR entries
  // from the stride-1 phase don't spuriously credit small offsets.
  feed_stream(core, 10'000'000, 8, 3 * 100 * core.num_offsets());
  REQUIRE(core.best_offset() == 8);
}

TEST_CASE("synthetic pattern: page-end access is blocked from issuing across the page", "[bop-core][pattern][page-end]")
{
  bop_core::Core core{kBlocksPerPage};
  for (uint64_t page = 0; page < 4; ++page) {
    const uint64_t last_line = page * kBlocksPerPage + (kBlocksPerPage - 1);
    core.on_demand_access(last_line);
  }
  REQUIRE(core.telemetry().issue_page_boundary_rejections >= 4);
}

TEST_CASE("synthetic pattern: repeated low-score phases transition to OFF", "[bop-core][pattern][off-transition]")
{
  bop_core::Params p;
  p.offsets = {1, 2, 3};
  p.roundmax = 4;
  bop_core::Core core{kBlocksPerPage, p};
  std::mt19937_64 rng{99};
  std::uniform_int_distribution<uint64_t> dist(0, uint64_t{1} << 40);
  for (std::size_t i = 0; i < p.roundmax * core.num_offsets(); ++i)
    step(core, dist(rng));
  REQUIRE(core.telemetry().off_transitions == 1);
  REQUIRE_FALSE(core.is_enabled());
}

TEST_CASE("synthetic pattern: RR collision replaces the earlier entry (direct-mapped)", "[bop-core][pattern][rr-collision]")
{
  bop_core::Core core{kBlocksPerPage};
  core.rr_insert(1);
  core.rr_insert(1 + 256);
  REQUIRE_FALSE(core.rr_lookup(1));
  REQUIRE(core.rr_lookup(1 + 256));
}

TEST_CASE("synthetic pattern: multiple BOP instances keep independent learning state", "[bop-core][pattern][isolation]")
{
  bop_core::Core sequential{kBlocksPerPage};
  bop_core::Core strided{kBlocksPerPage};

  feed_stream(sequential, 0, 1, 3 * 100 * sequential.num_offsets());
  feed_stream(strided, 0, 4, 3 * 100 * strided.num_offsets());

  REQUIRE(sequential.best_offset() == 1);
  REQUIRE(strided.best_offset() == 4);
}
