/*
 * bop_core: the Best-Offset-Prefetcher learning/state machine, decoupled
 * from ChampSim so it can be driven by a deterministic unit test without a
 * full simulation.
 *
 * This header is intentionally free of any ChampSim type (CACHE,
 * champsim::address, access_type, ...): it only ever sees plain line
 * numbers (address >> log2(block_size)). The ChampSim-facing adapters live
 * in prefetcher/bop/ (legacy, fill-only RR write) and
 * prefetcher/bop_recovery/ (adds a bounded demand-driven RR write while
 * OFF) -- see research/bop_behavioral_contract.md for why these are two
 * separate modules rather than one that silently changed meaning.
 *
 * Behavioral contract: research/bop_behavioral_contract.md. Design brief:
 * research/bop_design_spec.txt.
 */
#ifndef BOP_CORE_H
#define BOP_CORE_H

#include <array>
#include <cstddef>
#include <cstdint>
#include <limits>
#include <stdexcept>
#include <vector>

namespace bop_core {

enum class RecoveryMode {
  NONE,           // brief-faithful: RR is written only on prefetch fill (bop)
  SAMPLED_DEMAND, // also writes RR from demand accesses while OFF (bop_recovery)
};

struct Params {
  std::vector<int> offsets = {1,   2,   3,   4,   5,   6,   8,   9,   10,  12,  15,  16,  18,
                               20,  24,  25,  27,  30,  32,  36,  40,  45,  48,  50,  54,  60,
                               64,  75,  80,  81,  90,  96,  100, 108, 120, 125, 128, 135, 144,
                               150, 160, 162, 180, 192, 200, 216, 225, 240, 243, 250, 256, 270};
  std::size_t rr_table_size = 256;  // must be a power of two (direct-mapped index mask)
  unsigned rr_tag_bits = 12;
  uint8_t scoremax = 31;            // 5-bit saturating score: 0..31
  uint32_t roundmax = 100;
  uint8_t badscore = 1;
  int initial_offset = 1;
  RecoveryMode recovery_mode = RecoveryMode::NONE;
};

struct Telemetry {
  uint64_t phases_completed = 0;
  uint64_t phases_ended_by_scoremax = 0;
  uint64_t phases_ended_by_roundmax = 0;
  uint64_t on_transitions = 0;
  uint64_t off_transitions = 0;
  uint64_t rr_lookups = 0;
  uint64_t rr_hits = 0;
  uint64_t rr_inserts = 0;
  uint64_t rr_inserts_from_fill = 0;
  uint64_t rr_inserts_from_recovery_probe = 0;
  uint64_t learning_page_boundary_skips = 0;   // candidate excluded from scoring: crosses a page
  uint64_t issue_page_boundary_rejections = 0; // would-be prefetch suppressed: crosses a page
  uint64_t issue_overflow_rejections = 0;      // would-be prefetch suppressed: address overflow
  uint64_t demand_accesses = 0;
  uint64_t prefetch_decisions_on = 0;  // on_demand_access() returned issue=true
  uint64_t prefetch_decisions_off = 0; // suppressed because BOP is OFF
  int last_selected_offset = 0;
  uint8_t last_best_score = 0;

  enum class PhaseEndReason { NONE, SCOREMAX, ROUNDMAX };
  PhaseEndReason last_phase_end_reason = PhaseEndReason::NONE;
};

class Core {
public:
  struct Decision {
    bool issue = false;
    uint64_t pf_line = 0;
  };

  explicit Core(uint64_t blocks_per_page, Params params = {}) : params_(std::move(params)), blocks_per_page_(blocks_per_page)
  {
    if (blocks_per_page_ == 0)
      throw std::invalid_argument("bop_core::Core: blocks_per_page must be nonzero (page_size must be >= block_size)");
    if (params_.offsets.empty())
      throw std::invalid_argument("bop_core::Core: offsets list must not be empty");
    if (params_.rr_table_size == 0 || (params_.rr_table_size & (params_.rr_table_size - 1)) != 0)
      throw std::invalid_argument("bop_core::Core: rr_table_size must be a power of two");
    if (params_.rr_tag_bits == 0 || params_.rr_tag_bits > 32)
      throw std::invalid_argument("bop_core::Core: rr_tag_bits must be in [1, 32]");

    rr_index_bits_ = 0;
    while ((std::size_t{1} << rr_index_bits_) < params_.rr_table_size)
      ++rr_index_bits_;

    rr_table_.assign(params_.rr_table_size, RrEntry{});
    scoreboard_.assign(params_.offsets.size(), ScoreEntry{});
    for (std::size_t i = 0; i < params_.offsets.size(); ++i)
      scoreboard_[i].offset = params_.offsets[i];

    best_offset_ = params_.initial_offset;
    best_score_ = 0;
  }

  // ---- introspection (used by tests/telemetry; no side effects) ----
  const Params& params() const { return params_; }
  std::size_t num_offsets() const { return scoreboard_.size(); }
  std::size_t current_offset_index() const { return current_offset_index_; }
  uint32_t round_count() const { return round_count_; }
  uint32_t completed_learning_phases() const { return completed_learning_phases_; }
  int best_offset() const { return best_offset_; }
  uint8_t best_score() const { return best_score_; }
  int offset_at(std::size_t i) const { return scoreboard_.at(i).offset; }
  uint8_t score_at(std::size_t i) const { return scoreboard_.at(i).score; }
  const Telemetry& telemetry() const { return telemetry_; }

  bool is_enabled() const
  {
    const bool cold_start_phase = (completed_learning_phases_ == 0);
    return best_offset_ != 0 && (cold_start_phase || best_score_ > params_.badscore);
  }

  static bool same_page(uint64_t line_a, uint64_t line_b, uint64_t blocks_per_page)
  {
    return (line_a / blocks_per_page) == (line_b / blocks_per_page);
  }

  bool same_page(uint64_t line_a, uint64_t line_b) const { return same_page(line_a, line_b, blocks_per_page_); }

  // ---- RR table ----
  std::size_t rr_index(uint64_t line) const { return static_cast<std::size_t>(line) & (params_.rr_table_size - 1); }

  uint32_t rr_tag(uint64_t line) const
  {
    const uint32_t mask = (params_.rr_tag_bits >= 32) ? 0xFFFFFFFFu : ((1u << params_.rr_tag_bits) - 1u);
    return static_cast<uint32_t>((line >> rr_index_bits_) & mask);
  }

  bool rr_lookup(uint64_t line) const
  {
    telemetry_.rr_lookups++;
    const auto index = rr_index(line);
    const auto tag = rr_tag(line);
    const bool hit = rr_table_[index].valid && rr_table_[index].tag == tag;
    if (hit)
      telemetry_.rr_hits++;
    return hit;
  }

  void rr_insert(uint64_t line)
  {
    const auto index = rr_index(line);
    rr_table_[index].valid = true;
    rr_table_[index].tag = rr_tag(line);
    telemetry_.rr_inserts++;
  }

  uint32_t encode_rr_metadata(uint64_t base_line) const
  {
    const uint32_t index = static_cast<uint32_t>(rr_index(base_line));
    const uint32_t tag = rr_tag(base_line);
    return (tag << rr_index_bits_) | index;
  }

  // Event: a fill completed for a request this instance previously issued as
  // a prefetch (the adapter decides *whether* this fill qualifies -- see the
  // behavioral contract's notes on merged demand/prefetch MSHR entries).
  void on_prefetch_fill(uint32_t metadata)
  {
    const uint32_t tag_mask = (params_.rr_tag_bits >= 32) ? 0xFFFFFFFFu : ((1u << params_.rr_tag_bits) - 1u);
    const std::size_t index = metadata & (params_.rr_table_size - 1);
    const uint32_t tag = (metadata >> rr_index_bits_) & tag_mask;
    rr_table_[index].valid = true;
    rr_table_[index].tag = tag;
    telemetry_.rr_inserts++;
    telemetry_.rr_inserts_from_fill++;
  }

  // ---- learning ----

  // Event: a demand (LOAD/RFO) access at `demand_line`. Drives exactly one
  // round-robin learning step, then returns the prefetch decision (if any).
  Decision on_demand_access(uint64_t demand_line)
  {
    telemetry_.demand_accesses++;

    if (params_.recovery_mode == RecoveryMode::SAMPLED_DEMAND && !is_enabled()) {
      rr_insert(demand_line);
      telemetry_.rr_inserts_from_recovery_probe++;
    }

    test_one_offset(demand_line);

    Decision decision;
    if (is_enabled()) {
      const uint64_t offset = static_cast<uint64_t>(best_offset_);
      if (demand_line > std::numeric_limits<uint64_t>::max() - offset) {
        telemetry_.issue_overflow_rejections++;
      } else {
        const uint64_t pf_line = demand_line + offset;
        if (same_page(demand_line, pf_line)) {
          decision.issue = true;
          decision.pf_line = pf_line;
          telemetry_.prefetch_decisions_on++;
        } else {
          telemetry_.issue_page_boundary_rejections++;
          telemetry_.prefetch_decisions_off++;
        }
      }
    } else {
      telemetry_.prefetch_decisions_off++;
    }
    return decision;
  }

private:
  struct RrEntry {
    bool valid = false;
    uint32_t tag = 0;
  };
  struct ScoreEntry {
    int offset = 0;
    uint8_t score = 0;
  };

  void test_one_offset(uint64_t demand_line)
  {
    auto& candidate = scoreboard_[current_offset_index_];
    const auto offset = static_cast<uint64_t>(candidate.offset);

    if (demand_line >= offset) {
      const uint64_t previous_line = demand_line - offset;
      if (same_page(demand_line, previous_line)) {
        if (rr_lookup(previous_line))
          candidate.score = sat_inc(candidate.score, params_.scoremax);
      } else {
        telemetry_.learning_page_boundary_skips++;
      }
    }

    if (candidate.score >= params_.scoremax) {
      telemetry_.phases_ended_by_scoremax++;
      telemetry_.last_phase_end_reason = Telemetry::PhaseEndReason::SCOREMAX;
      finish_learning_phase();
      return;
    }

    ++current_offset_index_;
    if (current_offset_index_ >= scoreboard_.size()) {
      current_offset_index_ = 0;
      ++round_count_;
    }

    if (round_count_ >= params_.roundmax) {
      telemetry_.phases_ended_by_roundmax++;
      telemetry_.last_phase_end_reason = Telemetry::PhaseEndReason::ROUNDMAX;
      finish_learning_phase();
    }
  }

  void finish_learning_phase()
  {
    int selected_offset = scoreboard_[0].offset;
    uint8_t selected_score = scoreboard_[0].score;
    for (const auto& entry : scoreboard_) {
      if (entry.score > selected_score || (entry.score == selected_score && entry.offset < selected_offset)) {
        selected_offset = entry.offset;
        selected_score = entry.score;
      }
    }

    const bool was_on = is_enabled();

    best_score_ = selected_score;
    best_offset_ = (selected_score > params_.badscore) ? selected_offset : params_.initial_offset;

    ++completed_learning_phases_;
    telemetry_.phases_completed++;
    telemetry_.last_selected_offset = selected_offset;
    telemetry_.last_best_score = selected_score;

    const bool now_on = is_enabled();
    if (was_on && !now_on)
      telemetry_.off_transitions++;
    else if (!was_on && now_on)
      telemetry_.on_transitions++;

    for (auto& entry : scoreboard_)
      entry.score = 0;
    current_offset_index_ = 0;
    round_count_ = 0;
  }

  static uint8_t sat_inc(uint8_t value, uint8_t max) { return static_cast<uint8_t>(value < max ? value + 1 : max); }

  Params params_;
  uint64_t blocks_per_page_;
  unsigned rr_index_bits_ = 0;

  std::vector<RrEntry> rr_table_;
  std::vector<ScoreEntry> scoreboard_;

  std::size_t current_offset_index_ = 0;
  uint32_t round_count_ = 0;
  uint32_t completed_learning_phases_ = 0;

  int best_offset_;
  uint8_t best_score_;

  mutable Telemetry telemetry_;
};

} // namespace bop_core

#endif
