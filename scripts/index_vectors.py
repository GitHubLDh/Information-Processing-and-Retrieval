#!/usr/bin/env python3
"""Load the passage vectors into the movies_vec Solr core.

Each passage goes in as its own document carrying the movie_id of the film it
came from, so a search can return passages and still report films.

Genres are attached here rather than during chunking. The queries filter on
genre, but genre belongs to the film, not to a passage of its plot, so it is
joined on from the collection as each passage is sent.

    bash solr/vector_startup.sh         # create the empty core first
    python3 scripts/index_vectors.py

Needs the virtual environment only if requests is not installed system-wide.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import requests

VECTORS = Path("data/final/chunk_vectors.jsonl")
COLLECTION = Path("data/final/collection.jsonl")
SOLR_URL = "http://localhost:8983/solr/movies_vec"


def load_genres(path: Path) -> dict[int, list[str]]:
    """Map every film to its genre list, so passages can inherit them."""
    genres: dict[int, list[str]] = {}
    with path.open(encoding="utf-8") as handle:
        for line in handle:
            film = json.loads(line)
            value = film.get("genres") or []
            if isinstance(value, str):  # stored as "['Drama', 'Comedy']" in some rows
                value = [part.strip(" '\"") for part in value.strip("[]").split(",") if part.strip()]
            genres[int(film["movie_id"])] = [str(g) for g in value if g]
    return genres


def post(url: str, payload, *, params: dict | None = None) -> None:
    response = requests.post(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        params=params,
        timeout=300,
    )
    if response.status_code != 200:
        raise SystemExit(f"Solr returned {response.status_code}:\n{response.text[:2000]}")
    status = response.json().get("responseHeader", {}).get("status", 0)
    if status != 0:
        raise SystemExit(f"Solr reported status {status}:\n{response.text[:2000]}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--vectors", type=Path, default=VECTORS)
    parser.add_argument("--collection", type=Path, default=COLLECTION)
    parser.add_argument("--url", default=SOLR_URL)
    parser.add_argument("--batch-size", type=int, default=500)
    parser.add_argument("--limit", type=int, help="only send the first N passages")
    args = parser.parse_args()

    for path in (args.vectors, args.collection):
        if not path.exists():
            raise SystemExit(f"{path} not found")

    try:
        requests.get(f"{args.url}/select", params={"q": "*:*", "rows": 0}, timeout=10).raise_for_status()
    except requests.RequestException:
        raise SystemExit(
            f"Cannot reach {args.url}. Is Solr running and does the core exist?\n"
            "    bash solr/startup.sh\n    bash solr/vector_startup.sh"
        )

    print("loading genres from the collection...")
    genres = load_genres(args.collection)
    print(f"  films with genres : {len(genres)}")

    sent = 0
    missing_genres = 0
    batch: list[dict] = []
    started = time.perf_counter()

    with args.vectors.open(encoding="utf-8") as handle:
        for line in handle:
            if args.limit and sent >= args.limit:
                break
            passage = json.loads(line)
            film_genres = genres.get(passage["movie_id"])
            if film_genres is None:
                missing_genres += 1
            batch.append({
                "id": passage["id"],
                "movie_id": passage["movie_id"],
                "source": passage["source"],
                "title": passage.get("title"),
                "year": passage.get("year"),
                "text": passage["text"],
                "genres": film_genres or [],
                "vector": passage["vector"],
            })
            if len(batch) >= args.batch_size:
                post(f"{args.url}/update", batch)
                sent += len(batch)
                batch = []
                print(f"\r  sent {sent}", end="", flush=True)

    if batch:
        post(f"{args.url}/update", batch)
        sent += len(batch)

    print(f"\r  sent {sent}      ")
    print("committing...")
    post(f"{args.url}/update", {"commit": {}})

    indexed = requests.get(
        f"{args.url}/select", params={"q": "*:*", "rows": 0, "wt": "json"}, timeout=60
    ).json()["response"]["numFound"]

    elapsed = time.perf_counter() - started
    print(f"passages sent     : {sent}")
    print(f"passages in Solr  : {indexed}")
    print(f"time taken        : {elapsed:.0f}s")
    if missing_genres:
        print(f"passages with no genre on their film: {missing_genres}")
    if indexed != sent:
        print("\nCounts do not match. Solr dropped documents silently.", file=sys.stderr)
        raise SystemExit(1)
    print("\nCounts match.")


if __name__ == "__main__":
    main()
