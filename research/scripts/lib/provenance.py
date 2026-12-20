"""Repository / host / toolchain provenance capture for run manifests."""
import platform
import shutil
import subprocess


def _git(args, cwd):
    try:
        out = subprocess.run(['git'] + args, cwd=cwd, check=True,
                              capture_output=True, text=True)
        return out.stdout.strip()
    except Exception:
        return None


def git_info(repo_root):
    commit = _git(['rev-parse', 'HEAD'], repo_root)
    dirty = _git(['status', '--porcelain'], repo_root)
    branch = _git(['rev-parse', '--abbrev-ref', 'HEAD'], repo_root)
    upstream_commit = _git(['merge-base', 'HEAD', 'origin/master'], repo_root)
    return {
        'commit': commit,
        'branch': branch,
        'dirty': bool(dirty) if dirty is not None else None,
        'upstream_champsim_commit': upstream_commit,
    }


def compiler_info():
    for cxx in ('g++', 'c++', 'clang++'):
        path = shutil.which(cxx)
        if not path:
            continue
        try:
            out = subprocess.run([cxx, '--version'], check=True,
                                  capture_output=True, text=True)
            first_line = out.stdout.splitlines()[0] if out.stdout else ''
            return {'compiler': cxx, 'path': path, 'version': first_line}
        except Exception:
            continue
    return {'compiler': None, 'path': None, 'version': None}


def host_info():
    return {
        'platform': platform.platform(),
        'machine': platform.machine(),
        'python': platform.python_version(),
        'hostname': platform.node(),
    }
