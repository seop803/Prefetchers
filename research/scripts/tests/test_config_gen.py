import json
import os
import shutil
import tempfile
import unittest

import conftest_path  # noqa: F401
from lib import config_gen


class ConfigGenTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.prefetcher_dir = os.path.join(self.tmp, 'prefetcher')
        for name in ('no', 'bop', 'ip_stride'):
            os.makedirs(os.path.join(self.prefetcher_dir, name))
        self.template_path = os.path.join(self.tmp, 'champsim_config.json')
        with open(self.template_path, 'w') as f:
            json.dump({
                'executable_name': 'champsim',
                'num_cores': 1,
                'L2C': {'sets': 1024, 'ways': 8, 'prefetcher': 'no'},
                'L1D': {'sets': 64, 'prefetcher': 'no'},
            }, f)

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def test_discovers_directory_names_as_modules(self):
        found = config_gen.discover_l2_prefetchers(self.prefetcher_dir)
        self.assertEqual(found, {'no', 'bop', 'ip_stride'})

    def test_unknown_prefetcher_name_rejected(self):
        # e.g. a historical result-directory name like "spp_basic" must not
        # be accepted as if it were a real module.
        with self.assertRaises(config_gen.ConfigGenError):
            config_gen.generate('spp_basic', template_path=self.template_path,
                                 prefetcher_dir=self.prefetcher_dir)

    def test_generate_sets_only_l2_prefetcher(self):
        cfg, template = config_gen.generate('bop', template_path=self.template_path,
                                             prefetcher_dir=self.prefetcher_dir)
        self.assertEqual(cfg['L2C']['prefetcher'], 'bop')
        # Everything else must be untouched.
        diffs = config_gen.diff_outside_l2_prefetcher(cfg, template)
        self.assertEqual(diffs, [])

    def test_two_generated_configs_differ_only_in_l2_prefetcher(self):
        cfg_a, _ = config_gen.generate('no', template_path=self.template_path,
                                        prefetcher_dir=self.prefetcher_dir)
        cfg_b, _ = config_gen.generate('bop', template_path=self.template_path,
                                        prefetcher_dir=self.prefetcher_dir)
        diffs = config_gen.diff_outside_l2_prefetcher(cfg_a, cfg_b)
        self.assertEqual(diffs, [])

    def test_l1d_prefetcher_change_is_detected_as_a_forbidden_diff(self):
        # Guards against a future config-gen bug that accidentally touches a
        # field other than L2C.prefetcher.
        cfg_a, template = config_gen.generate('no', template_path=self.template_path,
                                               prefetcher_dir=self.prefetcher_dir)
        cfg_b = json.loads(json.dumps(cfg_a))
        cfg_b['L1D']['prefetcher'] = 'bop'
        diffs = config_gen.diff_outside_l2_prefetcher(cfg_a, cfg_b)
        self.assertEqual(len(diffs), 1)
        self.assertEqual(diffs[0][0], 'L1D.prefetcher')

    def test_common_config_hash_ignores_l2_prefetcher(self):
        cfg_a, _ = config_gen.generate('no', template_path=self.template_path,
                                        prefetcher_dir=self.prefetcher_dir)
        cfg_b, _ = config_gen.generate('bop', template_path=self.template_path,
                                        prefetcher_dir=self.prefetcher_dir)
        self.assertEqual(config_gen.common_config_sha256(cfg_a), config_gen.common_config_sha256(cfg_b))

    def test_common_config_hash_detects_other_changes(self):
        cfg_a, _ = config_gen.generate('no', template_path=self.template_path,
                                        prefetcher_dir=self.prefetcher_dir)
        cfg_b = json.loads(json.dumps(cfg_a))
        cfg_b['L2C']['sets'] = 2048
        self.assertNotEqual(config_gen.common_config_sha256(cfg_a), config_gen.common_config_sha256(cfg_b))


if __name__ == '__main__':
    unittest.main()
