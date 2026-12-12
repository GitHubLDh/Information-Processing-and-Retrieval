#!/usr/bin/env python3
"""Score every system with the shared trec_eval script and write the comparison.

One command produces every number and table the Milestone 3 results discussion
uses, all from ``scripts/trec_eval_run.py`` (same qrels, same depth-20 cut,
same measures), so no table in the report can drift from another:

    eval/output/systems.csv               per-need and mean rows, every run
    eval/output/systems_pr.csv            11-point interpolated P-R, headline runs
    eval/output/systems.md                readable tables (headline, per need,
                                          cross-encoder, ablations)
    eval/output/systems_table.tex         headline systems, mean over the needs
    eval/output/systems_per_need_table.tex  nDCG@10 and Recall@20 per need
    eval/output/rerank_table.tex          cross-encoder depth x model x latency
    eval/output/relevance_strings_table.tex  top-10 R/N strings per need

Plots are drawn from these CSVs by ``eval/plot_systems.py``, which needs
matplotlib but not trec_eval.

    python3 eval/compare_systems.py              # trec_eval v10.0 on PATH
    python3 eval/compare_systems.py --threshold 2

Runs that do not exist are skipped with a note, so the script also works
before an optional ablation (e.g. the MiniLM-L-12 reranker) has been run.
"""

from __future__ import annotations

import argparse
import csv
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
for candidate in (ROOT, ROOT / "scripts", ROOT / "eval"):
    if str(candidate) not in sys.path:
        sys.path.insert(0, str(candidate))

import common  # noqa: E402
import metrics as trec_metrics  # noqa: E402
import trec_eval_run  # noqa: E402

OUT = common.REPORTS_DIR
MEASURES = ("P@5", "P@10", "AP", "nDCG@10", "Recall@20", "MRR@10")

# (run, label, group). Headline runs are pooled and judged to depth 20 in
# eval/pool_m3.py, so every measure is reported for them.
HEADLINE = [
    ("A", "A: eDisMax (M2)", "lexical"),
    ("B", "B: overview rerank (M2)", "lexical"),
    ("rewrite_rubric", "B + rubric rewriting", "lexical"),
    ("semantic", "Semantic (passages)", "semantic"),
    ("hyde", "HyDE", "semantic"),
    ("hybrid_rrf", "Hybrid, RRF", "hybrid"),
    ("w_minmax", "Hybrid, weighted", "hybrid"),
    ("hybrid_wordnet", "Hybrid + WordNet", "hybrid"),
    ("CE_B20", "B + CE@20", "rerank"),
    ("CE_B100", "B + CE@100", "rerank"),
    ("CE_W20", "Hybrid + CE@20", "rerank"),
    ("CE_W100", "Hybrid + CE@100", "rerank"),
]
# Cross-encoder grid: first stage x model x rerank depth.
RERANK = [
    (f"{prefix}{depth}", first, model, depth)
    for prefix, first, model in (
        ("CE_B", "B", "MiniLM-L-6"),
        ("CE12_B", "B", "MiniLM-L-12"),
        ("CE_W", "Hybrid", "MiniLM-L-6"),
        ("CE12_W", "Hybrid", "MiniLM-L-12"),
    )
    for depth in (20, 50, 100)
]
TEX_RERANK_DEPTHS = (20, 100)  # the LaTeX table; k=50 stays in systems.md and the CSV
RERANK_BASE = {"B": "B", "Hybrid": "w_minmax"}
# Measured first-stage time per query (scripts/time_first_stage.py), so the
# reranking cost is compared with the query it is added to.
FIRST_STAGE_LATENCY = common.REPORTS_DIR / "first_stage_latency.csv"
FIRST_STAGE_COLUMN = {"B": "lexical_ms", "Hybrid": "hybrid_ms"}


def first_stage_ms() -> dict[str, float | None]:
    """Mean first-stage ms per query for B and the hybrid, if it was measured."""
    if not FIRST_STAGE_LATENCY.exists():
        print(f"note: {FIRST_STAGE_LATENCY.name} not found; run scripts/time_first_stage.py "
              "for first-stage times")
        return {first: None for first in FIRST_STAGE_COLUMN}
    with FIRST_STAGE_LATENCY.open(encoding="utf-8") as handle:
        mean = next(r for r in csv.DictReader(handle) if r["qid"] == "mean")
    return {first: float(mean[col]) for first, col in FIRST_STAGE_COLUMN.items()}


def seconds(value_ms: float | None) -> str:
    if value_ms is None:
        return ""
    value = value_ms / 1000
    return f"{value:.2f}" if value < 1 else f"{value:.1f}"
# Ablations pooled only to depth 10: report P@5, P@10, nDCG@10 and MRR@10.
ABLATION = [
    ("chunk_whole", "One vector per film (truncated)", "representation"),
    ("chunk_avg", "One vector per film (mean of passages)", "representation"),
    ("chunk_passages", "Passage vectors (exact search)", "representation"),
    ("semantic", "Passages, best-passage score", "pooling"),
    ("semantic_avg", "Passages, mean score", "pooling"),
    ("semantic_sum", "Passages, summed score", "pooling"),
    ("w_minmax", "Weighted, min-max", "fusion"),
    ("w_zscore", "Weighted, z-score", "fusion"),
    ("w_none", "Weighted, raw scores", "fusion"),
    ("hybrid_rrf", "Reciprocal rank fusion", "fusion"),
]
ABLATION_MEASURES = ("P@5", "P@10", "nDCG@10", "MRR@10")
ABLATION_DEPTH = 10


def latency_ms(run: str) -> float | None:
    """Mean per-query time saved alongside a run, when the run recorded one.

    Cross-encoder runs record the rerank time (passage cutting + inference);
    the first stage they rerank is a saved run, so it is not part of it.
    """
    values = []
    for qid in common.QIDS:
        path = common.RUNS_DIR / f"{run}_{qid}.json"
        if not path.exists():
            return None
        saved = json.loads(path.read_text(encoding="utf-8"))
        value = saved.get("rerank_ms", saved.get("latency_ms"))
        if value is None:
            return None
        values.append(float(value))
    return sum(values) / len(values)


def pr_points(run_path: Path, qrels_path: Path, threshold: int, cutoff: int) -> dict[str, list[float]]:
    """trec_eval's 11-point interpolated precision, per need and mean."""
    rows = trec_eval_run.read_run(run_path, cutoff)
    with tempfile.TemporaryDirectory(prefix="pri-pr-") as tmp:
        cut = Path(tmp) / run_path.name
        cut.write_text("".join(" ".join(r) + "\n" for r in rows), encoding="utf-8")
        done = subprocess.run(
            [shutil.which("trec_eval"), "-q", "-l", str(threshold), "-m", "iprec_at_recall",
             str(qrels_path), str(cut)],
            capture_output=True, text=True)
    parsed = trec_metrics.parse_trec_eval(done.stdout)
    curves = {
        qid: [parsed.get(m, {}).get(qid, 0.0) for m in trec_metrics.PR_MEASURES]
        for qid in common.QIDS
    }
    curves["mean"] = [sum(curves[q][i] for q in common.QIDS) / len(common.QIDS)
                      for i in range(len(trec_metrics.PR_MEASURES))]
    return curves


def fmt(value: float | None) -> str:
    return "" if value is None else f"{value:.3f}"


def best_in(rows: list[dict], measure: str) -> float:
    return max(r["mean"][measure] for r in rows)


def tex_escape(text: str) -> str:
    return text.replace("&", r"\&").replace("%", r"\%").replace("_", r"\_")


def tex_cell(value: float, best: float) -> str:
    cell = f"{value:.3f}"
    return rf"\textbf{{{cell}}}" if abs(value - best) < 5e-4 else cell


def write_tex_headline(rows: list[dict], path: Path, threshold: int) -> None:
    measures = ("P@5", "P@10", "MAP", "nDCG@10", "Recall@20")
    key = {"MAP": "AP"}
    best = {m: best_in(rows, key.get(m, m)) for m in measures}
    lines = [
        "% Generated by eval/compare_systems.py -- do not edit by hand.",
        r"\begin{table}[t]",
        r"\centering",
        rf"\caption{{All systems, Milestone~3 pool (depth 20, rel~$\geq$~{threshold}, "
        r"mean of five needs). CE@$k$: cross-encoder over the top $k$. Best in bold.}",
        r"\label{tab:systems}",
        r"\small",
        r"\setlength{\tabcolsep}{2.5pt}",
        r"\begin{tabular}{lrrrrr}",
        r"\hline",
        "System & " + " & ".join(measures) + r" \\",
        r"\hline",
    ]
    group = None
    for row in rows:
        if group is not None and row["group"] != group:
            lines.append(r"\hline")
        group = row["group"]
        cells = [tex_cell(row["mean"][key.get(m, m)], best[m]) for m in measures]
        lines.append(f"{tex_escape(row['label'])} & " + " & ".join(cells) + r" \\")
    lines += [r"\hline", r"\end{tabular}", r"\end{table}", ""]
    path.write_text("\n".join(lines), encoding="utf-8")


def write_tex_per_need(rows: list[dict], path: Path) -> None:
    qids = common.QIDS
    lines = [
        "% Generated by eval/compare_systems.py -- do not edit by hand.",
        r"\begin{table}[t]",
        r"\centering",
        r"\caption{nDCG@10 and Recall@20 per information need. "
        r"Best value per need in bold.}",
        r"\label{tab:systems-per-need}",
        r"\small",
        r"\setlength{\tabcolsep}{3pt}",
        r"\begin{tabular}{l" + "r" * len(qids) + "|" + "r" * len(qids) + "}",
        r"\hline",
        r" & \multicolumn{%d}{c|}{nDCG@10} & \multicolumn{%d}{c}{Recall@20} \\" % (len(qids), len(qids)),
        "System & " + " & ".join(qids) + " & " + " & ".join(qids) + r" \\",
        r"\hline",
    ]
    best = {(q, m): max(r["per_query"][q][m] for r in rows)
            for q in qids for m in ("nDCG@10", "Recall@20")}
    for row in rows:
        cells = [tex_cell(row["per_query"][q][m], best[(q, m)])
                 for m in ("nDCG@10", "Recall@20") for q in qids]
        lines.append(f"{tex_escape(row['label'])} & " + " & ".join(cells) + r" \\")
    lines += [r"\hline", r"\end{tabular}", r"\end{table}", ""]
    path.write_text("\n".join(lines), encoding="utf-8")


def write_tex_rerank(rows: list[dict], bases: dict[str, dict], first_ms: dict, path: Path) -> None:
    lines = [
        "% Generated by eval/compare_systems.py -- do not edit by hand.",
        r"\begin{table}[t]",
        r"\centering",
        r"\caption{Cross-encoder reranking by first stage, model and depth $k$. "
        r"Time is the mean per query on a laptop CPU: the first stage alone "
        r"(\emph{none}), or first stage plus reranking.}",
        r"\label{tab:rerank}",
        r"\small",
        r"\setlength{\tabcolsep}{3pt}",
        r"\begin{tabular}{llrrrrr}",
        r"\hline",
        r"First stage & Model & $k$ & nDCG@10 & MAP & R@20 & s/query \\",
        r"\hline",
    ]
    first = None
    for row in (r for r in rows if r["depth"] in TEX_RERANK_DEPTHS):
        if row["first"] != first:
            if first is not None:
                lines.append(r"\hline")
            first = row["first"]
            base = bases[first]
            lines.append(
                f"{tex_escape(first)} & none & -- & {base['mean']['nDCG@10']:.3f} & "
                f"{base['mean']['AP']:.3f} & {base['mean']['Recall@20']:.3f} & "
                f"{seconds(first_ms[first]) or '--'} \\\\")
        lines.append(
            f" & {row['model'].replace('MiniLM-', '')} & {row['depth']} & {row['mean']['nDCG@10']:.3f} & "
            f"{row['mean']['AP']:.3f} & {row['mean']['Recall@20']:.3f} & {seconds(row['total'])} \\\\")
    lines += [r"\hline", r"\end{tabular}", r"\end{table}", ""]
    path.write_text("\n".join(lines), encoding="utf-8")


# Systems whose top-10 relevance strings go in the report (run, column label).
STRING_SYSTEMS = [("B", "Setup B"), ("semantic", "Semantic"), ("w_minmax", "Hybrid"),
                  ("CE_W20", "Hybrid+CE")]
STRING_DEPTH = 10


def relevance_strings(run: str, qrels: dict[str, dict[str, int]], threshold: int,
                      depth: int = STRING_DEPTH) -> dict[str, str]:
    """Per need, the top ``depth`` as R (grade >= threshold), N (judged below) or ? (unjudged)."""
    rows = trec_eval_run.read_run(common.RUNS_DIR / f"{run}.run", depth)
    ranked: dict[str, list[tuple[int, str]]] = {}
    for qid, _, docid, rank, _, _ in rows:
        ranked.setdefault(qid, []).append((int(rank), docid))
    out = {}
    for qid in common.QIDS:
        grades = qrels.get(qid, {})
        marks = []
        for _, docid in sorted(ranked.get(qid, [])):
            grade = grades.get(docid)
            marks.append("?" if grade is None else "R" if grade >= threshold else "N")
        out[qid] = "".join(marks)
    return out


def write_tex_relevance_strings(qrels: dict, threshold: int, path: Path) -> dict[str, dict[str, str]]:
    strings = {run: relevance_strings(run, qrels, threshold) for run, _ in STRING_SYSTEMS
               if (common.RUNS_DIR / f"{run}.run").exists()}
    labels = [label for run, label in STRING_SYSTEMS if run in strings]
    lines = [
        "% Generated by eval/compare_systems.py -- do not edit by hand.",
        r"\begin{table}[t]",
        r"\centering",
        rf"\caption{{Relevance of each system's top {STRING_DEPTH} per need, in rank order: "
        rf"R relevant (grade~$\geq$~{threshold}), N not relevant. Hybrid+CE is the hybrid with "
        r"its top 20 reranked by the cross-encoder.}",
        r"\label{tab:relevance-strings}",
        r"\small",
        r"\setlength{\tabcolsep}{3pt}",
        r"\begin{tabular}{l" + "l" * len(labels) + "}",
        r"\hline",
        "Need & " + " & ".join(labels) + r" \\",
        r"\hline",
    ]
    for qid in common.QIDS:
        cells = [rf"\texttt{{{strings[run][qid]}}}" for run, _ in STRING_SYSTEMS if run in strings]
        lines.append(f"{qid} & " + " & ".join(cells) + r" \\")
    lines += [r"\hline", r"\end{tabular}", r"\end{table}", ""]
    path.write_text("\n".join(lines), encoding="utf-8")
    return strings


def md_table(rows: list[dict], measures: tuple[str, ...], extra: tuple[str, ...] = ()) -> list[str]:
    head = ["System", *measures, *extra]
    lines = ["| " + " | ".join(head) + " |", "|---" + "|---:" * (len(head) - 1) + "|"]
    for row in rows:
        cells = [fmt(row["mean"][m]) for m in measures]
        if "first stage (s)" in extra:
            cells.append(seconds(row.get("first_ms")))
        if "rerank (s)" in extra:
            cells.append(seconds(row.get("latency")))
        if "total (s)" in extra:
            cells.append(seconds(row.get("total")))
        if "unjudged" in extra:
            cells.append(str(row["mean"]["unjudged"]))
        lines.append(f"| {row['label']} | " + " | ".join(cells) + " |")
    return lines


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--qrels", type=Path, default=common.DEFAULT_QRELS)
    parser.add_argument("--threshold", type=int, default=1, choices=[1, 2])
    parser.add_argument("--cutoff", type=int, default=trec_eval_run.DEFAULT_CUTOFF)
    parser.add_argument("--out", type=Path, default=OUT)
    args = parser.parse_args()
    if not shutil.which("trec_eval"):
        raise SystemExit("trec_eval v10.0 must be on PATH (see eval/README.md)")

    qrels = common.load_qrels(args.qrels)
    args.out.mkdir(parents=True, exist_ok=True)
    scored: dict[str, dict] = {}
    curves: dict[str, dict[str, list[float]]] = {}

    with tempfile.TemporaryDirectory() as tmp:
        qrels_path = Path(tmp) / "qrels.trec"
        trec_eval_run.write_qrels(qrels, qrels_path)

        def score(run: str, cutoff: int = args.cutoff) -> dict | None:
            if (run, cutoff) in scored:
                return scored[(run, cutoff)]
            path = common.RUNS_DIR / f"{run}.run"
            if not path.exists():
                print(f"note: {path.relative_to(ROOT)} not found, skipped")
                return None
            scored[(run, cutoff)] = trec_eval_run.evaluate_run(path, qrels_path, args.threshold, cutoff)
            return scored[(run, cutoff)]

        headline, rerank, ablation = [], [], []
        for run, label, group in HEADLINE:
            if (result := score(run)) is not None:
                headline.append({"run": run, "label": label, "group": group,
                                 "latency": latency_ms(run), **result})
                curves[run] = pr_points(common.RUNS_DIR / f"{run}.run", qrels_path,
                                        args.threshold, args.cutoff)
        for run, first, model, depth in RERANK:
            if (result := score(run)) is not None:
                rerank.append({"run": run, "label": f"{first} + {model} CE@{depth}",
                               "group": "rerank", "first": first, "model": model,
                               "depth": depth, "latency": latency_ms(run), **result})
        # Ablations are pooled to depth 10, so they are cut there: the rank-10
        # measures are unchanged and the unjudged count refers to the judged depth.
        for run, label, group in ABLATION:
            if (result := score(run, ABLATION_DEPTH)) is not None:
                ablation.append({"run": run, "label": label, "group": group,
                                 "latency": latency_ms(run), **result})
        bases = {first: score(run) for first, run in RERANK_BASE.items()}

    first_ms = first_stage_ms()
    for row in rerank:
        row["first_ms"] = first_ms[row["first"]]
        row["total"] = (None if row["latency"] is None or row["first_ms"] is None
                        else row["latency"] + row["first_ms"])

    # systems.csv: one row per run x (need | mean)
    csv_path = args.out / "systems.csv"
    seen = set()
    with csv_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["system", "label", "group", "table", "qid", *MEASURES, "unjudged", "latency_ms"])
        for table, rows in (("headline", headline), ("rerank", rerank), ("ablation", ablation)):
            for row in rows:
                if (row["run"], table) in seen:
                    continue
                seen.add((row["run"], table))
                for qid in [*common.QIDS, "mean"]:
                    values = row["per_query"][qid] if qid != "mean" else row["mean"]
                    writer.writerow([row["run"], row["label"], row["group"], table, qid,
                                     *(f"{values[m]:.4f}" for m in MEASURES), values["unjudged"],
                                     "" if row["latency"] is None else f"{row['latency']:.1f}"])

    with (args.out / "systems_pr.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["system", "qid", "recall", "precision"])
        for run, by_qid in curves.items():
            for qid, values in by_qid.items():
                for level, value in zip(trec_metrics.PR_LEVELS, values):
                    writer.writerow([run, qid, f"{level:.1f}", f"{value:.4f}"])

    write_tex_headline(headline, args.out / "systems_table.tex", args.threshold)
    per_need_rows = [r for r in headline if r["run"] in
                     {"B", "rewrite_rubric", "semantic", "hyde", "hybrid_rrf", "w_minmax", "CE_W20"}]
    write_tex_per_need(per_need_rows, args.out / "systems_per_need_table.tex")
    write_tex_rerank(rerank, bases, first_ms, args.out / "rerank_table.tex")
    strings = write_tex_relevance_strings(qrels, args.threshold, args.out / "relevance_strings_table.tex")

    unjudged = [(r["label"], r["mean"]["unjudged"]) for r in headline + rerank if r["mean"]["unjudged"]]
    lines = [
        "# All systems",
        "",
        "Generated by `eval/compare_systems.py` with trec_eval 10.0 through "
        "`scripts/trec_eval_run.py`: manual grades from `eval/data/qrels.csv`, "
        f"rel >= {args.threshold} for binary measures, graded gain for nDCG@10, every run cut "
        f"to its top {args.cutoff}, unjudged films counted as not relevant, unweighted means "
        "over the five needs.",
        "",
        "## Headline systems (pooled to depth 20)",
        "",
        *md_table(headline, MEASURES, ("unjudged",)),
        "",
        "## Per need",
        "",
    ]
    for measure in ("nDCG@10", "AP", "Recall@20", "P@10"):
        lines += [f"### {measure}", "", "| System | " + " | ".join(common.QIDS) + " | mean |",
                  "|---" + "|---:" * (len(common.QIDS) + 1) + "|"]
        for row in headline:
            lines.append(f"| {row['label']} | " + " | ".join(
                fmt(row["per_query"][q][measure]) for q in common.QIDS) + f" | {fmt(row['mean'][measure])} |")
        lines.append("")
    lines += [
        "## Cross-encoder reranking",
        "",
        "Times are means per query on a laptop CPU. The first stage is measured by "
        "`scripts/time_first_stage.py` (`first_stage_latency.md`); rerank time is "
        "passage cutting plus inference, recorded by the rerank runs.",
        "",
        *md_table([{**bases[f], "label": f"{f} (no rerank)", "first_ms": first_ms[f],
                    "latency": None, "total": first_ms[f]} for f in RERANK_BASE],
                  MEASURES, ("first stage (s)", "rerank (s)", "total (s)", "unjudged")),
        *md_table(rerank, MEASURES, ("first stage (s)", "rerank (s)", "total (s)", "unjudged"))[2:],
        "",
        f"## Relevance of the top {STRING_DEPTH} (R relevant, N not, ? unjudged)",
        "",
        "| Need | " + " | ".join(label for run, label in STRING_SYSTEMS if run in strings) + " |",
        "|---" * (1 + len(strings)) + "|",
        *(f"| {qid} | " + " | ".join(f"`{strings[run][qid]}`" for run, _ in STRING_SYSTEMS if run in strings)
          + " |" for qid in common.QIDS),
        "",
        "## Ablations (pooled and cut to depth 10: only rank-10 measures are meaningful)",
        "",
        *md_table(ablation, ABLATION_MEASURES, ("unjudged",)),
        "",
    ]
    if unjudged:
        lines += ["## Pending judgments", "",
                  "These runs have unjudged films in their top 20 (counted as not relevant); "
                  "their numbers are provisional until the films are graded:", ""]
        lines += [f"- {label}: {count}" for label, count in unjudged]
        lines.append("")
    (args.out / "systems.md").write_text("\n".join(lines), encoding="utf-8")

    print(f"wrote {csv_path}, systems_pr.csv, systems.md, systems_table.tex, "
          f"systems_per_need_table.tex, rerank_table.tex under {args.out}")
    for label, count in unjudged:
        print(f"warning: {label} has {count} unjudged films in its top {args.cutoff}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
