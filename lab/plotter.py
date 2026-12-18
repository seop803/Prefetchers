"""Figures for a PrefetchLab report (matplotlib, Agg backend). PNG + SVG, deterministic."""

from __future__ import annotations

from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.colors import TwoSlopeNorm  # noqa: E402

from .analyzer import BASELINE, LEVELS, Analysis  # noqa: E402

# Okabe-Ito (colour-blind safe). Fixed per prefetcher across every figure.
PREFETCHER_COLORS = {
    "no": "#7F7F7F", "next_line": "#E69F00", "stride": "#56B4E9", "ampm": "#009E73",
    "spp": "#CC79A7", "bop": "#0072B2",
}
_EXTRA = ["#D55E00", "#F0E442", "#000000", "#999933", "#882255"]

STYLE = {
    "font.size": 9, "axes.titlesize": 10, "axes.labelsize": 9, "legend.fontsize": 8,
    "xtick.labelsize": 8, "ytick.labelsize": 8, "axes.spines.top": False,
    "axes.spines.right": False, "axes.grid": True, "grid.alpha": 0.3, "grid.linewidth": 0.5,
    "figure.dpi": 100, "savefig.bbox": "tight", "svg.hashsalt": "prefetchlab",
    "font.family": "DejaVu Sans",
}


def color(pf: str, order: list[str]) -> str:
    if pf in PREFETCHER_COLORS:
        return PREFETCHER_COLORS[pf]
    unknown = [p for p in order if p not in PREFETCHER_COLORS]
    return _EXTRA[unknown.index(pf) % len(_EXTRA)] if pf in unknown else "#444444"


def _save(fig, out: Path, name: str) -> str:
    fig.savefig(out / f"{name}.png", dpi=200, metadata={"Software": None})
    fig.savefig(out / f"{name}.svg", metadata={"Date": None, "Creator": None})
    plt.close(fig)
    return name


def _short(wl: str) -> str:
    return wl.split("-")[0]


def plot_all(a: Analysis, out: Path) -> dict:
    """Render every figure that has data. Returns {key: (name, caption)}."""
    out.mkdir(parents=True, exist_ok=True)
    figs = {}
    with plt.rc_context(STYLE):
        for key, fn in (("speedup_bars", _speedup_bars), ("geomean", _geomean_bars),
                        ("ipc_heatmap", _ipc_heatmap), ("mpki_heatmap", _mpki_heatmap),
                        ("acc_cov", _acc_cov), ("acc_timely", _acc_timely),
                        ("timely_speedup", _timely_speedup), ("traffic_speedup", _traffic_speedup)):
            res = fn(a, out)
            if res:
                figs[key] = res
    return figs


def _points(a: Analysis, x: str, y: str, xfn=None, yfn=None):
    pts = {}
    skipped = 0
    for p in a.prefetchers:
        for wl in a.workloads:
            r = a.cell.get((p, wl))
            if not r:
                continue
            xv = xfn(p, wl) if xfn else r.get(x)
            yv = yfn(p, wl) if yfn else r.get(y)
            if xv is None or yv is None:
                skipped += 1
                continue
            pts.setdefault(p, []).append((xv, yv, wl))
    return pts, skipped


def _scatter(a, out, name, x, y, xlabel, ylabel, title, xfn=None, yfn=None, hline=None, vline=None):
    pts, skipped = _points(a, x, y, xfn, yfn)
    if not pts:
        return None
    fig, ax = plt.subplots(figsize=(4.6, 3.4))
    for p in a.prefetchers:
        if p in pts:
            xs, ys, _ = zip(*pts[p])
            ax.scatter(xs, ys, s=28, color=color(p, a.prefetchers), label=p, edgecolor="white",
                       linewidth=0.5, zorder=3)
    if hline is not None:
        ax.axhline(hline, color="#333333", lw=0.8, ls="--", zorder=1)
    if vline is not None:
        ax.axvline(vline, color="#333333", lw=0.8, ls="--", zorder=1)
    ax.set_xlabel(xlabel)
    ax.set_ylabel(ylabel)
    ax.set_title(title)
    ax.legend(frameon=False, loc="best")
    n = sum(len(v) for v in pts.values())
    cap = f"{title}. One point per (prefetcher, workload); n={n}" + (
        f", {skipped} point(s) omitted (NA value)." if skipped else ".")
    return _save(fig, out, name), cap


def _speedup_bars(a: Analysis, out):
    wls = [w for w in a.workloads if any((p, w) in a.cell for p in a.prefetchers)]
    if not wls or not a.prefetchers:
        return None
    n = len(a.prefetchers)
    width = 0.8 / n
    fig, ax = plt.subplots(figsize=(max(5.0, 1.0 * len(wls) + 1.5), 3.2))
    for i, p in enumerate(a.prefetchers):
        xs, ys = [], []
        for j, w in enumerate(wls):
            r = a.cell.get((p, w))
            if r and r.get("speedup") is not None:
                xs.append(j - 0.4 + width * (i + 0.5))
                ys.append(r["speedup"])
        ax.bar(xs, ys, width=width, color=color(p, a.prefetchers), label=p, zorder=3)
    ax.axhline(1.0, color="#333333", lw=0.8, zorder=4)
    ax.set_xticks(range(len(wls)))
    ax.set_xticklabels([_short(w) for w in wls])
    ax.set_ylabel(f"IPC speedup over '{BASELINE}'")
    ax.set_title("IPC speedup per workload")
    ax.grid(axis="x", visible=False)
    ax.legend(frameon=False, ncol=min(n, 6), loc="upper center", bbox_to_anchor=(0.5, -0.12))
    return _save(fig, out, "speedup_bars"), (
        "IPC speedup of each prefetcher normalized to the no-prefetch baseline of the same "
        "workload. Missing bars are excluded or incomplete jobs.")


def _geomean_bars(a: Analysis, out):
    vals = [(p, a.geomean_speedup.get(p)) for p in a.prefetchers if a.geomean_speedup.get(p) is not None]
    if not vals:
        return None
    fig, ax = plt.subplots(figsize=(max(3.5, 0.7 * len(vals) + 1.5), 3.0))
    ax.bar(range(len(vals)), [v for _, v in vals], color=[color(p, a.prefetchers) for p, _ in vals],
           width=0.6, zorder=3)
    for i, (_, v) in enumerate(vals):
        ax.text(i, v, f"{v:.3f}", ha="center", va="bottom", fontsize=7)
    ax.axhline(1.0, color="#333333", lw=0.8, zorder=4)
    ax.set_xticks(range(len(vals)))
    ax.set_xticklabels([p for p, _ in vals])
    ax.set_ylabel("Geometric mean speedup")
    ax.set_title(f"Geomean speedup ({len(a.geo_workloads)} workloads)")
    ax.grid(axis="x", visible=False)
    return _save(fig, out, "geomean_speedup"), (
        f"Geometric mean IPC speedup over the common workload set "
        f"({', '.join(_short(w) for w in a.geo_workloads)}).")


def _heat(ax, data, rows, cols, center, fmt, cmap="RdBu", span=None):
    flat = [v for row in data for v in row if v is not None]
    if not flat:
        return None
    if span is None:
        span = max(max(abs(v - center) for v in flat), 1e-9)
    norm = TwoSlopeNorm(vcenter=center, vmin=center - span, vmax=center + span)
    masked = [[float("nan") if v is None else v for v in row] for row in data]
    cm = matplotlib.colormaps[cmap].copy()
    cm.set_bad("#D9D9D9")  # NA cells grey, distinct from the white centre
    im = ax.imshow(masked, cmap=cm, norm=norm, aspect="auto")
    ax.set_xticks(range(len(cols)))
    ax.set_xticklabels(cols, rotation=30, ha="right")
    ax.set_yticks(range(len(rows)))
    ax.set_yticklabels(rows)
    ax.grid(False)
    for i, row in enumerate(data):
        for j, v in enumerate(row):
            txt = "NA" if v is None else fmt(v)
            dark = v is not None and abs(norm(v) - 0.5) > 0.3
            ax.text(j, i, txt, ha="center", va="center", fontsize=7, color="white" if dark else "black")
    return im


def _ipc_heatmap(a: Analysis, out):
    rows = [BASELINE] + a.prefetchers
    wls = a.workloads
    data = [[(a.cell[(p, w)].get("speedup") if (p, w) in a.cell else None) for w in wls] for p in rows]
    fig, ax = plt.subplots(figsize=(max(4.5, 0.9 * len(wls) + 1.5), 0.4 * len(rows) + 1.4))
    im = _heat(ax, data, rows, [_short(w) for w in wls], 1.0, lambda v: f"{v:.2f}")
    if im is None:
        plt.close(fig)
        return None
    fig.colorbar(im, ax=ax, fraction=0.04, pad=0.02, label="IPC / IPC(no)")
    ax.set_title("Normalized IPC")
    return _save(fig, out, "ipc_heatmap"), "IPC normalized to the no-prefetch baseline (1.0 = baseline). NA = excluded."


def _mpki_heatmap(a: Analysis, out):
    if not a.mpki_reduction:
        return None
    wls = a.workloads
    fig, axes = plt.subplots(1, len(LEVELS), figsize=(max(9.0, 2.6 * len(wls)), 0.4 * len(a.prefetchers) + 1.6),
                             sharey=True)
    ims = []
    allv = [v for v in a.mpki_reduction.values() if v is not None]
    span = max(max((abs(v) for v in allv), default=0.0), 1e-9)  # one shared scale for all panels
    for ax, lv in zip(axes, LEVELS):
        data = [[a.mpki_reduction.get((p, w, lv)) for w in wls] for p in a.prefetchers]
        im = _heat(ax, data, a.prefetchers, [_short(w) for w in wls], 0.0, lambda v: f"{v * 100:.0f}%",
                   cmap="RdBu", span=span)
        ax.set_title(f"{lv.upper()} MPKI reduction")
        ims.append(im)
    if all(im is None for im in ims):
        plt.close(fig)
        return None
    fig.colorbar(next(im for im in ims if im is not None), ax=list(axes), fraction=0.02, pad=0.01,
                 label="(MPKI(no) - MPKI) / MPKI(no)")
    return _save(fig, out, "mpki_reduction_heatmap"), (
        "Relative demand MPKI reduction vs the no-prefetch baseline per cache level; negative "
        "(red) = more demand misses per kilo-instruction than baseline. All panels share one colour scale.")


def _acc_cov(a, out):
    return _scatter(a, out, "accuracy_vs_coverage", "l2c_coverage", "accuracy", "L2C coverage",
                    "L2C prefetch accuracy", "Accuracy vs coverage", vline=0.0)


def _acc_timely(a, out):
    return _scatter(a, out, "accuracy_vs_timeliness", "timeliness", "accuracy", "L2C timeliness",
                    "L2C prefetch accuracy", "Accuracy vs timeliness")


def _timely_speedup(a, out):
    return _scatter(a, out, "timeliness_vs_speedup", "timeliness", "speedup", "L2C timeliness",
                    "IPC speedup", "Timeliness vs speedup", hline=1.0)


def _traffic_speedup(a, out):
    if not a.traffic_available:
        return None
    return _scatter(a, out, "traffic_vs_speedup", None, "speedup", "DRAM request overhead per instruction",
                    "IPC speedup", "DRAM traffic overhead vs speedup",
                    xfn=lambda p, w: a.traffic_overhead.get((p, w)), hline=1.0, vline=0.0)
