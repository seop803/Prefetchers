/*
 * bop_recovery: BOP with a bounded OFF-state learning fix.
 * See bop_recovery.h for what differs from prefetcher/bop/ and why it is a
 * separate module. Shares its ChampSim-facing plumbing with bop/bop.cc
 * almost line-for-line -- the only behavioral difference is the core's
 * RecoveryMode, set in bop_recovery.h.
 */
#include "bop_recovery.h"

#include <cstdlib>

#include "bop_telemetry.h"
#include "cache.h"

void bop_recovery::prefetcher_initialize()
{
  if (::BLOCK_SIZE != BLOCK_SIZE || ::PAGE_SIZE != PAGE_SIZE) {
    throw std::invalid_argument("bop_recovery requires 64-byte blocks and 4-KiB pages (see "
                                 "research/bop_behavioral_contract.md, 'Page and offset policy')");
  }

  core_ = bop_core::Core{PAGE_SIZE / BLOCK_SIZE, recovery_params()};
  telemetry_enabled_ = (std::getenv("CHAMPSIM_BOP_TELEMETRY") != nullptr);
}

uint32_t bop_recovery::prefetcher_cache_operate(champsim::address addr, champsim::address ip, uint8_t cache_hit, bool useful_prefetch, access_type type,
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

    prefetch_line(pf_addr, fill_this_level, pf_metadata);
  }

  if (telemetry_enabled_ && core_.telemetry().phases_completed != phases_before)
    bop_core::emit_phase_summary(core_, intern_->NAME);

  return metadata_in;
}

uint32_t bop_recovery::prefetcher_cache_fill(champsim::address addr, long set, long way, uint8_t prefetch, champsim::address evicted_addr,
                                             uint32_t metadata_in)
{
  (void)addr;
  (void)set;
  (void)way;
  (void)evicted_addr;

  if (prefetch)
    core_.on_prefetch_fill(metadata_in);

  return metadata_in;
}
