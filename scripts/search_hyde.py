#!/usr/bin/env python3
"""Run semantic search with HyDE (Hypothetical Document Embeddings).

This script keeps the baseline semantic implementation untouched and layers
HyDE on top: for each need it loads the generated hypothetical plot/review,
embeds that synthetic text, and runs the same Solr KNN + pooling pipeline.

Examples:
    python3 scripts/search_hyde.py --query queries/setup_a/Q3.json --show
    python3 scripts/search_hyde.py --queries queries/setup_b --output runs/hyde.run --run-id HYDE
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from search.hyde import HYDE_DOCS, load_hyde_docs, run_hyde  # noqa: E402
from search.run import write_run  # noqa: E402
from search.semantic import DEFAULT_TOPK, POOLING  # noqa: E402
from search.solr import DEFAULT_SOLR_URI  # noqa: E402


def show(qid: str, need: dict, response, count: int) -> None:
    print(f"\n{qid}: {need['need']}")
    print(f"filters: {need.get('filters') or 'none'}")
    preview = " ".join(str(response.query_params.get("hyde_query", "")).split())[:180]
    if preview:
        print(f"hyde: {preview}...")
    print()
    for rank, result in enumerate(response.results[:count], 1):
        print(f"{rank:>3}. {result.score:.4f}  {result.title} ({result.year})  [{result.matched_field}]")
        print(f"      {result.snippet[:150].strip()}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--query", type=Path, help="a single need, e.g. queries/setup_a/Q3.json")
    source.add_argument("--queries", type=Path, help="a folder of Q*.json needs")
    parser.add_argument("--output", type=Path, help="where to write the TREC run")
    parser.add_argument("--run-id", default="HYDE")
    parser.add_argument("--pooling", choices=POOLING, default="max")
    parser.add_argument("--topk", type=int, default=DEFAULT_TOPK, help="passages to retrieve before pooling")
    parser.add_argument("--depth", type=int, default=100, help="films to keep per need")
    parser.add_argument("--uri", default=DEFAULT_SOLR_URI)
    parser.add_argument("--show", action="store_true", help="print the top results")
    parser.add_argument("--count", type=int, default=10, help="how many to print with --show")
    parser.add_argument("--source", choices=("both", "plot", "review"), default="both",
                        help="restrict to plot passages, review passages, or use both")
    parser.add_argument("--hyde-docs", type=Path, default=HYDE_DOCS,
                        help="JSONL file with generated plot/review docs keyed by qid")
    args = parser.parse_args()

    files = [args.query] if args.query else sorted(args.queries.glob("Q*.json"))
    if not files:
        raise SystemExit(f"No Q*.json files found in {args.queries}")

    hyde_docs = load_hyde_docs(args.hyde_docs)
    rankings = {}
    for path in files:
        need = json.loads(path.read_text(encoding="utf-8"))
        qid = need.get("qid") or path.stem
        response = run_hyde(
            need,
            hyde_docs=hyde_docs,
            uri=args.uri,
            pooling=args.pooling,
            topk=args.topk,
            limit=args.depth,
            source=args.source,
        )
        rankings[qid] = response.results
        if args.show:
            show(qid, need, response, args.count)
        else:
            print(f"{qid}: {len(response.results)} films from {response.num_found} matching passages (hyde)")

    if args.output:
        write_run(rankings, args.output, args.run_id)
        print(f"\nwrote {args.output} ({args.pooling} pooling, run id {args.run_id})")
    elif not args.show:
        print("\nNothing written. Pass --output to save a run, or --show to look at results.")


if __name__ == "__main__":
    main()
