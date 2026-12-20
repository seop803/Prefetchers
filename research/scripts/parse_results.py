#!/usr/bin/env python3
"""Parse champsim stdout logs (historical and/or reproduced) into CSV/JSON.

See research/methodology.md ("Automation" / "Result schema") for the full
CSV/JSON column reference and the provenance rules this enforces. Quick
reference:

    # parse everything this repo can find (historical raw/ + reproduced runs/)
    python3 research/scripts/parse_results.py \\
        --reproduced-root research/results/reproduced/final \\
        --out-csv research/results/reproduced/final/metrics.csv \\
        --out-json research/results/reproduced/final/metrics.json

Coverage is computed only within a provenance group (historical vs
reproduced are never mixed for a coverage baseline) and only when the
baseline and current run share trace hash, warmup/simulation instruction
counts, and a common (non-prefetcher) config hash. Otherwise coverage is
recorded as missing with an explicit reason -- see 'coverage_note'.
"""
import argparse
import csv
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from lib import champsim_log
from lib import historical
from lib import metrics as metricslib

CACHES_OF_INTEREST = ('L1D', 'L2C', 'LLC')
PARSER_VERSION = 1

CSV_FIELDS = [
    'provenance', 'prefetcher', 'prefetcher_verified', 'workload', 'cache',
    'source_log', 'retired_instructions', 'cycles', 'ipc',
    'load_miss', 'rfo_miss', 'demand_miss', 'demand_mpki',
    'requested', 'issued', 'filled', 'useful', 'useless', 'late',
    'accuracy', 'timeliness', 'issued_pki', 'useful_pki',
    'coverage', 'coverage_note',
    'trace_sha256', 'config_sha256', 'config_sha256_common', 'parse_error',
]


def build_reproduced_records(reproduced_root):
    """One record per (prefetcher, workload) success entry in a run manifest."""
    manifest_path = os.path.join(reproduced_root, 'manifest.json')
    if not os.path.isfile(manifest_path):
        return []
    with open(manifest_path, 'r', encoding='utf-8') as f:
        data = json.load(f)
    records = []
    repo_root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    for key, entry in data.get('runs', {}).items():
        log_path = os.path.join(repo_root, entry['stdout_path'])
        record = {
            'provenance': 'reproduced',
            'prefetcher': entry['prefetcher'],
            'prefetcher_verified': True,
            'workload': entry['workload'],
            'source_log': log_path,
            'run_status': entry.get('status'),
            'trace_sha256': (entry.get('trace') or {}).get('sha256'),
            'config_sha256': entry.get('config_sha256'),
            'config_sha256_common': entry.get('config_sha256_common'),
            'warmup_instructions': entry.get('warmup_instructions'),
            'simulation_instructions': entry.get('simulation_instructions'),
        }
        records.append(record)
    return records


def build_historical_records():
    records = []
    for h in historical.discover():
        records.append({
            'provenance': 'historical',
            'prefetcher': h['raw_directory'],
            'prefetcher_verified': False,
            'workload': h['workload'],
            'source_log': h['source_log'],
            'run_status': None,
            'trace_sha256': h['trace_sha256'],
            'config_sha256': None,
            'config_sha256_common': None,
            'warmup_instructions': None,
            'simulation_instructions': None,
        })
    return records


def parse_record(record):
    """Attach `parsed` (champsim_log result) or `parse_error` to a record in place."""
    if record.get('run_status') not in (None, 'success'):
        record['parse_error'] = f'run status is {record["run_status"]!r}, not success; not parsed'
        record['parsed'] = None
        return
    if not os.path.isfile(record['source_log']):
        record['parse_error'] = f'log file not found: {record["source_log"]}'
        record['parsed'] = None
        return
    with open(record['source_log'], 'r', errors='ignore') as f:
        text = f.read()
    try:
        record['parsed'] = champsim_log.parse_champsim_log(text, source_path=record['source_log'])
        record['parse_error'] = None
    except champsim_log.LogParseError as e:
        record['parsed'] = None
        record['parse_error'] = str(e)


def find_baseline(records_by_group, provenance, workload):
    for r in records_by_group.get((provenance, workload), []):
        if r['prefetcher'] == 'no' and r['parsed'] is not None:
            return r
    return None


def flatten(records):
    """Yield one row (dict) per (record, cache-of-interest)."""
    by_group = {}
    for r in records:
        by_group.setdefault((r['provenance'], r['workload']), []).append(r)

    rows = []
    for r in records:
        if r['parsed'] is None:
            for cache in CACHES_OF_INTEREST:
                rows.append({
                    'provenance': r['provenance'], 'prefetcher': r['prefetcher'],
                    'prefetcher_verified': r['prefetcher_verified'], 'workload': r['workload'],
                    'cache': cache, 'source_log': r['source_log'],
                    'parse_error': r['parse_error'],
                })
            continue

        ipc = r['parsed']['ipc']
        baseline = find_baseline(by_group, r['provenance'], r['workload'])

        for cache in CACHES_OF_INTEREST:
            c = r['parsed']['caches'].get(cache, {})
            demand_miss = c.get('demand_miss')
            row = {
                'provenance': r['provenance'],
                'prefetcher': r['prefetcher'],
                'prefetcher_verified': r['prefetcher_verified'],
                'workload': r['workload'],
                'cache': cache,
                'source_log': r['source_log'],
                'retired_instructions': ipc['instructions'],
                'cycles': ipc['cycles'],
                'ipc': ipc['ipc'],
                'load_miss': c.get('load_miss'),
                'rfo_miss': c.get('rfo_miss'),
                'demand_miss': demand_miss,
                'demand_mpki': metricslib.demand_mpki(demand_miss, ipc['instructions']),
                'requested': c.get('requested'),
                'issued': c.get('issued'),
                'filled': None,  # pf_fill exists in cache_stats.h but is not printed by any log format
                'useful': c.get('useful'),
                'useless': c.get('useless'),
                'late': c.get('late'),
                'accuracy': metricslib.accuracy(c.get('useful'), c.get('issued')),
                'timeliness': metricslib.timeliness(c.get('useful'), c.get('late')),
                'issued_pki': metricslib.issued_pki(c.get('issued'), ipc['instructions']),
                'useful_pki': metricslib.useful_pki(c.get('useful'), ipc['instructions']),
                'trace_sha256': r.get('trace_sha256'),
                'config_sha256': r.get('config_sha256'),
                'config_sha256_common': r.get('config_sha256_common'),
                'parse_error': None,
            }

            if baseline is None:
                row['coverage'] = None
                row['coverage_note'] = 'no "no"-prefetcher baseline available in this provenance group'
            elif r['prefetcher'] == 'no':
                row['coverage'] = None
                row['coverage_note'] = 'this is the baseline run'
            else:
                try:
                    metricslib.check_coverage_comparable(baseline, r)
                    baseline_dm = baseline['parsed']['caches'].get(cache, {}).get('demand_miss')
                    row['coverage'] = metricslib.coverage(baseline_dm, demand_miss)
                    row['coverage_note'] = None if row['coverage'] is not None else \
                        'baseline or current demand_miss missing/zero'
                except metricslib.CoverageComparabilityError as e:
                    row['coverage'] = None
                    row['coverage_note'] = f'not comparable: {e}'
            rows.append(row)
    return rows


def write_csv(rows, path):
    os.makedirs(os.path.dirname(path), exist_ok=True) if os.path.dirname(path) else None
    with open(path, 'w', newline='', encoding='utf-8') as f:
        w = csv.DictWriter(f, fieldnames=CSV_FIELDS, extrasaction='ignore')
        w.writeheader()
        for row in rows:
            w.writerow(row)


def write_json(rows, path):
    os.makedirs(os.path.dirname(path), exist_ok=True) if os.path.dirname(path) else None
    with open(path, 'w', encoding='utf-8') as f:
        json.dump({'parser_version': PARSER_VERSION, 'rows': rows}, f, indent=2, sort_keys=True)
        f.write('\n')


def parse_args(argv=None):
    p = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--reproduced-root', action='append', default=[],
                    help='A run-type output root (e.g. research/results/reproduced/final) '
                         'containing manifest.json and runs/. Repeatable.')
    p.add_argument('--include-historical', action='store_true', default=True,
                    help='Include research/results/raw/ logs (default: on).')
    p.add_argument('--no-historical', dest='include_historical', action='store_false')
    p.add_argument('--out-csv', default=None)
    p.add_argument('--out-json', default=None)
    return p.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)
    records = []
    if args.include_historical:
        records.extend(build_historical_records())
    for root in args.reproduced_root:
        records.extend(build_reproduced_records(root))

    for r in records:
        parse_record(r)

    rows = flatten(records)

    if args.out_csv:
        write_csv(rows, args.out_csv)
        print(f'wrote {len(rows)} rows to {args.out_csv}')
    if args.out_json:
        write_json(rows, args.out_json)
        print(f'wrote {len(rows)} rows to {args.out_json}')
    if not args.out_csv and not args.out_json:
        json.dump({'parser_version': PARSER_VERSION, 'rows': rows}, sys.stdout, indent=2, sort_keys=True)
        print()
    return 0


if __name__ == '__main__':
    sys.exit(main())
