"""Parse a single bin/champsim stdout log into per-cache metric records.

Handles both historical logs (pre-timeliness instrumentation: no
PREFETCH TIMELINESS line, no pf_late) and current logs, without ever
confusing the two -- a missing counter is recorded as `None` (missing),
never coerced to 0.
"""
import re

CACHE_NAMES = ('L1D', 'L2C', 'LLC', 'L1I', 'ITLB', 'DTLB', 'STLB')

_IPC_RE = re.compile(
    r'CPU (\d+) cumulative IPC: ([\d.]+) instructions: (\d+) cycles: (\d+)'
)
# e.g. "cpu0->cpu0_L2C LOAD         ACCESS:        617 HIT:        603 MISS:         14 MSHR_MERGE:          5"
# or   "cpu0->LLC LOAD         ACCESS:        562 HIT:          0 MISS:        562 MSHR_MERGE:          0"
_ACCESS_LINE_RE = re.compile(
    r'^(\S+)\s+(TOTAL|LOAD|RFO|PREFETCH|WRITE|TRANSLATION)\s+'
    r'ACCESS:\s*(\d+)\s+HIT:\s*(\d+)\s+MISS:\s*(\d+)\s+MSHR_MERGE:\s*(\d+)\s*$'
)
_REQ_LINE_RE = re.compile(
    r'^(\S+)\s+PREFETCH REQUESTED:\s*(\d+)\s+ISSUED:\s*(\d+)\s+USEFUL:\s*(\d+)\s+USELESS:\s*(\d+)\s*$'
)
_TIMELINESS_LINE_RE = re.compile(
    r'^(\S+)\s+PREFETCH TIMELINESS:\s*(?:-|[\d.]+)\s+'
    r'\(pf_timely=(\d+)\s*/\s*pf_useful=(\d+)\)\s*\[pf_late=(\d+)\]\s*$'
)
_DEMAND_MISS_LINE_RE = re.compile(
    r'^(\S+)\s+DEMAND MISS \(LOAD\+RFO\):\s*(\d+)\s*$'
)
_ROI_HEADER = 'Region of Interest Statistics'


class LogParseError(ValueError):
    pass


def cache_from_token(token):
    """Map a stats-line prefix token (e.g. 'cpu0->cpu0_L2C', 'cpu0->LLC') to
    one of CACHE_NAMES, or None if the token doesn't name a known cache
    (e.g. a DRAM-channel line)."""
    tail = token.rsplit('->', 1)[-1]
    tail = tail.rsplit('_', 1)[-1]
    return tail if tail in CACHE_NAMES else None


def parse_champsim_log(text, source_path=None):
    """Return {'ipc': {...}, 'caches': {cache_name: {...fields...}}}.

    Raises LogParseError on a clearly partial log (no ROI section), a log
    with more than one ROI section (duplicate/concatenated run output), or
    an internally inconsistent one (e.g. printed DEMAND MISS disagreeing
    with LOAD+RFO miss, a duplicated stat line for the same cache).
    """
    label = source_path or '<log>'
    roi_count = text.count(_ROI_HEADER)
    if roi_count == 0:
        raise LogParseError(f'{label}: no "{_ROI_HEADER}" section found (partial log)')
    if roi_count > 1:
        raise LogParseError(
            f'{label}: {roi_count} "{_ROI_HEADER}" sections found '
            '(duplicate ROI section / concatenated logs)'
        )

    ipc_match = _IPC_RE.search(text)
    if not ipc_match:
        raise LogParseError(f'{label}: no cumulative IPC line found (partial log)')
    ipc = {
        'cpu': int(ipc_match.group(1)),
        'ipc': float(ipc_match.group(2)),
        'instructions': int(ipc_match.group(3)),
        'cycles': int(ipc_match.group(4)),
    }

    caches = {}

    def cache_entry(name):
        return caches.setdefault(name, {
            'load_miss': None, 'rfo_miss': None, 'total_miss': None,
            'requested': None, 'issued': None, 'useful': None, 'useless': None,
            'late': None, 'printed_demand_miss': None,
            '_seen_access_kinds': set(),
        })

    for line in text.splitlines():
        m = _ACCESS_LINE_RE.match(line)
        if m:
            token, kind, access, hit, miss, mshr = m.groups()
            cache = cache_from_token(token)
            if cache is None:
                continue
            entry = cache_entry(cache)
            if kind in entry['_seen_access_kinds']:
                raise LogParseError(
                    f'{label}: duplicate {cache} {kind} access line '
                    '(duplicate ROI section?)'
                )
            entry['_seen_access_kinds'].add(kind)
            if kind == 'LOAD':
                entry['load_miss'] = int(miss)
            elif kind == 'RFO':
                entry['rfo_miss'] = int(miss)
            elif kind == 'TOTAL':
                entry['total_miss'] = int(miss)
            continue

        m = _REQ_LINE_RE.match(line)
        if m:
            token, requested, issued, useful, useless = m.groups()
            cache = cache_from_token(token)
            if cache is None:
                continue
            entry = cache_entry(cache)
            entry['requested'] = int(requested)
            entry['issued'] = int(issued)
            entry['useful'] = int(useful)
            entry['useless'] = int(useless)
            continue

        m = _TIMELINESS_LINE_RE.match(line)
        if m:
            token, timely, useful, late = m.groups()
            cache = cache_from_token(token)
            if cache is None:
                continue
            entry = cache_entry(cache)
            entry['late'] = int(late)
            continue

        m = _DEMAND_MISS_LINE_RE.match(line)
        if m:
            token, demand_miss = m.groups()
            cache = cache_from_token(token)
            if cache is None:
                continue
            entry = cache_entry(cache)
            entry['printed_demand_miss'] = int(demand_miss)
            continue

    for name, entry in caches.items():
        entry.pop('_seen_access_kinds', None)
        if entry['load_miss'] is not None and entry['rfo_miss'] is not None:
            computed = entry['load_miss'] + entry['rfo_miss']
            entry['demand_miss'] = computed
            if entry['printed_demand_miss'] is not None and entry['printed_demand_miss'] != computed:
                raise LogParseError(
                    f'{label}: {name} printed DEMAND MISS '
                    f'({entry["printed_demand_miss"]}) != LOAD+RFO miss ({computed}) -- '
                    'inconsistent/partial log'
                )
        else:
            entry['demand_miss'] = None

    return {'ipc': ipc, 'caches': caches}
