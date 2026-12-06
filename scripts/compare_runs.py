#!/usr/bin/env python3
"""Compare two runs for one need, showing film titles instead of ids.

Run files only hold movie ids, which is useless when you are trying to work
out what a system actually did. This prints both rankings side by side with
titles, and lists the films only one of them found.

    python3 scripts/compare_runs.py runs/A.run runs/semantic.run --qid Q3

Add --all to do every need in both files.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

COLLECTION = Path("data/final/collection.jsonl")


def load_titles(path: Path) -> dict[str, str]:
    titles = {}
    with path.open(encoding="utf-8") as handle:
        for line in handle:
            film = json.loads(line)
            titles[str(film["movie_id"])] = f"{film.get('title')} ({film.get('year')})"
    return titles


def load_run(path: Path) -> dict[str, list[str]]:
    run: dict[str, list[tuple[int, str]]] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        qid, _, docid, rank, _, _ = line.split()
        run.setdefault(qid, []).append((int(rank), docid))
    return {qid: [d for _, d in sorted(rows)] for qid, rows in run.items()}


def report(qid: str, left: list[str], right: list[str], titles: dict[str, str],
           names: tuple[str, str], depth: int) -> None:
    left, right = left[:depth], right[:depth]
    shared = set(left) & set(right)

    print(f"\n{'=' * 78}\n{qid}   {names[0]} vs {names[1]}   (top {depth})\n{'=' * 78}")
    print(f"{'#':>3}  {names[0][:34]:<34} {names[1][:34]:<34}")
    for i in range(max(len(left), len(right))):
        a = titles.get(left[i], left[i]) if i < len(left) else ""
        b = titles.get(right[i], right[i]) if i < len(right) else ""
        mark_a = " " if i >= len(left) or left[i] in shared else "*"
        mark_b = " " if i >= len(right) or right[i] in shared else "*"
        print(f"{i + 1:>3}  {mark_a}{a[:33]:<33} {mark_b}{b[:33]:<33}")

    only_right = [d for d in right if d not in shared]
    only_left = [d for d in left if d not in shared]
    print(f"\noverlap: {len(shared)} of {depth}")
    print(f"\nonly {names[1]} found these ({len(only_right)}):")
    for docid in only_right:
        print(f"   {titles.get(docid, docid)}")
    print(f"\nonly {names[0]} found these ({len(only_left)}):")
    for docid in only_left:
        print(f"   {titles.get(docid, docid)}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("left", type=Path)
    parser.add_argument("right", type=Path)
    parser.add_argument("--qid", default="Q3")
    parser.add_argument("--all", action="store_true", help="every need in both files")
    parser.add_argument("--depth", type=int, default=20)
    parser.add_argument("--collection", type=Path, default=COLLECTION)
    args = parser.parse_args()

    titles = load_titles(args.collection)
    left, right = load_run(args.left), load_run(args.right)
    names = (args.left.stem, args.right.stem)

    qids = sorted(set(left) & set(right), key=lambda q: (len(q), q)) if args.all else [args.qid]
    for qid in qids:
        if qid not in left or qid not in right:
            print(f"{qid} is missing from one of the runs")
            continue
        report(qid, left[qid], right[qid], titles, names, args.depth)


if __name__ == "__main__":
    main()
