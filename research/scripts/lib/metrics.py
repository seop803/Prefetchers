"""Derived prefetch metrics from a parsed champsim_log record.

All definitions match research/methodology.md:

    demand_miss   = LOAD miss + RFO miss            (never TOTAL miss)
    demand_mpki   = demand_miss / retired_instructions * 1000
    accuracy      = useful / issued
    timeliness    = (useful - late) / useful
    coverage      = (baseline_demand_miss - current_demand_miss) / baseline_demand_miss
    issued_pki    = issued / retired_instructions * 1000
    useful_pki    = useful / retired_instructions * 1000

A value is `None` ("missing") whenever a required counter or a denominator
is absent or zero -- never silently coerced to 0.
"""


def _safe_ratio(numerator, denominator):
    if numerator is None or denominator is None:
        return None
    if denominator == 0:
        return None
    return numerator / denominator


def demand_mpki(demand_miss, retired_instructions):
    if demand_miss is None or not retired_instructions:
        return None
    return demand_miss / retired_instructions * 1000.0


def accuracy(useful, issued):
    return _safe_ratio(useful, issued)


def timeliness(useful, late):
    if useful is None or late is None:
        return None
    if useful == 0:
        return None
    return (useful - late) / useful


def issued_pki(issued, retired_instructions):
    return issued / retired_instructions * 1000.0 if issued is not None and retired_instructions else None


def useful_pki(useful, retired_instructions):
    return useful / retired_instructions * 1000.0 if useful is not None and retired_instructions else None


class CoverageComparabilityError(ValueError):
    """Raised when a baseline and a current run cannot be compared for coverage:
    different trace (by hash), different ROI/instruction-count conditions, or
    a different common (non-prefetcher) configuration."""


def coverage(baseline_demand_miss, current_demand_miss):
    """Raw formula only. Callers must call check_coverage_comparable() first --
    this function does not by itself know whether the two runs are comparable."""
    if baseline_demand_miss is None or current_demand_miss is None:
        return None
    if baseline_demand_miss == 0:
        return None
    return (baseline_demand_miss - current_demand_miss) / baseline_demand_miss


def check_coverage_comparable(baseline_run, current_run):
    """baseline_run / current_run: flat dicts with keys 'trace_sha256',
    'warmup_instructions', 'simulation_instructions', 'config_sha256_common'
    (the config with L2C.prefetcher normalized out, so only the intentional
    axis of variation differs).

    Raises CoverageComparabilityError with a specific reason on mismatch.
    Returns None on success.
    """
    b_hash = (baseline_run or {}).get('trace_sha256')
    c_hash = (current_run or {}).get('trace_sha256')
    if not b_hash or not c_hash:
        raise CoverageComparabilityError('missing trace SHA-256 on baseline or current run')
    if b_hash != c_hash:
        raise CoverageComparabilityError(
            f'trace hash mismatch: baseline={b_hash} current={c_hash}'
        )

    for field in ('warmup_instructions', 'simulation_instructions'):
        bv, cv = (baseline_run or {}).get(field), (current_run or {}).get(field)
        if bv is None or cv is None or bv != cv:
            raise CoverageComparabilityError(
                f'{field} differs (ROI condition mismatch): baseline={bv} current={cv}'
            )

    b_common = (baseline_run or {}).get('config_sha256_common')
    c_common = (current_run or {}).get('config_sha256_common')
    if not b_common or not c_common or b_common != c_common:
        raise CoverageComparabilityError(
            f'common (non-prefetcher) configuration differs: baseline={b_common} current={c_common}'
        )
    return None
