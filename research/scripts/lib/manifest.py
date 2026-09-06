"""Per-run manifest: schema, atomic writes, and status bookkeeping.

One manifest JSON file is written next to each run's stdout/stderr, and every
run's manifest is also indexed into a single <output-root>/manifest.json
(or <output-root>/smoke_manifest.json for --smoke runs) so `--resume` can
decide what still needs to happen without re-parsing every log.
"""
import datetime
import json
import os
import tempfile

SCHEMA_VERSION = 1
PARSER_VERSION = 1

STATUSES = ('pending', 'running', 'success', 'failed', 'interrupted')


def now_iso():
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def atomic_write_json(path, data):
    """Write JSON atomically so a crash mid-write never leaves a corrupt file."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(dir=os.path.dirname(path), prefix='.manifest-', suffix='.tmp')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            json.dump(data, f, indent=2, sort_keys=True)
            f.write('\n')
        os.replace(tmp_path, path)
    except BaseException:
        try:
            os.remove(tmp_path)
        except OSError:
            pass
        raise


def read_manifest(path):
    if not os.path.isfile(path):
        return None
    with open(path, 'r', encoding='utf-8') as f:
        return json.load(f)


def new_entry(**fields):
    entry = {
        'schema_version': SCHEMA_VERSION,
        'status': 'pending',
        'start_time': None,
        'end_time': None,
        'elapsed_seconds': None,
        'exit_code': None,
        'parser_version': PARSER_VERSION,
    }
    entry.update(fields)
    return entry


class RunIndex:
    """The single manifest.json / smoke_manifest.json index for a run tree.

    Keyed by (prefetcher, workload) -> entry dict. Every mutation is flushed
    to disk immediately (atomically) so an interrupted process leaves a
    correct on-disk state rather than an in-memory-only one.
    """

    def __init__(self, path, run_type):
        self.path = path
        self.run_type = run_type
        data = read_manifest(path)
        if data is None:
            data = {'schema_version': SCHEMA_VERSION, 'run_type': run_type, 'runs': {}}
        self.data = data

    @staticmethod
    def _key(prefetcher, workload):
        return f'{prefetcher}::{workload}'

    def get(self, prefetcher, workload):
        return self.data['runs'].get(self._key(prefetcher, workload))

    def set(self, prefetcher, workload, entry):
        self.data['runs'][self._key(prefetcher, workload)] = entry
        self.flush()

    def flush(self):
        atomic_write_json(self.path, self.data)

    def mark_running(self, prefetcher, workload, entry):
        entry['status'] = 'running'
        entry['start_time'] = now_iso()
        entry['end_time'] = None
        self.set(prefetcher, workload, entry)

    def mark_done(self, prefetcher, workload, entry, status, exit_code, elapsed_seconds):
        entry['status'] = status
        entry['exit_code'] = exit_code
        entry['end_time'] = now_iso()
        entry['elapsed_seconds'] = elapsed_seconds
        self.set(prefetcher, workload, entry)

    def sweep_stale_running(self):
        """On startup, any entry left 'running' from a prior process (killed
        without a chance to clean up, e.g. SIGKILL) is downgraded to
        'interrupted' rather than being mistaken for a live run."""
        changed = False
        for entry in self.data['runs'].values():
            if entry.get('status') == 'running':
                entry['status'] = 'interrupted'
                changed = True
        if changed:
            self.flush()
