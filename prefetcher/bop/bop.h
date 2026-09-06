#ifndef BOP_H
#define BOP_H

#include <array>
#include <cstdint>
#include <cstddef>

#include "address.h"
#include "champsim.h"
#include "modules.h"

struct bop : public champsim::modules::prefetcher {
  constexpr static std::size_t NUM_OFFSETS = 52;
  constexpr static std::size_t RR_TABLE_SIZE = 256;

  constexpr static uint8_t SCOREMAX = 31;
  constexpr static uint32_t ROUNDMAX = 100;
  constexpr static uint8_t BADSCORE = 1;

  constexpr static int INITIAL_BEST_OFFSET = 1;

  constexpr static uint64_t PAGE_SIZE = 4096;
  constexpr static uint64_t BLOCK_SIZE = 64;
  constexpr static uint64_t LOG2_BLOCK_SIZE = 6;
  constexpr static uint64_t BLOCKS_PER_PAGE = PAGE_SIZE / BLOCK_SIZE;

  struct rr_entry {
    bool valid = false;
    uint16_t tag = 0;
  };

  struct score_entry {
    int offset = 0;
    uint8_t score = 0;
  };

  std::array<rr_entry, RR_TABLE_SIZE> rr_table{};
  std::array<score_entry, NUM_OFFSETS> scoreboard{};

  std::size_t current_offset_index = 0;
  uint32_t round_count = 0;
  uint32_t completed_learning_phases = 0;

  int best_offset = INITIAL_BEST_OFFSET;
  uint8_t best_score = 0;

public:
  using champsim::modules::prefetcher::prefetcher;

  void prefetcher_initialize();

  uint32_t prefetcher_cache_operate(champsim::address addr, champsim::address ip, uint8_t cache_hit, bool useful_prefetch,
                                    access_type type, uint32_t metadata_in);

  uint32_t prefetcher_cache_fill(champsim::address addr, long set, long way, uint8_t prefetch,
                                 champsim::address evicted_addr, uint32_t metadata_in);

  void prefetcher_cycle_operate();

private:
  void initialize_offsets();
  void reset_scores();
  void test_one_offset(uint64_t demand_line);
  void finish_learning_phase();

  bool prefetch_is_enabled() const;

  static uint64_t to_line(champsim::address addr)
  {
    return addr.to<uint64_t>() >> LOG2_BLOCK_SIZE;
  }

  static champsim::address line_to_addr(uint64_t line)
  {
    return champsim::address{line << LOG2_BLOCK_SIZE};
  }

  static bool same_page(uint64_t line_a, uint64_t line_b)
  {
    return (line_a / BLOCKS_PER_PAGE) == (line_b / BLOCKS_PER_PAGE);
  }

  static uint8_t sat_inc_5bit(uint8_t value)
  {
    return value < SCOREMAX ? static_cast<uint8_t>(value + 1) : SCOREMAX;
  }

  static std::size_t rr_index(uint64_t line)
  {
    return static_cast<std::size_t>(line) & (RR_TABLE_SIZE - 1);
  }

  static uint16_t rr_tag(uint64_t line)
  {
    return static_cast<uint16_t>((line >> 8) & 0xFFF);
  }

  bool rr_lookup(uint64_t line) const
  {
    const auto index = rr_index(line);
    const auto tag = rr_tag(line);
    return rr_table[index].valid && rr_table[index].tag == tag;
  }

  static uint32_t encode_rr_metadata(uint64_t base_line)
  {
    const uint32_t index = static_cast<uint32_t>(rr_index(base_line));
    const uint32_t tag = static_cast<uint32_t>(rr_tag(base_line));
    return (tag << 8) | index;
  }

  void rr_insert_encoded(uint32_t metadata)
  {
    const std::size_t index = metadata & 0xFF;
    const uint16_t tag = static_cast<uint16_t>((metadata >> 8) & 0xFFF);

    rr_table[index].valid = true;
    rr_table[index].tag = tag;
  }

  void rr_insert(uint64_t line)
  {
    const auto index = rr_index(line);
    rr_table[index].valid = true;
    rr_table[index].tag = rr_tag(line);
  }
};

#endif
