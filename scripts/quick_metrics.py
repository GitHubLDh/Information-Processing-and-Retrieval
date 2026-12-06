#!/usr/bin/env python3
"""Compute P@5, P@10, AP, nDCG@10 and Recall@20 without trec_eval.

trec_eval is not installed on this machine. This reimplements the same
measures eval/metrics.py produces, using the same conventions documented in
docs/p1_handoff.md: binary relevance is grade >= 1, and anything retrieved
but not yet in eval/data/qrels.csv is treated as grade 0.

Because most of the M3 pool is still unjudged, these numbers are provisional
and will change as more judging happens. Treat them as a snapshot, not a
final result.

    python3 scripts/quick_metrics.py
"""

from __future__ import annotations

import csv
import math
from pathlib import Path

QRELS = Path("eval/data/qrels.csv")
RUNS_DIR = Path("runs")
QIDS = ["Q1", "Q2", "Q3", "Q4", "Q5"]

RUNS = [
    ("M2-A", "A"), ("M2-B", "B"), ("M3-lexical", "M3_DEEP"),
    ("Semantic", "semantic"), ("Hybrid-RRF", "hybrid_rrf"),
    ("Semantic-avg", "semantic_avg"), ("Semantic-sum", "semantic_sum"),
    ("Weighted-minmax", "w_minmax"), ("Weighted-zscore", "w_zscore"),
    ("Weighted-none", "w_none"),
    ("Chunk-whole", "chunk_whole"), ("Chunk-avg", "chunk_avg"), ("Chunk-passages", "chunk_passages"),
]


def load_qrels(path: Path) -> dict[str, dict[str, int]]:
    grades: dict[str, dict[str, int]] = {qid: {} for qid in QIDS}
    for row in csv.DictReader(path.open(encoding="utf-8")):
        if row["rel"].strip() and row["qid"] in grades:
            grades[row["qid"]][row["docid"]] = int(row["rel"])
    return grades


def load_run(path: Path) -> dict[str, list[str]]:
    run: dict[str, list[tuple[int, str]]] = {qid: [] for qid in QIDS}
    if not path.exists():
        return {qid: [] for qid in QIDS}
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        qid, _, docid, rank, _, _ = line.split()
        if qid in run:
            run[qid].append((int(rank), docid))
    return {qid: [d for _, d in sorted(rows)] for qid, rows in run.items()}


def precision_at(ranked: list[str], grades: dict[str, int], k: int) -> float:
    top = ranked[:k]
    if not top:
        return 0.0
    return sum(1 for d in top if grades.get(d, 0) >= 1) / len(top)


def average_precision(ranked: list[str], grades: dict[str, int]) -> float | None:
    total_relevant = sum(1 for g in grades.values() if g >= 1)
    if total_relevant == 0:
        return None
    hits, score = 0, 0.0
    for i, docid in enumerate(ranked, 1):
        if grades.get(docid, 0) >= 1:
            hits += 1
            score += hits / i
    return score / total_relevant


def ndcg_at(ranked: list[str], grades: dict[str, int], k: int) -> float | None:
    if not any(g >= 1 for g in grades.values()):
        return None
    dcg = sum(grades.get(d, 0) / math.log2(i + 1) for i, d in enumerate(ranked[:k], 1))
    ideal = sorted(grades.values(), reverse=True)[:k]
    idcg = sum(g / math.log2(i + 1) for i, g in enumerate(ideal, 1))
    return dcg / idcg if idcg > 0 else 0.0


def recall_at(ranked: list[str], grades: dict[str, int], k: int) -> float | None:
    total_relevant = sum(1 for g in grades.values() if g >= 1)
    if total_relevant == 0:
        return None
    return sum(1 for d in ranked[:k] if grades.get(d, 0) >= 1) / total_relevant


def mean(values: list[float | None]) -> float | None:
    present = [v for v in values if v is not None]
    return sum(present) / len(present) if present else None


def fmt(value: float | None) -> str:
    return f"{value:.3f}" if value is not None else "n/a"


def main() -> None:
    qrels = load_qrels(QRELS)
    judged_counts = {qid: len(g) for qid, g in qrels.items()}
    print("judged pairs per need:", judged_counts, f"(total {sum(judged_counts.values())})")
    print()

    header = f"{'System':<16}{'P@5':>7}{'P@10':>7}{'AP':>7}{'nDCG@10':>9}{'Recall@20':>11}"
    print(header)
    print("-" * len(header))

    rows = []
    for label, run_id in RUNS:
        ranked_by_qid = load_run(RUNS_DIR / f"{run_id}.run")
        p5s, p10s, aps, ndcgs, recalls = [], [], [], [], []
        for qid in QIDS:
            ranked = ranked_by_qid[qid]
            grades = qrels[qid]
            p5s.append(precision_at(ranked, grades, 5))
            p10s.append(precision_at(ranked, grades, 10))
            aps.append(average_precision(ranked, grades))
            ndcgs.append(ndcg_at(ranked, grades, 10))
            recalls.append(recall_at(ranked, grades, 20))
        row = (label, mean(p5s), mean(p10s), mean(aps), mean(ndcgs), mean(recalls))
        rows.append(row)
        print(f"{label:<16}{fmt(row[1]):>7}{fmt(row[2]):>7}{fmt(row[3]):>7}"
              f"{fmt(row[4]):>9}{fmt(row[5]):>11}")

    print()
    print("PROVISIONAL: most of the M3 pool is still unjudged and counts as not")
    print("relevant until graded. Numbers will move, sometimes a lot, as judging")
    print("continues. Do not treat this table as final.")


if __name__ == "__main__":
    main()
