import os
import tempfile
import unittest
from unittest import mock

import conftest_path  # noqa: F401
from lib import build as build_mod


class StaleRootConfigurationMkTests(unittest.TestCase):
    """Regression test for the Make include-search collision.

    The root Makefile's `include _configuration.mk` (a bare, path-less
    include) is resolved by GNU Make against the current working directory
    *before* any `-I build_dir` search path -- so a leftover
    repo_root/_configuration.mk from an unrelated manual `./config.sh && make`
    at the repo root silently wins over the isolated build's own copy,
    causing `make` to compile src/main.cc against the wrong CHAMPSIM_BUILD
    hash (an "incomplete type" failure at build time; a stale run left this
    file's mtime as evidence).
    """

    def _fake_run(self, recorded):
        def run(cmd, cwd=None, stdout=None, stderr=None):
            recorded.append(cmd)
            return mock.Mock(returncode=0)
        return run

    def test_stale_root_configuration_mk_is_removed_before_make(self):
        with tempfile.TemporaryDirectory() as repo_root, tempfile.TemporaryDirectory() as outside_build_dir:
            build_dir = os.path.join(outside_build_dir, 'no')
            root_config_mk = os.path.join(repo_root, '_configuration.mk')
            with open(root_config_mk, 'w', encoding='utf-8') as f:
                f.write('# stale, from an unrelated root ./config.sh run\n')

            recorded = []
            with mock.patch.object(build_mod.subprocess, 'run', side_effect=self._fake_run(recorded)):
                ok, rc, _cmds = build_mod.build('config.json', 'deadbeef', build_dir, repo_root=repo_root)

            self.assertTrue(ok)
            self.assertEqual(rc, 0)
            self.assertFalse(os.path.isfile(root_config_mk), 'stale root _configuration.mk must be removed before make runs')

    def test_no_root_configuration_mk_is_a_no_op(self):
        with tempfile.TemporaryDirectory() as repo_root, tempfile.TemporaryDirectory() as outside_build_dir:
            build_dir = os.path.join(outside_build_dir, 'no')

            with mock.patch.object(build_mod.subprocess, 'run', side_effect=self._fake_run([])):
                ok, rc, _cmds = build_mod.build('config.json', 'deadbeef', build_dir, repo_root=repo_root)

            self.assertTrue(ok)
            self.assertEqual(rc, 0)

    def test_build_dirs_own_configuration_mk_is_not_mistaken_for_the_root_one(self):
        # build_dir == repo_root would make os.path.join(build_dir, '_configuration.mk')
        # collide with root_config_mk itself; the guard must not delete it in that case.
        with tempfile.TemporaryDirectory() as repo_root:
            build_dir = repo_root
            own_config_mk = os.path.join(build_dir, '_configuration.mk')
            with open(own_config_mk, 'w', encoding='utf-8') as f:
                f.write('# this is build_dir\'s own file, not a stale root one\n')

            with mock.patch.object(build_mod.subprocess, 'run', side_effect=self._fake_run([])):
                ok, rc, _cmds = build_mod.build('config.json', 'deadbeef', build_dir, repo_root=repo_root)

            self.assertTrue(ok)
            self.assertEqual(rc, 0)
            self.assertTrue(os.path.isfile(own_config_mk))


if __name__ == '__main__':
    unittest.main()
