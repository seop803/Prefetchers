"""Isolated, content-addressed ChampSim builds.

Each build lives in <output>/builds/<build_hash>/ and is published by an atomic
directory rename only after config.sh + make succeed and the executable is
verified, so a failed or interrupted build can never look like a finished one.
"""

from __future__ import annotations

import copy
import datetime as _dt
import hashlib
import json
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from .config import PREFETCHER_ALIASES, REPO_ROOT, LocalConfig

BUILDER_VERSION = "1"  # bump when build procedure changes in a way that affects outputs

# Inputs that determine the simulator binary. research/, docs/, lab/ etc. are
# deliberately excluded so report edits never invalidate builds.
FINGERPRINT_DIRS = ("src", "inc", "prefetcher", "replacement", "branch", "btb", "config")
FINGERPRINT_FILES = ("config.sh", "Makefile", "global.options", "module.options", "vcpkg.json")
IGNORED_SUFFIXES = (".pyc", ".o", ".d", ".swp")
IGNORED_DIRS = ("__pycache__", ".csconfig")
BUILD_ENV_VARS = ("CXX", "CC", "CXXFLAGS", "CPPFLAGS", "LDFLAGS", "LDLIBS")


class BuildError(RuntimeError):
    pass


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def source_fingerprint(repo_root: Path = REPO_ROOT, include=None) -> str:
    """Hash of relative paths + contents of all build-relevant files.

    Content-based, so uncommitted and untracked edits are covered. `include(rel_path)`
    optionally restricts the hash to a subset of files.
    """
    files = []
    for d in FINGERPRINT_DIRS:
        base = repo_root / d
        if not base.is_dir():
            continue
        for p in base.rglob("*"):
            if not p.is_file() or p.suffix in IGNORED_SUFFIXES:
                continue
            if any(part in IGNORED_DIRS for part in p.relative_to(repo_root).parts):
                continue
            files.append(p)
    files += [repo_root / f for f in FINGERPRINT_FILES if (repo_root / f).is_file()]
    if include is not None:
        files = [p for p in files if include(p.relative_to(repo_root))]
    h = hashlib.sha256()
    for p in sorted(files, key=lambda x: x.relative_to(repo_root).as_posix()):
        h.update(p.relative_to(repo_root).as_posix().encode())
        h.update(b"\0")
        h.update(sha256_file(p).encode())
        h.update(b"\n")
    return h.hexdigest()


def common_source_fingerprint(cfg: dict, repo_root: Path = REPO_ROOT) -> str:
    """Source fingerprint without the prefetcher under study: prefetcher/<module>/ counts
    only for modules used by other cache levels ("no" is ChampSim's default there)."""
    shared = {"no"}

    def walk(node):
        if isinstance(node, dict):
            for k, v in node.items():
                if k == "prefetcher":
                    shared.update(v if isinstance(v, list) else [v])
                else:
                    walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)

    walk({k: v for k, v in cfg.items() if k != "L2C"})
    return source_fingerprint(repo_root, lambda rel: rel.parts[0] != "prefetcher" or len(rel.parts) == 2
                              or rel.parts[1] in shared)


def architecture_hash(cfg: dict) -> str:
    """Hash of a build config without the two fields that vary per prefetcher variant."""
    cfg = copy.deepcopy(cfg)
    cfg.pop("executable_name", None)
    if isinstance(cfg.get("L2C"), dict):
        cfg["L2C"].pop("prefetcher", None)
    return hashlib.sha256(config_bytes(cfg)).hexdigest()


def compiler_info() -> str:
    cxx = os.environ.get("CXX", "g++")
    try:
        out = subprocess.run([cxx, "--version"], capture_output=True, text=True, timeout=10)
        return out.stdout.splitlines()[0] if out.stdout else f"{cxx}: unknown"
    except (OSError, subprocess.SubprocessError):
        return f"{cxx}: not found"


def git_info(repo_root: Path = REPO_ROOT) -> dict:
    def _git(*args):
        try:
            r = subprocess.run(["git", *args], cwd=repo_root, capture_output=True, text=True, timeout=20)
            return r.stdout.strip() if r.returncode == 0 else None
        except (OSError, subprocess.SubprocessError):
            return None
    status = _git("status", "--porcelain", "--untracked-files=no")
    return {"commit": _git("rev-parse", "HEAD"), "dirty": bool(status) if status is not None else None}


def make_config(prefetcher: str, base_config_path: Path = REPO_ROOT / "champsim_config.json") -> dict:
    """Copy of the base ChampSim config with only L2C.prefetcher and executable_name changed."""
    if prefetcher not in PREFETCHER_ALIASES:
        raise BuildError(f"unknown prefetcher {prefetcher!r}")
    base = json.loads(base_config_path.read_text(encoding="utf-8"))
    cfg = copy.deepcopy(base)
    cfg["L2C"]["prefetcher"] = PREFETCHER_ALIASES[prefetcher]
    cfg["executable_name"] = f"champsim-{prefetcher}"
    return cfg


def config_bytes(cfg: dict) -> bytes:
    return (json.dumps(cfg, indent=2, sort_keys=True) + "\n").encode("utf-8")


@dataclass
class BuildSpec:
    prefetcher: str
    config: dict
    config_hash: str
    source_fp: str
    compiler: str
    build_env: dict
    build_hash: str

    @property
    def executable_name(self) -> str:
        return self.config["executable_name"]


def build_spec(prefetcher: str, repo_root: Path = REPO_ROOT, source_fp: str | None = None,
               compiler: str | None = None) -> BuildSpec:
    cfg = make_config(prefetcher, repo_root / "champsim_config.json")
    config_hash = hashlib.sha256(config_bytes(cfg)).hexdigest()
    source_fp = source_fp or source_fingerprint(repo_root)
    compiler = compiler or compiler_info()
    env = {k: os.environ[k] for k in BUILD_ENV_VARS if k in os.environ}
    identity = json.dumps({
        "builder": BUILDER_VERSION, "config": config_hash, "source": source_fp,
        "compiler": compiler, "env": env,
    }, sort_keys=True)
    build_hash = hashlib.sha256(identity.encode()).hexdigest()[:16]
    return BuildSpec(prefetcher, cfg, config_hash, source_fp, compiler, env, build_hash)


class Builder:
    def __init__(self, local: LocalConfig, repo_root: Path = REPO_ROOT):
        self.local = local
        self.repo_root = repo_root
        self.out = local.output_dir
        self.builds_dir = self.out / "builds"
        self.tmp_dir = self.out / "temporary"
        self.logs_dir = self.out / "logs"

    def build_dir(self, spec: BuildSpec) -> Path:
        return self.builds_dir / spec.build_hash

    def executable(self, spec: BuildSpec) -> Path:
        return self.build_dir(spec) / spec.executable_name

    def is_built(self, spec: BuildSpec) -> bool:
        """True only for a published build whose metadata and executable checksum agree."""
        d = self.build_dir(spec)
        meta_path = d / "metadata.json"
        exe = self.executable(spec)
        if not meta_path.is_file() or not exe.is_file():
            return False
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return False
        return (meta.get("status") == "success"
                and meta.get("build_hash") == spec.build_hash
                and meta.get("executable_sha256") == sha256_file(exe))

    def commands(self, spec: BuildSpec, work: Path) -> tuple[list[str], list[str]]:
        obj = work / ".csconfig"
        bindir = work / "bin"
        configure = [sys.executable, str(self.repo_root / "config.sh"),
                     "--prefix", str(work), "--bindir", str(bindir), "--makedir", str(work),
                     str(work / "config.json")]
        make = ["make", "-I", str(work), f"BIN_ROOT={bindir}", f"OBJ_ROOT={obj}",
                f"DEP_ROOT={obj}", f"-j{self.local.make_jobs}"]
        return configure, make

    def build(self, spec: BuildSpec, force: bool = False) -> Path:
        """Build (or reuse) a variant; returns the published build directory."""
        if not force and self.is_built(spec):
            return self.build_dir(spec)
        for d in (self.builds_dir, self.tmp_dir, self.logs_dir):
            d.mkdir(parents=True, exist_ok=True)

        lock = self.out / "state" / "build.lock"
        lock.parent.mkdir(parents=True, exist_ok=True)
        try:
            fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            raise BuildError(f"another build holds {lock}; remove it if no build is running") from None
        os.write(fd, str(os.getpid()).encode())
        os.close(fd)
        try:
            return self._build_locked(spec)
        finally:
            lock.unlink(missing_ok=True)

    def _build_locked(self, spec: BuildSpec) -> Path:
        stamp = _dt.datetime.now().strftime("%Y%m%d-%H%M%S")
        work = self.tmp_dir / f"build-{spec.build_hash}-{os.getpid()}"
        shutil.rmtree(work, ignore_errors=True)
        work.mkdir(parents=True)
        (work / "config.json").write_bytes(config_bytes(spec.config))
        log_path = work / "build.log"
        configure, make = self.commands(spec, work)
        common_fp = common_source_fingerprint(spec.config, self.repo_root)

        # The root Makefile's bare `include _configuration.mk` searches cwd before
        # `-I`, so a root-level copy from a manual build would hijack this build.
        # Move it aside and restore it afterwards to keep the user's tree intact.
        root_mk = self.repo_root / "_configuration.mk"
        saved_mk = work / "root_configuration.mk.saved"
        if root_mk.is_file():
            shutil.move(str(root_mk), str(saved_mk))

        ok = True
        try:
            with open(log_path, "w", encoding="utf-8") as log:
                for cmd in (configure, make):
                    log.write(f"$ {' '.join(cmd)}\n")
                    log.flush()
                    rc = subprocess.run(cmd, cwd=self.repo_root, stdout=log, stderr=subprocess.STDOUT).returncode
                    log.write(f"[exit {rc}]\n")
                    if rc != 0:
                        ok = False
                        break
        finally:
            stray = self.repo_root / "_configuration.mk"
            if saved_mk.is_file():
                stray.unlink(missing_ok=True)
                shutil.move(str(saved_mk), str(root_mk))

        built_exe = work / "bin" / spec.executable_name
        if ok and not (built_exe.is_file() and os.access(built_exe, os.X_OK)):
            ok = False
            with open(log_path, "a", encoding="utf-8") as log:
                log.write(f"[error] expected executable missing: {built_exe}\n")

        if not ok:
            failed_log = self.logs_dir / f"build-{spec.build_hash}-{stamp}-FAILED.log"
            shutil.copy2(log_path, failed_log)
            shutil.rmtree(work, ignore_errors=True)
            raise BuildError(f"build failed for {spec.prefetcher}; log: {failed_log}")

        # Assemble the publishable directory: executable, config, log, metadata.
        final_exe = work / spec.executable_name
        shutil.move(str(built_exe), str(final_exe))
        for junk in (".csconfig", "bin"):
            shutil.rmtree(work / junk, ignore_errors=True)
        meta = {
            "status": "success",
            "build_hash": spec.build_hash,
            "prefetcher": spec.prefetcher,
            "module": spec.config["L2C"]["prefetcher"],
            "executable": spec.executable_name,
            "executable_sha256": sha256_file(final_exe),
            "config_sha256": spec.config_hash,
            "source_fingerprint": spec.source_fp,
            "common_source_fingerprint": common_fp,
            "git": git_info(self.repo_root),
            "compiler": spec.compiler,
            "build_env": spec.build_env,
            "make_jobs": self.local.make_jobs,
            "builder_version": BUILDER_VERSION,
            "timestamp": _dt.datetime.now().astimezone().isoformat(timespec="seconds"),
            "commands": {"configure": configure, "make": make},
        }
        (work / "metadata.json").write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")

        dest = self.build_dir(spec)
        if dest.exists():  # stale/forced rebuild: replace
            shutil.rmtree(dest)
        os.replace(work, dest)
        return dest
