/*
 * Best-Offset Prefetcher (BOP) for ChampSim.
 * Implements Michaud, "Best-Offset Hardware Prefetching" (HPCA 2016).
 * Written by seop803 as part of the runtime-aware prefetching research project.
 * See /research/results/baseline_comparison.md for evaluation results and
 * /research/paper_reviews.md for design notes on BOP's timeliness-driven
 * offset scoring.
 */
#include "bop.h"

#include <algorithm>
#include <array>
#include <cstdint>

#include "cache.h"

void bop::prefetcher_initialize()
{
  initialize_offsets();
  reset_scores();

  current_offset_index = 0;
  round_count = 0;
  completed_learning_phases = 0;

  best_offset = INITIAL_BEST_OFFSET;
  best_score = 0;

  for (auto& entry : rr_table)
    entry = {};
}

void bop::initialize_offsets()
{
  static constexpr std::array<int, NUM_OFFSETS> OFFSETS = {
      1,   2,   3,   4,   5,   6,   8,   9,   10,  12,  15,  16,  18,
      20,  24,  25,  27,  30,  32,  36,  40,  45,  48,  50,  54,  60,
      64,  75,  80,  81,  90,  96,  100, 108, 120, 125, 128, 135, 144,
      150, 160, 162, 180, 192, 200, 216, 225, 240, 243, 250, 256, 270};

  for (std::size_t i = 0; i < NUM_OFFSETS; ++i) {
    scoreboard[i].offset = OFFSETS[i];
    scoreboard[i].score = 0;
  }
}

void bop::reset_scores()
{
  for (auto& entry : scoreboard)
    entry.score = 0;
}

bool bop::prefetch_is_enabled() const
{
  /*
   * Deadlock prevention:
   *
   * If RR table is written only on prefetch fill, and best_score starts at 0,
   * then BADSCORE gating can block all initial prefetches forever.
   *
   * Therefore, during the first learning phase, allow cold-start prefetching
   * with INITIAL_BEST_OFFSET. After that, use normal BADSCORE gating.
   */
  const bool cold_start_phase = (completed_learning_phases == 0);
  return best_offset != 0 && (cold_start_phase || best_score > BADSCORE);
}

void bop::test_one_offset(uint64_t demand_line)
{
  auto& candidate = scoreboard[current_offset_index];
  const int offset = candidate.offset;

  if (demand_line >= static_cast<uint64_t>(offset)) {
    const uint64_t previous_line = demand_line - static_cast<uint64_t>(offset);

    if (same_page(demand_line, previous_line) && rr_lookup(previous_line))
      candidate.score = sat_inc_5bit(candidate.score);
  }

  if (candidate.score >= SCOREMAX) {
    finish_learning_phase();
    return;
  }

  ++current_offset_index;

  if (current_offset_index >= NUM_OFFSETS) {
    current_offset_index = 0;
    ++round_count;
  }

  if (round_count >= ROUNDMAX)
    finish_learning_phase();
}

void bop::finish_learning_phase()
{
  int selected_offset = scoreboard[0].offset;
  uint8_t selected_score = scoreboard[0].score;

  for (const auto& entry : scoreboard) {
    if (entry.score > selected_score || (entry.score == selected_score && entry.offset < selected_offset)) {
      selected_offset = entry.offset;
      selected_score = entry.score;
    }
  }

  best_score = selected_score;

  if (selected_score > BADSCORE)
    best_offset = selected_offset;
  else
    best_offset = INITIAL_BEST_OFFSET;

  ++completed_learning_phases;

  reset_scores();
  current_offset_index = 0;
  round_count = 0;
}

uint32_t bop::prefetcher_cache_operate(champsim::address addr, champsim::address ip, uint8_t cache_hit, bool useful_prefetch,
                                       access_type type, uint32_t metadata_in)
{
  if (type != access_type::LOAD && type != access_type::RFO)
    return metadata_in;

  const uint64_t demand_line = to_line(addr);

  // Learning always continues, even when prefetch is OFF.
  test_one_offset(demand_line);

  if (prefetch_is_enabled()) {
    const uint64_t pf_line = demand_line + static_cast<uint64_t>(best_offset);

    if (same_page(demand_line, pf_line)) {
      const champsim::address pf_addr = line_to_addr(pf_line);
      const bool mshr_under_light_load = intern_->get_mshr_occupancy_ratio() < 0.5;

      uint32_t pf_metadata = encode_rr_metadata(demand_line);

      prefetch_line(pf_addr, mshr_under_light_load, pf_metadata);
    }
  }

  (void)ip;
  (void)cache_hit;
  (void)useful_prefetch;

  return metadata_in;
}

uint32_t bop::prefetcher_cache_fill(champsim::address addr, long set, long way, uint8_t prefetch,
                                    champsim::address evicted_addr, uint32_t metadata_in)
{
  if (prefetch)
    rr_insert_encoded(metadata_in);

  (void)addr;
  (void)set;
  (void)way;
  (void)evicted_addr;

  return metadata_in;
}

void bop::prefetcher_cycle_operate()
{
  static bool once = false;
  if (!once) {
    std::fprintf(stderr, "[BOP] prefetcher_cycle_operate called\n");
    once = true;
  }
}