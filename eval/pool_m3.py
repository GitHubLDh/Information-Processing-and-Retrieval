#!/usr/bin/env python3
"""Build the Milestone 3 judging pool from any number of runs.

eval/pool.py unions exactly two runs, Setup A and Setup B, and writes rank_A
and rank_B columns. M3 has a dozen runs, so this builds the same kind of pool
file from a list of them. It writes a separate file and leaves eval/pool.py
and eval/data/pool.csv untouched.

Headline systems are pooled deeper than ablation runs, because Recall@20 is
only honest if everything down to rank 20 has been looked at. The ablations
are only ever reported at rank 10.

Candidates are shuffled within each need and carry no rank information. The
judge should not be able to tell which system found a film, or how highly it
ranked it: knowing that biases the grade towards whichever system you are
hoping will win. That matters here because the person judging also wrote one
of the systems.

    python3 eval/pool_m3.py
    python3 eval/judge.py --pool eval/data/pool_m3.csv --judge "Your Name"

Judgments still go to eval/data/qrels.csv, and anything already graded there
is skipped automatically.
"""

from __future__ import annotations

import argparse
import csv
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import common  # noqa: E402

# Pooled to depth 20: these are the systems reported with Recall@20.
MAIN = ["A", "B", "M3_DEEP", "semantic", "hybrid_rrf",
        "CE_B20", "CE_B50", "CE_B100", "hyde", "rewrite_rubric",
        "w_minmax", "CE_W20", "CE_W50", "CE_W100",
        "CE12_B20", "CE12_B50", "CE12_B100", "CE12_W20", "CE12_W50", "CE12_W100",
        "hybrid_wordnet"]
# Pooled to depth 10: ablation arms, only ever reported at rank 10.
ABLATION = [
    "semantic_avg", "semantic_sum",
    "w_zscore", "w_none",
    "chunk_whole", "chunk_avg", "chunk_passages",
]
SEED = 20261203


def read_run(name: str, depth: int, runs_dir: Path) -> set[tuple[str, str]]:
    path = runs_dir / f"{name}.run"
    if not path.exists():
        print(f"warning: {path} does not exist, skipping")
        return set()
    pairs = set()
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        qid, _, docid, rank, _, _ = line.split()
        if int(rank) <= depth:
            pairs.add((qid, docid))
    return pairs


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--runs", type=Path, default=common.RUNS_DIR)
    parser.add_argument("--out", type=Path, default=common.DATA_DIR / "pool_m3.csv")
    parser.add_argument("--qrels", type=Path, default=common.DEFAULT_QRELS)
    parser.add_argument("--main-depth", type=int, default=20)
    parser.add_argument("--ablation-depth", type=int, default=10)
    parser.add_argument("--only-new", action="store_true",
                        help="leave out pairs that already have a grade")
    args = parser.parse_args()

    pairs: set[tuple[str, str]] = set()
    for name in MAIN:
        pairs |= read_run(name, args.main_depth, args.runs)
    for name in ABLATION:
        pairs |= read_run(name, args.ablation_depth, args.runs)

    judged = common.load_qrels(args.qrels) if args.qrels.exists() else {}
    already = {(qid, docid) for qid, docs in judged.items() for docid in docs}
    new = pairs - already
    if args.only_new:
        pairs = new

    collection = common.load_collection()
    rows = []
    for qid, docid in pairs:
        record = collection.get(docid, {})
        if not record:
            print(f"warning: {qid}/{docid} is not in the collection")
        rows.append({
            "qid": qid,
            "docid": docid,
            "title": record.get("title", ""),
            "year": record.get("year", ""),
            "genres": record.get("genres", ""),
            "overview": common.clean_text(record.get("overview") or ""),
        })

    # Shuffle inside each need, then order the needs, so judging stays blind
    # but the file is still reproducible.
    random.Random(SEED).shuffle(rows)
    rows.sort(key=lambda row: common.QIDS.index(row["qid"]))

    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=["qid", "docid", "title", "year",
                                                    "genres", "overview"])
        writer.writeheader()
        writer.writerows(rows)

    per_query: dict[str, int] = {}
    todo: dict[str, int] = {}
    for row in rows:
        per_query[row["qid"]] = per_query.get(row["qid"], 0) + 1
        if (row["qid"], row["docid"]) in new:
            todo[row["qid"]] = todo.get(row["qid"], 0) + 1

    print(f"wrote {args.out}")
    print(f"  systems pooled   : {len(MAIN)} at depth {args.main_depth}, "
          f"{len(ABLATION)} at depth {args.ablation_depth}")
    print(f"  candidates       : {len(rows)}")
    print(f"  already judged   : {len(pairs & already)}")
    print(f"  still to judge   : {len(pairs & new)}")
    print("  per need         : " +
          ", ".join(f"{q}={todo.get(q, 0)}/{per_query.get(q, 0)}" for q in common.QIDS))


if __name__ == "__main__":
    main()
