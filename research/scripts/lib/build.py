"""Isolated, per-prefetcher ChampSim build.

Each prefetcher gets its own build tree (config fragment, object files, and
binary) so that switching prefetchers can never silently reuse a stale
binary or object file compiled against a different L2C.prefetcher setting.

Layout under a given build_dir:
    build_dir/_configuration.mk   (written by config.sh --makedir)
    build_dir/.csconfig/          (object files; config.sh --prefix)
    build_dir/bin/champsim        (binary; config.sh --bindir)
    build_dir/.built_config_sha256  (cache marker written after a successful build)
"""
import os
import subprocess
import sys

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))


def binary_path(build_dir, executable_name='champsim'):
    return os.path.join(build_dir, 'bin', executable_name)


def marker_path(build_dir):
    return os.path.join(build_dir, '.built_config_sha256')


def is_up_to_date(build_dir, config_sha256, executable_name='champsim'):
    marker = marker_path(build_dir)
    if not os.path.isfile(marker) or not os.path.isfile(binary_path(build_dir, executable_name)):
        return False
    with open(marker, 'r', encoding='utf-8') as f:
        return f.read().strip() == config_sha256


def build(config_path, config_sha256, build_dir, jobs=1, executable_name='champsim',
          repo_root=REPO_ROOT, log_stdout_path=None, log_stderr_path=None):
    """Run config.sh + make in an isolated build_dir. Returns (ok, returncode, command_list).

    command_list records both commands actually executed, for the manifest.
    """
    os.makedirs(build_dir, exist_ok=True)
    obj_dir = os.path.join(build_dir, '.csconfig')
    bin_dir = os.path.join(build_dir, 'bin')

    configure_cmd = [
        sys.executable, os.path.join(repo_root, 'config.sh'),
        '--prefix', build_dir,
        '--bindir', bin_dir,
        '--makedir', build_dir,
        config_path,
    ]
    make_cmd = [
        'make', '-I', build_dir,
        f'BIN_ROOT={bin_dir}',
        f'OBJ_ROOT={obj_dir}',
        f'DEP_ROOT={obj_dir}',
        f'-j{jobs}',
    ]

    def run_step(cmd, stdout_path, stderr_path):
        with open(stdout_path, 'w', encoding='utf-8') as out, \
             open(stderr_path, 'w', encoding='utf-8') as err:
            proc = subprocess.run(cmd, cwd=repo_root, stdout=out, stderr=err)
        return proc.returncode

    configure_out = (log_stdout_path or os.path.join(build_dir, 'configure')) + '.configure.stdout.log'
    configure_err = (log_stderr_path or os.path.join(build_dir, 'configure')) + '.configure.stderr.log'
    make_out = (log_stdout_path or os.path.join(build_dir, 'build')) + '.make.stdout.log'
    make_err = (log_stderr_path or os.path.join(build_dir, 'build')) + '.make.stderr.log'

    rc = run_step(configure_cmd, configure_out, configure_err)
    if rc != 0:
        return False, rc, {'configure': configure_cmd, 'make': make_cmd}

    rc = run_step(make_cmd, make_out, make_err)
    if rc != 0:
        return False, rc, {'configure': configure_cmd, 'make': make_cmd}

    with open(marker_path(build_dir), 'w', encoding='utf-8') as f:
        f.write(config_sha256)

    return True, 0, {'configure': configure_cmd, 'make': make_cmd}
