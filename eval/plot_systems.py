#!/usr/bin/env python3
"""Draw the Milestone 3 comparison figures from eval/compare_systems.py's CSVs.

    eval/output/systems_heatmap.pdf    nDCG@10 per system and need (+ mean)
    eval/output/systems_pr.pdf         11-point P-R curves, four key systems
    eval/output/rerank_cost.pdf        cross-encoder nDCG@10 vs time per query

Needs matplotlib only (no trec_eval, no Solr), so it runs wherever the CSVs are:

    python eval/plot_systems.py

Colours follow a validated categorical order (blue, orange, aqua, violet; every
adjacent pair clears the colour-vision-deficiency separation check). Two of them
are below 3:1 contrast on white, so every series is also labelled directly.
"""

from __future__ import annotations

import argparse
import csv
from collections import defaultdict
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.colors import LinearSegmentedColormap  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "eval" / "output"
QIDS = ["Q1", "Q2", "Q3", "Q4", "Q5"]
NEEDS = {"Q1": "Q1\ncomedy", "Q2": "Q2\nromcom", "Q3": "Q3\nspace", "Q4": "Q4\nFBI",
         "Q5": "Q5\nmafia"}

SERIES = ["#257de0", "#f47230", "#00b894", "#6a4ce2"]  # categorical slots 1-4, fixed order
TEXT, TEXT_2, GRID = "#191919", "#666666", "#e5e5e5"
BLUES = ["#cce3fd", "#9dc8f7", "#6aabf1", "#338ced", "#2370cd", "#1757ac", "#0e3d7e"]

COLUMN = 3.33  # ACM sigconf column width, inches

plt.rcParams.update({
    "font.family": "sans-serif",
    "font.size": 7.5,
    "axes.edgecolor": TEXT_2,
    "axes.labelcolor": TEXT,
    "axes.linewidth": 0.6,
    "xtick.color": TEXT_2,
    "ytick.color": TEXT_2,
    "xtick.labelcolor": TEXT,
    "ytick.labelcolor": TEXT,
    "axes.spines.top": False,
    "axes.spines.right": False,
    "legend.frameon": False,
    "pdf.fonttype": 42,
})


def load(path: Path) -> list[dict]:
    with path.open(encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def heatmap(rows: list[dict], out: Path) -> None:
    """Systems x needs, nDCG@10, plus the mean; one sequential hue."""
    order = ["A", "B", "rewrite_rubric", "semantic", "hyde", "hybrid_rrf", "w_minmax",
             "CE_B100", "CE_W20"]
    table = {(r["system"], r["qid"]): float(r["nDCG@10"]) for r in rows if r["table"] == "headline"}
    labels = {r["system"]: r["label"] for r in rows if r["table"] == "headline"}
    systems = [s for s in order if (s, "mean") in table]
    cols = [*QIDS, "mean"]
    grid = [[table[(s, q)] for q in cols] for s in systems]

    fig, ax = plt.subplots(figsize=(COLUMN, 0.24 * len(systems) + 0.75))
    cmap = LinearSegmentedColormap.from_list("blue", BLUES)
    ax.imshow(grid, cmap=cmap, vmin=0, vmax=1, aspect="auto")
    # 2px surface gaps between cells
    for i in range(len(systems) + 1):
        ax.axhline(i - 0.5, color="white", lw=1.5)
    for j in range(len(cols) + 1):
        ax.axvline(j - 0.5, color="white", lw=1.5 if j != len(cols) - 1 else 3)
    for i, row in enumerate(grid):
        best = {j: max(g[j] for g in grid) for j in range(len(cols))}
        for j, value in enumerate(row):
            ink = "white" if value >= 0.55 else TEXT
            weight = "bold" if abs(value - best[j]) < 5e-4 else "normal"
            ax.text(j, i, f"{value:.2f}", ha="center", va="center", color=ink,
                    fontsize=6.8, fontweight=weight)
    ax.set_xticks(range(len(cols)), [NEEDS.get(q, "Mean\n") for q in cols], fontsize=5.8)
    ax.xaxis.tick_top()
    ax.set_yticks(range(len(systems)), [labels[s] for s in systems])
    ax.tick_params(length=0)
    for spine in ax.spines.values():
        spine.set_visible(False)
    fig.tight_layout(pad=0.3)
    fig.savefig(out, bbox_inches="tight", pad_inches=0.02)
    plt.close(fig)


def pr_curves(rows: list[dict], labels: dict[str, str], out: Path) -> None:
    keys = ["B", "semantic", "w_minmax", "CE_B100"]
    curves = defaultdict(list)
    for r in rows:
        if r["qid"] == "mean" and r["system"] in keys:
            curves[r["system"]].append((float(r["recall"]), float(r["precision"])))
    fig, ax = plt.subplots(figsize=(COLUMN, 2.2))
    ends = []
    for colour, key in zip(SERIES, keys):
        if key not in curves:
            continue
        xs, ys = zip(*sorted(curves[key]))
        ax.plot(xs, ys, color=colour, lw=1.6, marker="o", ms=3.2,
                markeredgecolor="white", markeredgewidth=0.6, label=labels[key])
        ends.append((ys[2], labels[key], colour))
    ax.set_xlim(0, 1)
    ax.set_ylim(0, 1.02)
    ax.set_xlabel("Recall (pooled, top 20)")
    ax.set_ylabel("Interpolated precision")
    ax.grid(axis="y", color=GRID, lw=0.5)
    ax.legend(loc="upper right", fontsize=6.8, handlelength=1.6)
    fig.tight_layout(pad=0.3)
    fig.savefig(out, bbox_inches="tight", pad_inches=0.02)
    plt.close(fig)


def first_stage_seconds(path: Path) -> dict[str, float]:
    """Measured first-stage time per query (scripts/time_first_stage.py), 0 if missing."""
    if not path.exists():
        return {"B": 0.0, "w_minmax": 0.0}
    mean = next(r for r in load(path) if r["qid"] == "mean")
    return {"B": float(mean["lexical_ms"]) / 1000, "w_minmax": float(mean["hybrid_ms"]) / 1000}


def rerank_cost(rows: list[dict], first: dict[str, float], out: Path) -> None:
    """nDCG@10 against total time per query; hue = first stage, marker/dash = model."""
    means = {r["system"]: r for r in rows if r["qid"] == "mean"}
    stages = [("B", "CE_B", "CE12_B", SERIES[0], "First stage B"),
              ("w_minmax", "CE_W", "CE12_W", SERIES[1], "First stage hybrid")]
    models = [("", "MiniLM-L-6", "-", "o"), ("12", "MiniLM-L-12", "--", "s")]
    fig, ax = plt.subplots(figsize=(COLUMN, 2.6))
    longest = 0.0
    for base, l6, l12, colour, stage in stages:
        for tag, model, dash, marker in models:
            prefix = l12 if tag else l6
            points = [(first[base], float(means[base]["nDCG@10"]))]
            depths = []
            for depth in (20, 50, 100):
                row = means.get(f"{prefix}{depth}")
                if row and row["latency_ms"]:
                    points.append((first[base] + float(row["latency_ms"]) / 1000,
                                   float(row["nDCG@10"])))
                    depths.append(depth)
            if len(points) == 1:
                continue
            xs, ys = zip(*points)
            longest = max(longest, *xs)
            ax.plot(xs, ys, color=colour, ls=dash, lw=1.4, marker=marker, ms=4,
                    markeredgecolor="white", markeredgewidth=0.6, label=f"{stage}, {model}")
            if not tag:
                for (x, y), depth in zip(points[1:], depths):
                    above = colour == SERIES[0]
                    ax.annotate(f"k={depth}", (x, y), textcoords="offset points",
                                xytext=(0, 5) if above else (5, -2),
                                ha="center" if above else "left",
                                va="bottom" if above else "top", fontsize=6.2, color=TEXT_2)
    ax.axhline(float(means["w_minmax"]["nDCG@10"]), color=TEXT_2, lw=0.6, ls=":")
    ax.text(longest / 2, float(means["w_minmax"]["nDCG@10"]) + 0.003, "hybrid, no rerank",
            fontsize=6.2, color=TEXT_2, va="bottom", ha="center")
    ax.set_xlabel("Time per query, first stage + rerank (s, CPU)")
    ax.set_ylabel("nDCG@10")
    ax.set_xlim(-0.5, longest + 1.5)
    low = ax.get_ylim()[0]
    ax.set_ylim(low - 0.015, None)
    ax.grid(axis="y", color=GRID, lw=0.5)
    ax.legend(loc="upper center", bbox_to_anchor=(0.5, -0.2), fontsize=6.3,
              handlelength=2.2, ncol=2, columnspacing=1.0)
    fig.tight_layout(pad=0.3)
    fig.savefig(out, bbox_inches="tight", pad_inches=0.02)
    plt.close(fig)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", type=Path, default=OUT)
    parser.add_argument("--png", type=Path, help="also save PNG previews to this directory")
    args = parser.parse_args()
    if args.png:
        args.png.mkdir(parents=True, exist_ok=True)
        save = plt.Figure.savefig

        def savefig(fig, path, *a, **k):
            save(fig, path, *a, **k)
            save(fig, args.png / Path(path).with_suffix(".png").name, *a, dpi=300, **k)
        plt.Figure.savefig = savefig
    systems = load(args.out / "systems.csv")
    labels = {r["system"]: r["label"] for r in systems if r["table"] == "headline"}
    heatmap(systems, args.out / "systems_heatmap.pdf")
    pr_curves(load(args.out / "systems_pr.csv"), labels, args.out / "systems_pr.pdf")
    rerank_cost(systems, first_stage_seconds(args.out / "first_stage_latency.csv"),
                args.out / "rerank_cost.pdf")
    for name in ("systems_heatmap.pdf", "systems_pr.pdf", "rerank_cost.pdf"):
        print(f"wrote {args.out / name}")


if __name__ == "__main__":
    main()
