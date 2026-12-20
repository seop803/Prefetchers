"""Discover historical (pre-automation) raw logs under research/results/raw/.

Historical logs are treated as frozen, unverifiable-provenance data: there is
no manifest, no preserved config.json, and the raw result-directory name
(e.g. 'spp_basic', 'ampm_basic') is NOT trusted as evidence of the current
L2 prefetcher module name (see research/scripts/README.md). We only recover
what the log itself proves: the workload (from its filename) and, best
effort, the trace path/hash (from the "CPU 0 runs <path>" line, if that path
still exists on disk).
"""
import glob
import os
import re

from . import hashutil

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
RAW_ROOT = os.path.join(REPO_ROOT, 'research', 'results', 'raw')

_RUNS_RE = re.compile(r'^CPU \d+ runs (\S+)\s*$', re.MULTILINE)
_WORKLOAD_RE = re.compile(r'(\d{3}\.[A-Za-z0-9_]+-\d+[A-Za-z]?)')


def _guess_workload(filename, text):
    m = _WORKLOAD_RE.search(text)
    if m:
        return m.group(1)
    m = _WORKLOAD_RE.search(filename)
    if m:
        return m.group(1)
    return os.path.splitext(filename)[0]


def discover():
    """Yield dicts: {'raw_directory', 'workload', 'source_log', 'trace_path',
    'trace_sha256', 'trace_size_bytes'} for every historical *.txt log.

    'raw_directory' is recorded as-is for traceability but is explicitly
    labeled unverified -- callers must not treat it as a module name.
    """
    if not os.path.isdir(RAW_ROOT):
        return
    for path in sorted(glob.glob(os.path.join(RAW_ROOT, '*', '*.txt'))):
        raw_directory = os.path.basename(os.path.dirname(path))
        with open(path, 'r', errors='ignore') as f:
            text = f.read()
        workload = _guess_workload(os.path.basename(path), text)
        trace_path = None
        m = _RUNS_RE.search(text)
        if m:
            trace_path = m.group(1)
        trace_sha256 = None
        trace_size = None
        if trace_path and os.path.isfile(trace_path):
            trace_sha256 = hashutil.sha256_file(trace_path)
            trace_size = os.path.getsize(trace_path)
        yield {
            'raw_directory': raw_directory,
            'workload': workload,
            'source_log': path,
            'trace_path': trace_path,
            'trace_sha256': trace_sha256,
            'trace_size_bytes': trace_size,
        }
