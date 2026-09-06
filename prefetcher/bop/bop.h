#ifndef BOP_H
#define BOP_H

#include <cstdint>

#include "address.h"
#include "bop_core.h"
#include "champsim.h"
#include "modules.h"

// ChampSim adapter for bop_core::Core, in RecoveryMode::NONE -- i.e. exactly
// the brief-faithful behavior this module has always had: the
// Recent-Requests (RR) table is written *only* from prefetcher_cache_fill(),
// never from a demand access. This is deliberately unchanged behavior (see
// research/bop_behavioral_contract.md and its "OFF-state learning" section):
// a version that also learns from demand accesses while OFF lives in
// prefetcher/bop_recovery/ as a distinct module, so this one's results are
// never silently redefined out from under anyone relying on them.
struct bop : public champsim::modules::prefetcher {
  static constexpr uint64_t BLOCK_SIZE = 64;
  static constexpr uint64_t PAGE_SIZE = 4096;
  static constexpr uint64_t LOG2_BLOCK_SIZE = 6;
  // See prefetcher_cache_operate(): a prefetch is requested with
  // fill_this_level=false (lower-level-only) once MSHR occupancy reaches
  // this fraction, matching the original implementation's threshold.
  static constexpr double MSHR_LIGHT_LOAD_THRESHOLD = 0.5;

  using champsim::modules::prefetcher::prefetcher;

  void prefetcher_initialize();

  uint32_t prefetcher_cache_operate(champsim::address addr, champsim::address ip, uint8_t cache_hit, bool useful_prefetch, access_type type,
                                     uint32_t metadata_in);

  uint32_t prefetcher_cache_fill(champsim::address addr, long set, long way, uint8_t prefetch, champsim::address evicted_addr, uint32_t metadata_in);

  const bop_core::Telemetry& telemetry() const { return core_.telemetry(); }

private:
  static uint64_t to_line(champsim::address addr) { return addr.to<uint64_t>() >> LOG2_BLOCK_SIZE; }
  static champsim::address line_to_addr(uint64_t line) { return champsim::address{line << LOG2_BLOCK_SIZE}; }

  bop_core::Core core_{PAGE_SIZE / BLOCK_SIZE};

  bool telemetry_enabled_ = false;
};

#endif
