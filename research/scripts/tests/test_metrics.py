import unittest

import conftest_path  # noqa: F401
from lib import metrics


class FormulaTests(unittest.TestCase):
    def test_accuracy(self):
        self.assertAlmostEqual(metrics.accuracy(50, 100), 0.5)

    def test_accuracy_zero_denominator_is_missing(self):
        self.assertIsNone(metrics.accuracy(0, 0))
        self.assertIsNone(metrics.accuracy(None, 100))

    def test_timeliness(self):
        self.assertAlmostEqual(metrics.timeliness(useful=100, late=10), 0.9)

    def test_timeliness_missing_when_useful_zero(self):
        self.assertIsNone(metrics.timeliness(useful=0, late=0))

    def test_timeliness_missing_when_counter_absent(self):
        self.assertIsNone(metrics.timeliness(useful=100, late=None))

    def test_demand_mpki(self):
        self.assertAlmostEqual(metrics.demand_mpki(2000, 1_000_000), 2.0)

    def test_demand_mpki_missing_when_no_instructions(self):
        self.assertIsNone(metrics.demand_mpki(2000, 0))
        self.assertIsNone(metrics.demand_mpki(None, 1000))

    def test_negative_coverage_is_preserved(self):
        # A worse-than-baseline run: current demand_miss > baseline. Must NOT
        # be clamped to 0 or dropped -- a regression is exactly what this is
        # supposed to surface.
        cov = metrics.coverage(baseline_demand_miss=100, current_demand_miss=150)
        self.assertLess(cov, 0)
        self.assertAlmostEqual(cov, -0.5)

    def test_coverage_zero_baseline_is_missing_not_divzero(self):
        self.assertIsNone(metrics.coverage(0, 10))

    def test_issued_pki_and_useful_pki(self):
        self.assertAlmostEqual(metrics.issued_pki(500, 1_000_000), 0.5)
        self.assertAlmostEqual(metrics.useful_pki(250, 1_000_000), 0.25)


def _run(trace_sha='t1', warmup=50_000_000, sim=200_000_000, common='c1'):
    return {'trace_sha256': trace_sha, 'warmup_instructions': warmup,
            'simulation_instructions': sim, 'config_sha256_common': common}


class ComparabilityTests(unittest.TestCase):
    def test_identical_runs_are_comparable(self):
        self.assertIsNone(metrics.check_coverage_comparable(_run(), _run()))

    def test_different_trace_hash_rejected(self):
        with self.assertRaises(metrics.CoverageComparabilityError):
            metrics.check_coverage_comparable(_run(trace_sha='t1'), _run(trace_sha='t2'))

    def test_different_roi_instruction_counts_rejected(self):
        with self.assertRaises(metrics.CoverageComparabilityError):
            metrics.check_coverage_comparable(_run(sim=200_000_000), _run(sim=1_000_000))

    def test_different_common_config_rejected(self):
        with self.assertRaises(metrics.CoverageComparabilityError):
            metrics.check_coverage_comparable(_run(common='c1'), _run(common='c2'))

    def test_missing_provenance_rejected(self):
        with self.assertRaises(metrics.CoverageComparabilityError):
            metrics.check_coverage_comparable({}, _run())


if __name__ == '__main__':
    unittest.main()
