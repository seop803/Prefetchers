import os
import shutil
import tempfile
import unittest

import conftest_path  # noqa: F401
from lib import manifest


class RunIndexTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.path = os.path.join(self.tmp, 'manifest.json')

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def test_new_index_has_no_runs(self):
        idx = manifest.RunIndex(self.path, 'final')
        self.assertIsNone(idx.get('bop', '410.bwaves-945B'))

    def test_mark_running_then_done_round_trips_through_disk(self):
        idx = manifest.RunIndex(self.path, 'final')
        entry = manifest.new_entry(prefetcher='bop', workload='410.bwaves-945B')
        idx.mark_running('bop', '410.bwaves-945B', entry)

        reloaded = manifest.RunIndex(self.path, 'final')
        self.assertEqual(reloaded.get('bop', '410.bwaves-945B')['status'], 'running')

        idx.mark_done('bop', '410.bwaves-945B', entry, 'success', exit_code=0, elapsed_seconds=1.2)
        reloaded2 = manifest.RunIndex(self.path, 'final')
        self.assertEqual(reloaded2.get('bop', '410.bwaves-945B')['status'], 'success')
        self.assertEqual(reloaded2.get('bop', '410.bwaves-945B')['exit_code'], 0)

    def test_interrupted_manifest_resume_via_stale_sweep(self):
        # Simulate a process that was SIGKILLed mid-run: the on-disk entry is
        # stuck at 'running' with no end_time. A fresh RunIndex must not
        # mistake that for a live run -- sweep_stale_running() downgrades it
        # to 'interrupted' so should_run() (in run_experiments.py) knows to
        # offer it back up under --resume.
        idx = manifest.RunIndex(self.path, 'final')
        entry = manifest.new_entry(prefetcher='bop', workload='429.mcf-217B')
        idx.mark_running('bop', '429.mcf-217B', entry)
        del idx  # the "crash": nothing more is ever written

        resumed = manifest.RunIndex(self.path, 'final')
        self.assertEqual(resumed.get('bop', '429.mcf-217B')['status'], 'running')
        resumed.sweep_stale_running()
        self.assertEqual(resumed.get('bop', '429.mcf-217B')['status'], 'interrupted')

    def test_distinct_prefetcher_workload_pairs_do_not_collide(self):
        idx = manifest.RunIndex(self.path, 'final')
        e1 = manifest.new_entry(prefetcher='bop', workload='410.bwaves-945B')
        e2 = manifest.new_entry(prefetcher='no', workload='410.bwaves-945B')
        idx.mark_done('bop', '410.bwaves-945B', e1, 'success', 0, 1.0)
        idx.mark_done('no', '410.bwaves-945B', e2, 'success', 0, 1.0)
        self.assertEqual(len(idx.data['runs']), 2)


if __name__ == '__main__':
    unittest.main()
