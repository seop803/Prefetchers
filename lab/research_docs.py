"""Research documents: experiment index (auto table) plus hypotheses/decisions templates.

Only the block between the AUTO markers in experiment_index.md is rewritten; everything
else in these files is user-owned and preserved. Templates are created only if missing
and contain no hypotheses or conclusions.
"""

from __future__ import annotations

import json
from pathlib import Path

START = "<!-- prefetchlab:index:start (auto-generated; edits inside are overwritten) -->"
END = "<!-- prefetchlab:index:end -->"

INDEX_HEADER = """# Experiment index

One row per experiment collected by PrefetchLab (`lab.py collect`). The table between
the markers is regenerated automatically; add notes outside the markers.

"""

HYPOTHESES_TEMPLATE = """# Hypotheses

Research hypotheses are written by the researcher. PrefetchLab never adds entries here.
Candidate questions generated from data appear in each experiment's `report.md`
(section 9) and become hypotheses only when copied here deliberately.

Format:

```
## H-<n>: <short title>
- Status: open | supported | refuted | dropped
- Statement: <testable claim>
- Motivation: <observation, with experiment ID and report link>
- Test: <experiment(s) that would support or refute it>
- Result: <experiment ID + summary, once tested>
```
"""

DECISIONS_TEMPLATE = """# Research decisions

Methodology and research-direction decisions, recorded by the researcher. Tooling and
implementation decisions for PrefetchLab are kept in `research_state.md`.

Format:

```
## D-<n>: <decision> (<YYYY-MM-DD>)
- Context: <why a decision was needed>
- Decision: <what was decided>
- Alternatives: <options considered>
- Consequences: <impact on experiments / comparability>
```
"""


def _row(results_root: Path, d: Path) -> str | None:
    try:
        man = json.loads((d / "manifest.json").read_text())
    except (OSError, json.JSONDecodeError):
        return None
    if man.get("generator") != "prefetchlab":
        return None
    plan = man.get("plan") or {}
    exp = plan.get("experiment") or {}
    git = man.get("git") or {}
    sha = (git.get("commit") or "NA")[:12] + ("+dirty" if git.get("dirty") else "")
    status = "complete" if man.get("complete") else "INCOMPLETE"
    date = str(man.get("generated", "NA"))[:10]
    link = f"results/{d.name}/report.md" if (d / "report.md").is_file() else f"results/{d.name}/summary.csv"
    return (f"| `{man.get('experiment', d.name)}` | {exp.get('name', '')} | {date} | {status} "
            f"({man.get('jobs_done', '?')}/{man.get('jobs_total', '?')}) | `{sha}` | [{d.name}]({link}) |")


def update_experiment_index(research_dir: Path) -> Path:
    results_root = research_dir / "results"
    rows = [r for d in sorted(p for p in results_root.iterdir() if p.is_dir())
            if (r := _row(results_root, d))] if results_root.is_dir() else []
    table = ("| ID | Title | Date | Status | Source Git SHA | Results |\n"
             "|---|---|---|---|---|---|\n" + "\n".join(rows))
    block = f"{START}\n{table}\n{END}"
    path = research_dir / "experiment_index.md"
    if path.is_file():
        text = path.read_text(encoding="utf-8")
        if START in text and END in text:
            pre, rest = text.split(START, 1)
            post = rest.split(END, 1)[1]
            text = pre + block + post
        else:
            text = text.rstrip("\n") + "\n\n" + block + "\n"
    else:
        text = INDEX_HEADER + block + "\n"
    path.write_text(text, encoding="utf-8")
    return path


def ensure_templates(research_dir: Path) -> list[Path]:
    created = []
    for name, body in (("hypotheses.md", HYPOTHESES_TEMPLATE), ("decisions.md", DECISIONS_TEMPLATE)):
        p = research_dir / name
        if not p.exists():
            p.write_text(body, encoding="utf-8")
            created.append(p)
    return created
