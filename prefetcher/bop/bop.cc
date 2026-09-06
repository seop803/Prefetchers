/*
 * Best-Offset Prefetcher (BOP) for ChampSim -- ChampSim adapter.
 *
 * The learning/state-machine logic lives in bop_core::Core (inc/bop_core.h),
 * which has no ChampSim dependency and is unit-tested directly (see
 * test/cpp/src/900-bop-core.cc). This file only translates ChampSim's
 * callback interface (addresses, access_type, MSHR pressure, cache-fill
 * metadata) into bop_core::Core's line-number-based events.
 *
 * This is the RecoveryMode::NONE variant: RR is written only from
 * prefetcher_cache_fill(), matching research/bop_design_spec.txt item 4
 * exactly. See research/bop_behavioral_contract.md for what "faithful to
 * the paper" vs. "faithful to the brief" means here, and why the
 * OFF-state-learning fix lives in prefetcher/bop_recovery/ instead of here.
 */
#include "bop.h"

#include <cstdlib>

#include "bop_telemetry.h"
#include "cache.h"

void bop::prefetcher_initialize()
{
  if (::BLOCK_SIZE != BLOCK_SIZE || ::PAGE_SIZE != PAGE_SIZE) {
    throw std::invalid_argument("bop requires 64-byte blocks and 4-KiB pages (see "
                                 "research/bop_behavioral_contract.md, 'Page and offset policy')");
  }

  core_ = bop_core::Core{PAGE_SIZE / BLOCK_SIZE};
  telemetry_enabled_ = (std::getenv("CHAMPSIM_BOP_TELEMETRY") != nullptr);
}

uint32_t bop::prefetcher_cache_operate(champsim::address addr, champsim::address ip, uint8_t cache_hit, bool useful_prefetch, access_type type,
                                       uint32_t metadata_in)
{
  (void)ip;
  (void)cache_hit;
  (void)useful_prefetch;

  if (type != access_type::LOAD && type != access_type::RFO)
    return metadata_in;

  const uint64_t demand_line = to_line(addr);
  const auto phases_before = core_.telemetry().phases_completed;
  const auto decision = core_.on_demand_access(demand_line);

  if (decision.issue) {
    const champsim::address pf_addr = line_to_addr(decision.pf_line);
    const bool fill_this_level = intern_->get_mshr_occupancy_ratio() < MSHR_LIGHT_LOAD_THRESHOLD;
    const uint32_t pf_metadata = core_.encode_rr_metadata(demand_line);

    // prefetch_line()'s return value (accepted vs. PQ-full rejection) is not
    // fed back into the RR table or scoreboard -- see the behavioral
    // contract's "prefetch request가 거부됐을 때 RR feedback" row. This adapter
    // does not change that; it only makes the gap visible via telemetry.
    prefetch_line(pf_addr, fill_this_level, pf_metadata);
  }

  if (telemetry_enabled_ && core_.telemetry().phases_completed != phases_before)
    bop_core::emit_phase_summary(core_, intern_->NAME);

  return metadata_in;
}

uint32_t bop::prefetcher_cache_fill(champsim::address addr, long set, long way, uint8_t prefetch, champsim::address evicted_addr, uint32_t metadata_in)
{
  (void)addr;
  (void)set;
  (void)way;
  (void)evicted_addr;

  // `prefetch` reflects the *final* type of the MSHR entry that produced
  // this fill. A demand access that merged into this instance's in-flight
  // prefetch changes that entry's type to the demand's (see
  // src/cache.cc:CACHE::mshr_type::merge and the behavioral contract's "fill
  // destination" / "RR completion feedback" rows), so `prefetch` reads false
  // for that case even though `metadata_in` still carries this prefetch's
  // original RR-encoded address. That request's RR-learning opportunity is
  // lost under RecoveryMode::NONE; bop_recovery's demand-driven RR write is
  // one way to recapture some of it, at the cost of diverging from brief
  // item 4.
  if (prefetch)
    core_.on_prefetch_fill(metadata_in);

  return metadata_in;
}
