#!/usr/bin/env python3
"""Run the semantic system over the information needs.

Look at one need on screen before trusting any numbers:

    python3 scripts/search_semantic.py --query queries/setup_a/Q3.json --show

Write a run file for all five:

    python3 scripts/search_semantic.py --queries queries/setup_a \\
        --output runs/semantic.run --run-id SEMANTIC

Change how a film's passages become one score with --pooling max|avg|sum.

Needs the virtual environment: source .venv/bin/activate
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from search.run import write_run  # noqa: E402
from search.semantic import DEFAULT_TOPK, POOLING, run_semantic  # noqa: E402
from search.solr import DEFAULT_SOLR_URI  # noqa: E402


def show(qid: str, need: dict, results: list, count: int) -> None:
    """Print the top results so they can be judged by eye."""
    print(f"\n{qid}: {need['need']}")
    print(f"filters: {need.get('filters') or 'none'}\n")
    for rank, result in enumerate(results[:count], 1):
        print(f"{rank:>3}. {result.score:.4f}  {result.title} ({result.year})"
              f"  [{result.matched_field}]")
        print(f"      {result.snippet[:150].strip()}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--query", type=Path, help="a single need, e.g. queries/setup_a/Q3.json")
    source.add_argument("--queries", type=Path, help="a folder of Q*.json needs")
    parser.add_argument("--output", type=Path, help="where to write the TREC run")
    parser.add_argument("--run-id", default="SEMANTIC")
    parser.add_argument("--pooling", choices=POOLING, default="max")
    parser.add_argument("--topk", type=int, default=DEFAULT_TOPK,
                        help="passages to retrieve before pooling")
    parser.add_argument("--depth", type=int, default=100, help="films to keep per need")
    parser.add_argument("--uri", default=DEFAULT_SOLR_URI)
    parser.add_argument("--show", action="store_true", help="print the top results")
    parser.add_argument("--count", type=int, default=10, help="how many to print with --show")
    parser.add_argument("--source", choices=("both", "plot", "review"), default="both",
                        help="restrict to plot passages, review passages, or use both")
    args = parser.parse_args()

    files = [args.query] if args.query else sorted(args.queries.glob("Q*.json"))
    if not files:
        raise SystemExit(f"No Q*.json files found in {args.queries}")

    rankings = {}
    for path in files:
        need = json.loads(path.read_text(encoding="utf-8"))
        qid = need.get("qid") or path.stem
        response = run_semantic(need, uri=args.uri, pooling=args.pooling,
                                topk=args.topk, limit=args.depth, source=args.source)
        rankings[qid] = response.results
        if args.show:
            show(qid, need, response.results, args.count)
        else:
            print(f"{qid}: {len(response.results)} films "
                  f"from {response.num_found} matching passages")

    if args.output:
        write_run(rankings, args.output, args.run_id)
        print(f"\nwrote {args.output} ({args.pooling} pooling, run id {args.run_id})")
    elif not args.show:
        print("\nNothing written. Pass --output to save a run, or --show to look at results.")


if __name__ == "__main__":
    main()
