#!/usr/bin/env python3
"""Fuse two or more TREC run files into a single ranked run.

    rrf       reciprocal rank fusion, score = sum(weight / (k + rank)).
              Uses positions only, so the different scales of BM25 (~10) and
              cosine similarity (0..1) cannot distort the merge.
    weighted  weighted sum of scores, comparable only once --norm puts them
              on one scale. --norm none is the ablation showing why.

Reads and writes the format scripts/solr_client.py already produces:
<qid> Q0 <movie_id> <rank> <score> <run_id>.

    python3 scripts/fuse.py runs/lexical.run runs/semantic.run \\
        --method rrf --run-id HYBRID_RRF -o runs/hybrid_rrf.run
"""

from __future__ import annotations

import argparse
from collections import defaultdict
from pathlib import Path

RRF_K = 60  # The standard value from the paper this method comes from
            # (Cormack et al. 2009). Left alone rather than tuned: with only
            # five queries, picking a "best" k would just be chasing luck.


def load_run(path: Path) -> dict[str, list[tuple[str, float]]]:
    """Read a TREC run into {qid: [(docid, score), ...]} ordered by rank."""
    rows: dict[str, list[tuple[int, str, float]]] = defaultdict(list)
    for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        parts = line.split()
        if len(parts) != 6:
            raise ValueError(f"{path}:{lineno}: expected 6 columns, got {len(parts)}")
        rows[parts[0]].append((int(parts[3]), parts[2], float(parts[4])))

    run = {}
    for qid, entries in rows.items():
        entries.sort()
        docs = [(docid, score) for _, docid, score in entries]
        if len({d for d, _ in docs}) != len(docs):
            raise ValueError(f"{path}: {qid} lists the same document twice")
        run[qid] = docs
    return run


def normalise(scores: list[float], method: str) -> list[float]:
    """Rescale one query's scores so both searches count equally."""
    if method == "none" or not scores:
        return list(scores)
    if method == "minmax":
        lo, hi = min(scores), max(scores)
        return [1.0] * len(scores) if hi == lo else [(s - lo) / (hi - lo) for s in scores]
    if method == "zscore":
        mean = sum(scores) / len(scores)
        sd = (sum((s - mean) ** 2 for s in scores) / len(scores)) ** 0.5
        return [0.0] * len(scores) if sd == 0 else [(s - mean) / sd for s in scores]
    raise ValueError(f"unknown normalisation: {method}")


def fuse_query(ranked_lists, method, norm, weights, k) -> list[tuple[str, float]]:
    """Merge one query's ranked lists into a single ranked list.

    A movie that one search missed still counts, it just gains nothing from
    that search. Throwing it out instead would leave only movies found by
    both searches, which would undo the extra results semantic search is
    there to add.
    """
    totals: dict[str, float] = defaultdict(float)
    for weight, ranked in zip(weights, ranked_lists):
        if method == "rrf":
            for rank, (docid, _) in enumerate(ranked, 1):
                totals[docid] += weight / (k + rank)
        elif method == "weighted":
            scaled = normalise([score for _, score in ranked], norm)
            for (docid, _), value in zip(ranked, scaled):
                totals[docid] += weight * value
        else:
            raise ValueError(f"unknown method: {method}")

    # When two movies score the same, order them by id so the same settings
    # always give back the same list. Without this the scores could shift
    # around for no real reason.
    return sorted(totals.items(), key=lambda item: (-item[1], item[0]))


def self_test(runs: list[dict]) -> None:
    """Sanity checks needing no embeddings and no Solr."""
    first = runs[0]
    for method in ("rrf", "weighted"):
        for qid, ranked in first.items():
            fused = fuse_query([ranked, ranked], method, "minmax", [0.5, 0.5], RRF_K)
            assert [d for d, _ in fused] == [d for d, _ in ranked], \
                f"{method}: fusing a run with itself changed {qid}"
        print(f"  ok   {method}: fusing a run with itself returns that run")

    if len(runs) > 1:
        for qid, ranked in first.items():
            fused = fuse_query([ranked, runs[1].get(qid, [])], "rrf", "none", [0.5, 0.5], RRF_K)
            union = {d for d, _ in ranked} | {d for d, _ in runs[1].get(qid, [])}
            assert {d for d, _ in fused} == union, f"rrf dropped documents on {qid}"
        print("  ok   rrf keeps the union of both inputs, so recall cannot drop")
    print("self-test passed")


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("runs", type=Path, nargs="+", help="TREC run files to fuse")
    parser.add_argument("--method", choices=("rrf", "weighted"), default="rrf")
    parser.add_argument("--norm", choices=("minmax", "zscore", "none"), default="minmax",help="score scaling, used by --method weighted only")
    parser.add_argument("--weights", help="comma-separated weight per run, e.g. 0.7,0.3")
    parser.add_argument("--k", type=int, default=RRF_K, help=f"RRF constant (default {RRF_K})")
    parser.add_argument("--depth", type=int, default=100, help="results per query to write")
    parser.add_argument("--run-id", default="FUSED", help="run tag in the last column")
    parser.add_argument("-o", "--output", type=Path, help="output run file")
    parser.add_argument("--self-test", action="store_true")
    args = parser.parse_args()

    runs = [load_run(path) for path in args.runs]
    if args.self_test:
        self_test(runs)
        return
    if not args.output:
        parser.error("-o/--output is required unless --self-test is given")

    weights = [float(w) for w in args.weights.split(",")] if args.weights \
        else [1.0 / len(runs)] * len(runs)
    if len(weights) != len(runs):
        parser.error(f"got {len(weights)} weights for {len(runs)} runs")

    qids = sorted({q for run in runs for q in run}, key=lambda q: (len(q), q))
    for qid in qids:
        absent = [str(p) for p, run in zip(args.runs, runs) if qid not in run]
        if absent:
            print(f"warning: {qid} is absent from {', '.join(absent)}")

    lines = []
    for qid in qids:
        fused = fuse_query([run.get(qid, []) for run in runs], args.method, args.norm, weights, args.k)
        for rank, (docid, score) in enumerate(fused[:args.depth], 1):
            lines.append(f"{qid} Q0 {docid} {rank} {score:.6f} {args.run_id}")
    args.output.write_text("\n".join(lines) + "\n", encoding="utf-8")

    label = args.method if args.method == "rrf" else f"{args.method}/{args.norm}"
    print(f"{label}: {len(qids)} queries, weights {weights} -> {args.output}")


if __name__ == "__main__":
    main()
