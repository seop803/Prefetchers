#ifndef BOP_RECOVERY_H
#define BOP_RECOVERY_H

#include <cstdint>

#include "address.h"
#include "bop_core.h"
#include "champsim.h"
#include "modules.h"

// ChampSim adapter for bop_core::Core, in RecoveryMode::SAMPLED_DEMAND.
//
// Identical to prefetcher/bop/ (see that module's header for the shared
// design) except for one deliberate divergence from
// research/bop_design_spec.txt item 4 ("RR table write는 prefetch 완료
// (cache_fill) 시점에만 수행"): while BOP is OFF (best_score <= BADSCORE),
// every demand access also writes its own line into the RR table, not only
// prefetch fills. See research/bop_behavioral_contract.md, "OFF-state
// learning" section, for why plain `bop` can get permanently stuck OFF once
// its outstanding prefetches drain, and why this is one of three candidate
// fixes (the one implemented here; the other two -- periodic probe issue,
// bounded recovery phase -- were not chosen, see that section for the
// trade-off).
//
// This is a SEPARATE module from `bop` specifically so that `bop`'s
// existing meaning (and any results computed against it) is never silently
// redefined by this change. Do not combine bop_recovery's results with
// research/results/baseline_comparison.md or research/results/reproduced/
// runs of `bop` as if they were the same prefetcher.
struct bop_recovery : public champsim::modules::prefetcher {
  static constexpr uint64_t BLOCK_SIZE = 64;
  static constexpr uint64_t PAGE_SIZE = 4096;
  static constexpr uint64_t LOG2_BLOCK_SIZE = 6;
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

  static bop_core::Params recovery_params()
  {
    bop_core::Params p;
    p.recovery_mode = bop_core::RecoveryMode::SAMPLED_DEMAND;
    return p;
  }

  bop_core::Core core_{PAGE_SIZE / BLOCK_SIZE, recovery_params()};

  bool telemetry_enabled_ = false;
};

#endif
