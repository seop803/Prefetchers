import unittest

import conftest_path  # noqa: F401
from lib import champsim_log

HEADER = """=== Simulation ===
CPU 0 runs /tmp/fake.champsimtrace.xz

Region of Interest Statistics

CPU 0 cumulative IPC: 1.5 instructions: 200000000 cycles: 133333333
"""


def cache_block(name, load_miss, rfo_miss, total_miss, requested=0, issued=0, useful=0,
                useless=0, timeliness_line=True, late=0, demand_miss_override=None):
    demand_miss = (load_miss + rfo_miss) if demand_miss_override is None else demand_miss_override
    lines = [
        f'cpu0->cpu0_{name} TOTAL        ACCESS:     100 HIT:      50 MISS: {total_miss:8d} MSHR_MERGE:          0',
        f'cpu0->cpu0_{name} LOAD         ACCESS:      50 HIT:      40 MISS: {load_miss:8d} MSHR_MERGE:          0',
        f'cpu0->cpu0_{name} RFO          ACCESS:      50 HIT:      40 MISS: {rfo_miss:8d} MSHR_MERGE:          0',
        f'cpu0->cpu0_{name} PREFETCH REQUESTED: {requested:10d} ISSUED: {issued:10d} USEFUL: {useful:10d} USELESS: {useless:10d}',
    ]
    if timeliness_line:
        lines.append(
            f'cpu0->cpu0_{name} PREFETCH TIMELINESS: - (pf_timely=0 / pf_useful={useful}) [pf_late={late}]'
        )
    lines.append(f'cpu0->cpu0_{name} DEMAND MISS (LOAD+RFO): {demand_miss:8d}')
    return '\n'.join(lines) + '\n'


class ParseBasicTests(unittest.TestCase):
    def test_demand_miss_uses_load_plus_rfo_not_total(self):
        # TOTAL miss includes PREFETCH/WRITE/TRANSLATION misses too, so it is
        # deliberately set far higher than LOAD+RFO here; the parser must not
        # pick it up as demand_miss.
        text = HEADER + cache_block('L2C', load_miss=10, rfo_miss=5, total_miss=999)
        result = champsim_log.parse_champsim_log(text)
        self.assertEqual(result['caches']['L2C']['demand_miss'], 15)
        self.assertNotEqual(result['caches']['L2C']['demand_miss'], 999)

    def test_missing_timeliness_counter_is_none_not_zero(self):
        text = HEADER + cache_block('L2C', 10, 5, 15, timeliness_line=False)
        result = champsim_log.parse_champsim_log(text)
        self.assertIsNone(result['caches']['L2C']['late'])

    def test_partial_log_no_roi_raises(self):
        text = '=== Simulation ===\nCPU 0 runs /tmp/fake.xz\n'
        with self.assertRaises(champsim_log.LogParseError):
            champsim_log.parse_champsim_log(text)

    def test_duplicate_roi_section_raises(self):
        text = HEADER + cache_block('L2C', 10, 5, 15) + '\n' + HEADER + cache_block('L2C', 1, 1, 2)
        with self.assertRaises(champsim_log.LogParseError):
            champsim_log.parse_champsim_log(text)

    def test_duplicate_stat_line_for_same_cache_raises(self):
        text = HEADER + cache_block('L2C', 10, 5, 15) + cache_block('L2C', 1, 1, 2)
        with self.assertRaises(champsim_log.LogParseError):
            champsim_log.parse_champsim_log(text)

    def test_inconsistent_printed_demand_miss_raises(self):
        text = HEADER + cache_block('L2C', 10, 5, 15, demand_miss_override=999)
        with self.assertRaises(champsim_log.LogParseError):
            champsim_log.parse_champsim_log(text)

    def test_shared_cache_llc_token_without_cpu_prefix(self):
        text = HEADER + (
            'cpu0->LLC TOTAL        ACCESS:     100 HIT:      50 MISS:       30 MSHR_MERGE:          0\n'
            'cpu0->LLC LOAD         ACCESS:      50 HIT:      40 MISS:       10 MSHR_MERGE:          0\n'
            'cpu0->LLC RFO          ACCESS:      50 HIT:      40 MISS:       20 MSHR_MERGE:          0\n'
            'cpu0->LLC PREFETCH REQUESTED:          0 ISSUED:          0 USEFUL:          0 USELESS:          0\n'
            'cpu0->LLC DEMAND MISS (LOAD+RFO):       30\n'
        )
        result = champsim_log.parse_champsim_log(text)
        self.assertEqual(result['caches']['LLC']['demand_miss'], 30)


if __name__ == '__main__':
    unittest.main()
