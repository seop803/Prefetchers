import unittest

import conftest_path  # noqa: F401
import parse_results
from lib import champsim_log


def parsed(demand_miss, instructions=1_000_000, useful=10, issued=20, late=2):
    load = demand_miss // 2
    rfo = demand_miss - load
    return {
        'ipc': {'cpu': 0, 'ipc': 1.0, 'instructions': instructions, 'cycles': instructions},
        'caches': {
            'L2C': {'load_miss': load, 'rfo_miss': rfo, 'demand_miss': demand_miss,
                    'requested': issued, 'issued': issued, 'useful': useful,
                    'useless': issued - useful, 'late': late},
            'L1D': {'load_miss': 0, 'rfo_miss': 0, 'demand_miss': 0,
                    'requested': 0, 'issued': 0, 'useful': 0, 'useless': 0, 'late': 0},
            'LLC': {'load_miss': 0, 'rfo_miss': 0, 'demand_miss': 0,
                    'requested': 0, 'issued': 0, 'useful': 0, 'useless': 0, 'late': 0},
        },
    }


def record(prefetcher, provenance, workload='w', demand_miss=100, trace_sha='t1', common='c1',
           warmup=50_000_000, sim=200_000_000, verified=True):
    return {
        'provenance': provenance, 'prefetcher': prefetcher, 'prefetcher_verified': verified,
        'workload': workload, 'source_log': f'<{prefetcher}>', 'run_status': 'success',
        'trace_sha256': trace_sha, 'config_sha256': f'cfg-{prefetcher}',
        'config_sha256_common': common, 'warmup_instructions': warmup,
        'simulation_instructions': sim, 'parsed': parsed(demand_miss), 'parse_error': None,
    }


class FlattenCoverageTests(unittest.TestCase):
    def test_coverage_computed_for_comparable_reproduced_runs(self):
        baseline = record('no', 'reproduced', demand_miss=200)
        current = record('bop', 'reproduced', demand_miss=100)
        rows = parse_results.flatten([baseline, current])
        row = next(r for r in rows if r['prefetcher'] == 'bop' and r['cache'] == 'L2C')
        self.assertAlmostEqual(row['coverage'], 0.5)
        self.assertIsNone(row['coverage_note'])

    def test_coverage_rejected_on_trace_hash_mismatch(self):
        baseline = record('no', 'reproduced', demand_miss=200, trace_sha='tA')
        current = record('bop', 'reproduced', demand_miss=100, trace_sha='tB')
        rows = parse_results.flatten([baseline, current])
        row = next(r for r in rows if r['prefetcher'] == 'bop' and r['cache'] == 'L2C')
        self.assertIsNone(row['coverage'])
        self.assertIn('not comparable', row['coverage_note'])
        self.assertIn('trace hash', row['coverage_note'])

    def test_coverage_rejected_on_roi_mismatch(self):
        baseline = record('no', 'reproduced', demand_miss=200, sim=200_000_000)
        current = record('bop', 'reproduced', demand_miss=100, sim=1_000_000)
        rows = parse_results.flatten([baseline, current])
        row = next(r for r in rows if r['prefetcher'] == 'bop' and r['cache'] == 'L2C')
        self.assertIsNone(row['coverage'])
        self.assertIn('ROI condition', row['coverage_note'])

    def test_coverage_rejected_on_config_mismatch(self):
        baseline = record('no', 'reproduced', demand_miss=200, common='c1')
        current = record('bop', 'reproduced', demand_miss=100, common='c2')
        rows = parse_results.flatten([baseline, current])
        row = next(r for r in rows if r['prefetcher'] == 'bop' and r['cache'] == 'L2C')
        self.assertIsNone(row['coverage'])
        self.assertIn('configuration differs', row['coverage_note'])

    def test_historical_and_reproduced_baselines_never_mixed(self):
        # A historical 'no' baseline must never be used to compute coverage
        # for a reproduced 'bop' run, even if their raw numbers would divide
        # cleanly -- they are different provenance groups.
        historical_baseline = record('no_prefetcher', 'historical', demand_miss=200, verified=False)
        current = record('bop', 'reproduced', demand_miss=100)
        rows = parse_results.flatten([historical_baseline, current])
        row = next(r for r in rows if r['prefetcher'] == 'bop' and r['cache'] == 'L2C')
        self.assertIsNone(row['coverage'])
        self.assertIn('no "no"-prefetcher baseline available', row['coverage_note'])

    def test_negative_coverage_preserved_end_to_end(self):
        baseline = record('no', 'reproduced', demand_miss=100)
        current = record('bop', 'reproduced', demand_miss=150)
        rows = parse_results.flatten([baseline, current])
        row = next(r for r in rows if r['prefetcher'] == 'bop' and r['cache'] == 'L2C')
        self.assertLess(row['coverage'], 0)

    def test_historical_prefetcher_name_marked_unverified(self):
        r = record('spp_basic', 'historical', verified=False)
        rows = parse_results.flatten([r])
        row = next(iter(rows))
        self.assertFalse(row['prefetcher_verified'])

    def test_parse_error_record_still_produces_rows_with_missing_metrics(self):
        bad = record('bop', 'reproduced')
        bad['parsed'] = None
        bad['parse_error'] = 'no ROI section found (partial log)'
        rows = parse_results.flatten([bad])
        self.assertEqual(len(rows), 3)  # one per cache of interest
        for row in rows:
            self.assertEqual(row['parse_error'], bad['parse_error'])
            self.assertNotIn('coverage', row)


class InvalidPrefetcherNameTests(unittest.TestCase):
    def test_unparseable_run_status_is_not_parsed(self):
        r = record('bop', 'reproduced')
        r['run_status'] = 'failed'
        parse_results.parse_record(r)
        self.assertIsNone(r['parsed'])
        self.assertIn('not success', r['parse_error'])


if __name__ == '__main__':
    unittest.main()
