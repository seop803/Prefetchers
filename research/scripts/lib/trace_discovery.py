"""Locate and fingerprint ChampSim traces.

Trace root resolution order (first that yields an existing directory wins):
  1. an explicit --trace-root argument
  2. the CHAMPSIM_TRACE_ROOT environment variable
  3. a path recovered from an existing historical raw log
     (research/results/raw/**/*.txt, "CPU 0 runs <path>" line)
  4. a project-local trace directory (research/traces/, traces/)

Traces are never downloaded or committed here -- only located and hashed.
"""
import glob
import os
import re

from . import hashutil

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
RAW_LOG_GLOB = os.path.join(REPO_ROOT, 'research', 'results', 'raw', '*', '*.txt')
PROJECT_LOCAL_CANDIDATES = [
    os.path.join(REPO_ROOT, 'research', 'traces'),
    os.path.join(REPO_ROOT, 'traces'),
]

TRACE_EXTENSIONS = ('.champsimtrace.xz', '.champsimtrace.gz', '.champsimtrace')

RUNS_LINE_RE = re.compile(r'^CPU \d+ runs (\S+)\s*$', re.MULTILINE)


class TraceDiscoveryError(ValueError):
    pass


def _historical_trace_dirs():
    """Directories seen in 'CPU N runs <path>' lines of historical raw logs."""
    dirs = set()
    for path in glob.glob(RAW_LOG_GLOB):
        try:
            with open(path, 'r', errors='ignore') as f:
                text = f.read()
        except OSError:
            continue
        for m in RUNS_LINE_RE.finditer(text):
            dirs.add(os.path.dirname(m.group(1)))
    return dirs


def resolve_trace_root(explicit=None, env=None):
    """Return (trace_root, source) where source explains which rule matched."""
    if explicit:
        if os.path.isdir(explicit):
            return explicit, 'explicit --trace-root'
        raise TraceDiscoveryError(f'--trace-root does not exist: {explicit}')

    env_root = env if env is not None else os.environ.get('CHAMPSIM_TRACE_ROOT')
    if env_root:
        if os.path.isdir(env_root):
            return env_root, 'CHAMPSIM_TRACE_ROOT'
        raise TraceDiscoveryError(f'CHAMPSIM_TRACE_ROOT does not exist: {env_root}')

    for d in sorted(_historical_trace_dirs()):
        if os.path.isdir(d):
            return d, 'historical raw log path'

    for d in PROJECT_LOCAL_CANDIDATES:
        if os.path.isdir(d):
            return d, 'project-local trace directory'

    raise TraceDiscoveryError(
        'no trace root found: pass --trace-root, set CHAMPSIM_TRACE_ROOT, or '
        'place traces under research/traces/'
    )


def find_trace(trace_root, workload_name):
    """Find the trace file for a logical workload name (e.g. '410.bwaves-945B').

    Matches any file starting with the workload name and ending in a known
    trace extension, so the compression extension is not hardcoded here.
    """
    for ext in TRACE_EXTENSIONS:
        candidate = os.path.join(trace_root, workload_name + ext)
        if os.path.isfile(candidate):
            return candidate
    # Fall back to a glob in case of an unexpected but plausible extension.
    matches = sorted(glob.glob(os.path.join(trace_root, workload_name + '.champsimtrace*')))
    if matches:
        return matches[0]
    return None


def trace_provenance(trace_path, workload_name):
    if not os.path.isfile(trace_path):
        raise TraceDiscoveryError(f'trace file not found: {trace_path}')
    size = os.path.getsize(trace_path)
    digest = hashutil.sha256_file(trace_path)
    _, ext = os.path.splitext(trace_path)
    return {
        'workload': workload_name,
        'trace_path': os.path.abspath(trace_path),
        'size_bytes': size,
        'sha256': digest,
        'compression_ext': ext.lstrip('.') or None,
    }
