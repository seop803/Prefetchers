"""Opt-in publication of experiment results to a dedicated Git branch.

Safety model:
- Runs only when the plan enables it (git.auto_commit / git.auto_push), or as --dry-run.
- Commits happen in a separate worktree (<output>/worktrees/<branch>); the user's working
  tree, index and current branch are never touched.
- Only an explicit file list is staged (`git add -- <files>`); never `git add .`.
- No force push, no merge, no rebase. Push failures leave the local commit in place.
- No credentials are read, passed or stored; GIT_TERMINAL_PROMPT=0 prevents hangs.
"""

from __future__ import annotations

import fnmatch
import os
import re
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from .config import ConfigError

DEFAULT_BRANCH = "prefetchlab-results"
DEFAULT_MAX_FILE_MB = 5.0
FORBIDDEN_GLOBS = ("*.champsimtrace*", "*.xz", "*.gz", "*.db", "*.sqlite*", "*.o", "*.d",
                   ".env", "*.pem", "*.key", "*credential*", "*secret*", "*token*",
                   "lab.local.yaml", ".prefetchlab/*", "bin/*")
SECRET_RE = re.compile(rb"(ghp_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|gho_[A-Za-z0-9]{20,}"
                       rb"|AKIA[0-9A-Z]{16}|-----BEGIN [A-Z ]*PRIVATE KEY-----)")
RESULT_FILES = ("summary.csv", "validation.json", "manifest.json", "report.md", "report.html")


class PublishError(RuntimeError):
    pass


@dataclass
class GitSettings:
    auto_commit: bool = False
    auto_push: bool = False
    branch: str = DEFAULT_BRANCH
    remote: str | None = None       # must be set explicitly to push
    max_file_mb: float = DEFAULT_MAX_FILE_MB

    @classmethod
    def from_sources(cls, plan_git: dict | None, local_git: dict | None) -> "GitSettings":
        p, l = plan_git or {}, local_git or {}
        s = cls(auto_commit=bool(p.get("auto_commit", False)), auto_push=bool(p.get("auto_push", False)),
                branch=str(l.get("branch") or p.get("branch") or DEFAULT_BRANCH),
                remote=l.get("remote") or p.get("remote"),
                max_file_mb=float(l.get("max_file_mb", DEFAULT_MAX_FILE_MB)))
        if not re.fullmatch(r"[A-Za-z0-9._/-]+", s.branch) or s.branch.startswith("-") or ".." in s.branch:
            raise ConfigError(f"invalid git branch name {s.branch!r}")
        if s.auto_push and not s.auto_commit:
            raise ConfigError("git.auto_push requires git.auto_commit")
        return s


@dataclass
class PublishPlan:
    experiment: str
    branch: str
    worktree: Path
    files: list[tuple[str, int]]          # (repo-relative path, size)
    message: str
    push: str | None                      # "remote branch" or None
    problems: list[str] = field(default_factory=list)


def _git(repo: Path, *args, check=True) -> subprocess.CompletedProcess:
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0")
    r = subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True, env=env)
    if check and r.returncode != 0:
        raise PublishError(f"git {' '.join(args)} failed: {r.stderr.strip() or r.stdout.strip()}")
    return r


def result_files(repo: Path, experiment: str) -> list[str]:
    """Explicit repo-relative list of files to publish for an experiment."""
    base = Path("research") / "results" / experiment
    files = [base / f for f in RESULT_FILES if (repo / base / f).is_file()]
    fig = repo / base / "figures"
    if fig.is_dir():
        files += sorted(p.relative_to(repo) for p in fig.iterdir()
                        if p.is_file() and p.suffix in (".png", ".svg"))
    for doc in ("experiment_index.md",):
        if (repo / "research" / doc).is_file():
            files.append(Path("research") / doc)
    return [f.as_posix() for f in files]


def check_files(repo: Path, files: list[str], max_mb: float) -> list[str]:
    problems = []
    if not files:
        problems.append("no result files found (run `lab.py collect` and `lab.py report` first)")
    ignored = set()
    if files:
        r = _git(repo, "check-ignore", "--no-index", "--", *files, check=False)
        ignored = set(r.stdout.split())
    for f in files:
        p = repo / f
        if any(fnmatch.fnmatch(f, g) or fnmatch.fnmatch(Path(f).name, g) for g in FORBIDDEN_GLOBS):
            problems.append(f"{f}: matches forbidden pattern (traces, local state, secrets)")
        if f in ignored:
            problems.append(f"{f}: ignored by .gitignore; refusing to publish")
        if p.is_symlink() or not p.is_file():
            problems.append(f"{f}: not a regular file")
            continue
        size = p.stat().st_size
        if size > max_mb * 1e6:
            problems.append(f"{f}: {size / 1e6:.1f} MB exceeds limit {max_mb} MB")
        with open(p, "rb") as fh:
            if SECRET_RE.search(fh.read()):
                problems.append(f"{f}: contains a credential-like string; refusing to publish")
    return problems


def make_plan(repo: Path, out_root: Path, experiment: str, settings: GitSettings, manifest: dict) -> PublishPlan:
    files = result_files(repo, experiment)
    sizes = [(f, (repo / f).stat().st_size) for f in files if (repo / f).is_file()]
    done, total = manifest.get("jobs_done", "?"), manifest.get("jobs_total", "?")
    src = ((manifest.get("git") or {}).get("commit") or "unknown")[:12]
    msg = (f"results: {experiment} ({done}/{total} jobs, "
           f"{'complete' if manifest.get('complete') else 'INCOMPLETE'})\n\n"
           f"Generated by PrefetchLab from source commit {src}.")
    push = f"{settings.remote} {settings.branch}" if settings.auto_push and settings.remote else None
    plan = PublishPlan(experiment, settings.branch, out_root / "worktrees" / settings.branch.replace("/", "_"),
                       sizes, msg, push, check_files(repo, files, settings.max_file_mb))
    if settings.auto_push and not settings.remote:
        plan.problems.append("git.auto_push is enabled but no remote is configured (lab.local.yaml git.remote)")
    if settings.remote and _git(repo, "remote", "get-url", settings.remote, check=False).returncode != 0:
        plan.problems.append(f"git remote {settings.remote!r} does not exist")
    return plan


def _branch_exists(repo: Path, ref: str) -> bool:
    return _git(repo, "rev-parse", "--verify", "--quiet", ref, check=False).returncode == 0


def ensure_worktree(repo: Path, plan: PublishPlan, remote: str | None) -> Path:
    wt = plan.worktree
    if wt.exists():
        listed = _git(repo, "worktree", "list", "--porcelain").stdout
        if f"worktree {wt.resolve()}" not in listed:
            raise PublishError(f"{wt} exists but is not a registered worktree; remove it manually")
        cur = _git(wt, "branch", "--show-current").stdout.strip()
        if cur != plan.branch:
            raise PublishError(f"worktree {wt} is on {cur!r}, expected {plan.branch!r}")
        if _git(wt, "status", "--porcelain").stdout.strip():
            raise PublishError(f"worktree {wt} has uncommitted changes; inspect it manually")
        return wt
    wt.parent.mkdir(parents=True, exist_ok=True)
    if _branch_exists(repo, f"refs/heads/{plan.branch}"):
        _git(repo, "worktree", "add", str(wt), plan.branch)
    elif remote and _branch_exists(repo, f"refs/remotes/{remote}/{plan.branch}"):
        _git(repo, "worktree", "add", "-b", plan.branch, str(wt), f"{remote}/{plan.branch}")
    else:  # new results branch starting from the current commit (HEAD is not modified)
        _git(repo, "worktree", "add", "-b", plan.branch, str(wt), "HEAD")
    return wt


def publish(repo: Path, plan: PublishPlan, settings: GitSettings, dry_run: bool, log=print) -> dict:
    """Execute (or describe) a publish. Returns a result dict; raises PublishError on refusal."""
    log(f"publish {plan.experiment}: branch {plan.branch}, worktree {plan.worktree}")
    for f, size in plan.files:
        log(f"  stage {f} ({size / 1024:.1f} KB)")
    log(f"  commit message: {plan.message.splitlines()[0]}")
    log(f"  push: {plan.push or 'disabled'} (never forced)")
    if plan.problems:
        for p in plan.problems:
            log(f"  [refused] {p}")
        raise PublishError(f"{len(plan.problems)} problem(s); nothing was committed")
    if dry_run:
        log("dry-run: no worktree created, nothing staged, committed or pushed")
        return {"status": "dry-run"}
    if not settings.auto_commit:
        raise PublishError("git.auto_commit is false in the plan; enable it to publish (or use --dry-run)")
    if not _git(repo, "config", "user.email", check=False).stdout.strip():
        raise PublishError("git user.email is not configured")

    wt = ensure_worktree(repo, plan, settings.remote)
    for f, _ in plan.files:
        dst = wt / f
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(repo / f, dst)
    _git(wt, "add", "--", *[f for f, _ in plan.files])
    if _git(wt, "diff", "--cached", "--quiet", check=False).returncode == 0:
        log("nothing changed since the last publish; no commit created")
        sha = _git(wt, "rev-parse", "HEAD").stdout.strip()
        result = {"status": "unchanged", "commit": sha}
    else:
        _git(wt, "commit", "--quiet", "-m", plan.message)
        sha = _git(wt, "rev-parse", "HEAD").stdout.strip()
        log(f"committed {sha[:12]} on {plan.branch} (worktree only; your working tree is untouched)")
        result = {"status": "committed", "commit": sha}
    if plan.push:
        r = _git(wt, "push", settings.remote, f"{plan.branch}:{plan.branch}", check=False)
        if r.returncode != 0:
            log(f"push failed (local commit kept): {r.stderr.strip().splitlines()[-1] if r.stderr.strip() else r.returncode}")
            result["push"] = "failed"
        else:
            log(f"pushed {plan.branch} to {settings.remote}")
            result["push"] = "ok"
    return result
