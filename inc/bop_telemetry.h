/*
 * Optional, opt-in phase-summary telemetry for bop_core::Core-based
 * prefetchers. Never called unless the adapter's telemetry flag is set
 * (see prefetcher/bop/bop.cc and prefetcher/bop_recovery/bop_recovery.cc),
 * so simulation behavior is identical whether or not this is used --
 * bop_core::Core's own counters are always maintained (cheap integer
 * increments) regardless of whether anything ever reads or prints them.
 *
 * Emits one line per completed learning phase, not per access, to a stream
 * (default stderr) or an appended CSV file if CHAMPSIM_BOP_TELEMETRY names
 * a path instead of just being set.
 */
#ifndef BOP_TELEMETRY_H
#define BOP_TELEMETRY_H

#include <cstdio>
#include <string>

#include "bop_core.h"

namespace bop_core {

inline void emit_phase_summary(const Core& core, const std::string& cache_name, std::FILE* out = stderr)
{
  const auto& t = core.telemetry();
  const char* reason = "none";
  switch (t.last_phase_end_reason) {
  case Telemetry::PhaseEndReason::SCOREMAX:
    reason = "SCOREMAX";
    break;
  case Telemetry::PhaseEndReason::ROUNDMAX:
    reason = "ROUNDMAX";
    break;
  case Telemetry::PhaseEndReason::NONE:
    break;
  }
  std::fprintf(out,
               "[BOP %s] phase=%llu offset=%d score=%u state=%s "
               "reason=%s on_tx=%llu off_tx=%llu rr_ins=%llu(fill=%llu,probe=%llu) "
               "rr_hit=%llu/%llu issued=%llu suppressed=%llu\n",
               cache_name.c_str(), static_cast<unsigned long long>(t.phases_completed), t.last_selected_offset,
               static_cast<unsigned>(t.last_best_score), core.is_enabled() ? "ON" : "OFF", reason,
               static_cast<unsigned long long>(t.on_transitions), static_cast<unsigned long long>(t.off_transitions),
               static_cast<unsigned long long>(t.rr_inserts), static_cast<unsigned long long>(t.rr_inserts_from_fill),
               static_cast<unsigned long long>(t.rr_inserts_from_recovery_probe), static_cast<unsigned long long>(t.rr_hits),
               static_cast<unsigned long long>(t.rr_lookups), static_cast<unsigned long long>(t.prefetch_decisions_on),
               static_cast<unsigned long long>(t.prefetch_decisions_off));
}

} // namespace bop_core

#endif
