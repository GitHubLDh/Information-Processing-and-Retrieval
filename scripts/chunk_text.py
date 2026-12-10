#!/usr/bin/env python3
"""Cut each film's plot and reviews into short passages for the semantic index.

The embedding model reads only about 200 words and silently drops the rest, and
87% of our plots are longer than that. Cutting the text into passages keeps all
of it, and it also keeps each passage about one part of the story instead of
blurring a whole film into a single average.

Every passage carries the movie_id of the film it came from, so the search side
can collapse a film's passages back into one score for that film.

    python3 scripts/chunk_text.py --limit 50      # try it on 50 films first
    python3 scripts/chunk_text.py                 # the whole collection

Writes data/final/chunks.jsonl, one passage per line.
"""

from __future__ import annotations

import argparse
import json
import statistics
from collections import Counter
from pathlib import Path

COLLECTION = Path("data/final/collection.jsonl")
OUTPUT = Path("data/final/chunks.jsonl")


def split_into_passages(text: str, size: int, overlap: int) -> list[str]:
    """Cut text into overlapping passages of about `size` words.

    The overlap means a sentence sitting on a boundary still appears whole in
    one of the passages. A short leftover at the end is folded back into the
    passage before it, so we never produce a stub of a few words.
    """
    words = text.split()
    if not words:
        return []
    if len(words) <= size:
        return [" ".join(words)]

    stride = size - overlap
    pieces: list[list[str]] = []
    start = 0
    while True:
        pieces.append(words[start:start + size])
        if start + size >= len(words):
            break
        start += stride

    if len(pieces) > 1 and len(pieces[-1]) < overlap + 10:
        # The tail overlaps the previous passage by `overlap` words, so only the
        # words past that point are new.
        pieces[-2] = pieces[-2] + pieces[-1][overlap:]
        pieces.pop()

    return [" ".join(piece) for piece in pieces]


def passages_for_film(film: dict, size: int, overlap: int) -> list[dict]:
    """Build every passage belonging to one film."""
    movie_id = film["movie_id"]
    shared = {
        "movie_id": int(movie_id),
        "title": film.get("title"),
        "year": int(film["year"]) if str(film.get("year", "")).isdigit() else None,
    }
    out: list[dict] = []

    for index, text in enumerate(split_into_passages(film.get("plot") or "", size, overlap)):
        out.append({"id": f"movie-{movie_id}-plot-{index}", "source": "plot",
                    "text": text, **shared})

    for review_index, review in enumerate(film.get("reviews") or []):
        body = (review.get("text") or "").strip()
        for index, text in enumerate(split_into_passages(body, size, overlap)):
            out.append({"id": f"movie-{movie_id}-review-{review_index}-{index}",
                        "source": "review", "text": text, **shared})

    return out


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--collection", type=Path, default=COLLECTION)
    parser.add_argument("--output", type=Path, default=OUTPUT)
    parser.add_argument("--words", type=int, default=150, help="passage length in words")
    parser.add_argument("--overlap", type=int, default=30, help="words shared with the previous passage")
    parser.add_argument("--limit", type=int, help="only process the first N films, for a quick try")
    args = parser.parse_args()

    if args.overlap >= args.words:
        parser.error("--overlap must be smaller than --words")

    films = 0
    with_plot = 0
    by_source: Counter[str] = Counter()
    lengths: list[int] = []
    per_film: list[int] = []

    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.collection.open(encoding="utf-8") as source, \
         args.output.open("w", encoding="utf-8") as sink:
        for line in source:
            if args.limit and films >= args.limit:
                break
            film = json.loads(line)
            films += 1
            if film.get("plot"):
                with_plot += 1

            passages = passages_for_film(film, args.words, args.overlap)
            per_film.append(len(passages))
            for passage in passages:
                by_source[passage["source"]] += 1
                lengths.append(len(passage["text"].split()))
                sink.write(json.dumps(passage, ensure_ascii=False) + "\n")

    total = sum(by_source.values())
    print(f"films read            : {films} ({with_plot} with a plot)")
    print(f"plot passages         : {by_source['plot']}")
    print(f"review passages       : {by_source['review']}")
    print(f"total passages        : {total}")
    if total:
        print(f"passages per film     : median {statistics.median(per_film):.0f}, max {max(per_film)}")
        print(f"words per passage     : median {statistics.median(lengths):.0f}, "
              f"min {min(lengths)}, max {max(lengths)}")
        over = sum(1 for n in lengths if n > 200)
        print(f"passages over 200 wds : {over} ({100 * over / total:.1f}%)  <- should be 0")
    print(f"written to            : {args.output}")


if __name__ == "__main__":
    main()
