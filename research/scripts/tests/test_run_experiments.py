import unittest

import conftest_path  # noqa: F401
import run_experiments as re_mod


def entry(status):
    return {'status': status}


class ShouldRunTests(unittest.TestCase):
    def test_never_attempted_runs(self):
        self.assertTrue(re_mod.should_run(None, force=False, resume=False))

    def test_success_is_skipped_by_default(self):
        self.assertFalse(re_mod.should_run(entry('success'), force=False, resume=False))

    def test_success_reruns_with_force(self):
        self.assertTrue(re_mod.should_run(entry('success'), force=True, resume=False))

    def test_failed_is_skipped_without_resume_or_force(self):
        self.assertFalse(re_mod.should_run(entry('failed'), force=False, resume=False))

    def test_failed_reruns_with_resume(self):
        self.assertTrue(re_mod.should_run(entry('failed'), force=False, resume=True))

    def test_interrupted_reruns_with_resume(self):
        self.assertTrue(re_mod.should_run(entry('interrupted'), force=False, resume=True))

    def test_interrupted_reruns_with_force_even_without_resume(self):
        self.assertTrue(re_mod.should_run(entry('interrupted'), force=True, resume=False))


class OutputCompletenessTests(unittest.TestCase):
    def test_duplicate_roi_section_is_not_complete(self):
        text = 'Region of Interest Statistics\n' * 2 + 'cumulative IPC: 1.0\nDEMAND MISS (LOAD+RFO): 5\n'
        ok, reason = re_mod.output_looks_complete(text)
        self.assertFalse(ok)

    def test_missing_ipc_line_is_not_complete(self):
        text = 'Region of Interest Statistics\nDEMAND MISS (LOAD+RFO): 5\n'
        ok, reason = re_mod.output_looks_complete(text)
        self.assertFalse(ok)

    def test_well_formed_output_is_complete(self):
        text = 'Region of Interest Statistics\ncumulative IPC: 1.0\nDEMAND MISS (LOAD+RFO): 5\n'
        ok, reason = re_mod.output_looks_complete(text)
        self.assertTrue(ok)


if __name__ == '__main__':
    unittest.main()
