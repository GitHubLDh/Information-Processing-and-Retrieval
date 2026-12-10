#!/usr/bin/env python3
"""Turn every passage into a list of numbers the search side can compare.

Reads the passages written by scripts/chunk_text.py and adds a vector to each
one. Two pieces of text that mean similar things end up with vectors pointing
in similar directions, which is what lets the search find a film whose plot
says "marooned" when the query says "stranded".

The vectors are unit length, so Solr's cosine similarity and a plain dot
product give the same answer.

    python3 scripts/embed_chunks.py --limit 200   # quick check first
    python3 scripts/embed_chunks.py               # everything

Needs the virtual environment: source .venv/bin/activate
Writes data/final/chunk_vectors.jsonl, one passage per line.
"""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

CHUNKS = Path("data/final/chunks.jsonl")
OUTPUT = Path("data/final/chunk_vectors.jsonl")
MODEL = "all-MiniLM-L6-v2"


def read_passages(path: Path, limit: int | None) -> list[dict]:
    passages = []
    with path.open(encoding="utf-8") as handle:
        for line in handle:
            if limit and len(passages) >= limit:
                break
            passages.append(json.loads(line))
    return passages


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--chunks", type=Path, default=CHUNKS)
    parser.add_argument("--output", type=Path, default=OUTPUT)
    parser.add_argument("--model", default=MODEL, help=f"sentence-transformers model (default {MODEL})")
    parser.add_argument("--batch-size", type=int, default=256)
    parser.add_argument("--limit", type=int, help="only encode the first N passages, for a quick try")
    args = parser.parse_args()

    try:
        from sentence_transformers import SentenceTransformer
    except ImportError:
        raise SystemExit(
            "sentence-transformers is missing. Did you forget to activate the "
            "virtual environment?\n    source .venv/bin/activate"
        )

    if not args.chunks.exists():
        raise SystemExit(f"{args.chunks} not found. Run scripts/chunk_text.py first.")

    passages = read_passages(args.chunks, args.limit)
    if not passages:
        raise SystemExit(f"{args.chunks} is empty")
    print(f"passages to encode : {len(passages)}")

    print(f"loading model      : {args.model}")
    model = SentenceTransformer(args.model)

    started = time.perf_counter()
    vectors = model.encode(
        [p["text"] for p in passages],
        batch_size=args.batch_size,
        normalize_embeddings=True,
        show_progress_bar=True,
        convert_to_numpy=True,
    )
    elapsed = time.perf_counter() - started

    dimension = len(vectors[0])
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("w", encoding="utf-8") as sink:
        for passage, vector in zip(passages, vectors):
            # round() keeps the file a manageable size; six decimals is far
            # more precision than the ranking can notice.
            passage["vector"] = [round(float(value), 6) for value in vector]
            sink.write(json.dumps(passage, ensure_ascii=False) + "\n")

    print(f"numbers per vector : {dimension}   <- must be 384 for all-MiniLM-L6-v2")
    print(f"time taken         : {elapsed:.0f}s ({len(passages) / elapsed:.0f} passages/second)")
    print(f"written to         : {args.output}")

    if args.limit:
        remaining = sum(1 for _ in args.chunks.open(encoding="utf-8"))
        print(f"\nfull run would be {remaining} passages, roughly "
              f"{remaining / (len(passages) / elapsed) / 60:.0f} minutes")


if __name__ == "__main__":
    main()
