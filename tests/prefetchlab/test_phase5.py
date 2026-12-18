"""PrefetchLab Phase 5 tests: git publication (temporary repositories only) and research docs."""

import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from lab.config import ConfigError
from lab.git_manager import GitSettings, PublishError, check_files, make_plan, publish
from lab.research_docs import END, START, ensure_templates, update_experiment_index

EXP = "EXP-T"


def git(cwd, *args):
    r = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True)
    if r.returncode:
        raise RuntimeError(r.stderr)
    return r.stdout.strip()


def make_repo(root: Path) -> Path:
    remote = root / "remote.git"
    git(root, "init", "--bare", "-q", str(remote))
    repo = root / "repo"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    git(repo, "config", "user.email", "test@example.invalid")
    git(repo, "config", "user.name", "Test")
    (repo / ".gitignore").write_text(".prefetchlab/\nlab.local.yaml\n")
    (repo / "src.cc").write_text("int x;\n")
    git(repo, "add", ".gitignore", "src.cc")
    git(repo, "commit", "-q", "-m", "init")
    git(repo, "remote", "add", "fork", str(remote))
    res = repo / "research" / "results" / EXP
    (res / "figures").mkdir(parents=True)
    for f in ("summary.csv", "validation.json", "report.md", "report.html"):
        (res / f).write_text(f"{f}\n")
    (res / "figures" / "a.png").write_bytes(b"\x89PNG fake")
    (res / "figures" / "a.svg").write_text("<svg/>")
    (res / "manifest.json").write_text(json.dumps({
        "generator": "prefetchlab", "experiment": EXP, "jobs_done": 4, "jobs_total": 4, "complete": True,
        "generated": "2026-01-02T03:04:05", "git": {"commit": "abc123def4567890", "dirty": False},
        "plan": {"experiment": {"id": EXP, "name": "test"}}}))
    (repo / "research" / "notes.md").write_text("user notes\n")  # user's uncommitted work
    (repo / "src.cc").write_text("int x; // user edit\n")
    return repo


class TestPublish(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.root = Path(self._t.name)
        self.repo = make_repo(self.root)
        self.out = self.repo / ".prefetchlab"
        self.man = json.loads((self.repo / "research/results" / EXP / "manifest.json").read_text())

    def tearDown(self):
        self._t.cleanup()

    def settings(self, **kw):
        return GitSettings.from_sources({"auto_commit": kw.get("commit", True), "auto_push": kw.get("push", False)},
                                        {"remote": kw.get("remote", "fork")})

    def plan(self, s):
        return make_plan(self.repo, self.out, EXP, s, self.man)

    def snapshot(self):
        return (git(self.repo, "status", "--porcelain"), git(self.repo, "branch", "--show-current"),
                git(self.repo, "rev-parse", "HEAD"), (self.repo / "src.cc").read_text())

    def test_dry_run_changes_nothing(self):
        before = self.snapshot()
        s = self.settings(commit=False)
        res = publish(self.repo, self.plan(s), s, dry_run=True, log=lambda *a: None)
        self.assertEqual(res["status"], "dry-run")
        self.assertEqual(self.snapshot(), before)
        self.assertFalse((self.out / "worktrees").exists())
        self.assertEqual(git(self.repo, "branch", "--list", "prefetchlab-results"), "")

    def test_disabled_refuses(self):
        s = self.settings(commit=False)
        with self.assertRaises(PublishError):
            publish(self.repo, self.plan(s), s, dry_run=False, log=lambda *a: None)

    def test_commit_in_worktree_only_explicit_files(self):
        before = self.snapshot()
        s = self.settings()
        res = publish(self.repo, self.plan(s), s, dry_run=False, log=lambda *a: None)
        self.assertEqual(res["status"], "committed")
        self.assertEqual(self.snapshot(), before)  # user tree, branch, HEAD, edits untouched
        files = set(git(self.repo, "show", "--name-only", "--format=", "prefetchlab-results").split())
        self.assertEqual(files, {f"research/results/{EXP}/{f}" for f in
                                 ("summary.csv", "validation.json", "manifest.json", "report.md",
                                  "report.html", "figures/a.png", "figures/a.svg")})
        self.assertNotIn("research/notes.md", files)
        res2 = publish(self.repo, self.plan(s), s, dry_run=False, log=lambda *a: None)
        self.assertEqual(res2["status"], "unchanged")

    def test_push_and_non_forced_rejection(self):
        s = self.settings(push=True)
        res = publish(self.repo, self.plan(s), s, dry_run=False, log=lambda *a: None)
        self.assertEqual(res["push"], "ok")
        remote = self.root / "remote.git"
        self.assertEqual(git(remote, "rev-parse", "prefetchlab-results"), res["commit"])
        # Someone else advances the remote branch -> our next push must fail, not force.
        other = self.root / "other"
        git(self.root, "clone", "-q", "-b", "prefetchlab-results", str(remote), str(other))
        git(other, "-c", "user.email=o@x.invalid", "-c", "user.name=O", "commit", "-q", "--allow-empty", "-m", "x")
        git(other, "push", "-q", "origin", "prefetchlab-results")
        remote_head = git(remote, "rev-parse", "prefetchlab-results")
        (self.repo / "research/results" / EXP / "summary.csv").write_text("changed\n")
        res2 = publish(self.repo, self.plan(s), s, dry_run=False, log=lambda *a: None)
        self.assertEqual((res2["status"], res2["push"]), ("committed", "failed"))
        self.assertEqual(git(remote, "rev-parse", "prefetchlab-results"), remote_head)
        self.assertEqual(git(self.repo, "rev-parse", "prefetchlab-results"), res2["commit"])  # kept locally

    def test_large_file_and_secret_refused(self):
        res = self.repo / "research/results" / EXP
        (res / "report.html").write_bytes(b"x" * 6_000_001)
        (res / "report.md").write_text("token ghp_" + "A" * 36 + "\n")
        s = self.settings()
        p = self.plan(s)
        self.assertTrue(any("exceeds limit" in x for x in p.problems))
        self.assertTrue(any("credential-like" in x for x in p.problems))
        with self.assertRaises(PublishError):
            publish(self.repo, p, s, dry_run=False, log=lambda *a: None)
        self.assertEqual(git(self.repo, "branch", "--list", "prefetchlab-results"), "")

    def test_ignored_and_forbidden_files(self):
        (self.repo / ".gitignore").write_text(".prefetchlab/\nlab.local.yaml\nresearch/results/*/summary.csv\n")
        (self.repo / "lab.local.yaml").write_text("x: 1\n")
        probs = check_files(self.repo, [f"research/results/{EXP}/summary.csv", "lab.local.yaml"], 5)
        self.assertTrue(any("ignored" in p and "summary.csv" in p for p in probs))
        self.assertTrue(any("forbidden" in p and "lab.local.yaml" in p for p in probs))

    def test_missing_remote_and_settings_validation(self):
        p = make_plan(self.repo, self.out, EXP, self.settings(push=True, remote="nope"), self.man)
        self.assertTrue(any("does not exist" in x for x in p.problems))
        with self.assertRaises(ConfigError):
            GitSettings.from_sources({"auto_commit": False, "auto_push": True}, {})
        with self.assertRaises(ConfigError):
            GitSettings.from_sources({}, {"branch": "-bad"})
        self.assertFalse(GitSettings.from_sources(None, None).auto_commit)


class TestResearchDocs(unittest.TestCase):
    def test_index_preserves_user_text_and_templates(self):
        with tempfile.TemporaryDirectory() as t:
            research = Path(t)
            (research / "x").mkdir()
            repo = make_repo(research / "x")
            rdir = repo / "research"
            (rdir / "experiment_index.md").write_text("# My index\n\nmy notes\n")
            update_experiment_index(rdir)
            text = (rdir / "experiment_index.md").read_text()
            self.assertIn("my notes", text)
            self.assertIn(f"`{EXP}`", text)
            self.assertIn("`abc123def456`", text)
            self.assertIn(f"results/{EXP}/report.md", text)
            self.assertIn("complete (4/4)", text)
            (rdir / "experiment_index.md").write_text(text.replace(END, END + "\ntrailing note"))
            update_experiment_index(rdir)
            text2 = (rdir / "experiment_index.md").read_text()
            self.assertEqual(text2.count(START), 1)
            self.assertIn("trailing note", text2)
            (rdir / "hypotheses.md").write_text("mine\n")
            created = ensure_templates(rdir)
            self.assertEqual([p.name for p in created], ["decisions.md"])
            self.assertEqual((rdir / "hypotheses.md").read_text(), "mine\n")
            self.assertNotIn("## H-1", (rdir / "decisions.md").read_text())


if __name__ == "__main__":
    unittest.main()
