#!/usr/bin/env python3
"""Compare three ways of representing a film as vectors.

    whole     one vector per film, from its plot and reviews handed to the
              model in one go. The model stops reading at 256 tokens, so most
              of the text never reaches the vector. This is the naive version.
    average   one vector per film, the average of all its passage vectors.
              Nothing is truncated, but a whole film is squashed into a single
              point, so specific scenes get blurred into a general flavour.
    passages  many vectors per film, scored by its best passage. Nothing is
              truncated and nothing is blurred.

whole vs average shows what truncation costs. average vs passages shows what
blurring costs. Running only whole vs passages cannot separate the two.

Search is exact here rather than Solr's approximate nearest neighbour, so all
three arms use identical machinery and only the representation changes.

    python3 scripts/chunking_arms.py --queries queries/setup_a

Needs the virtual environment: source .venv/bin/activate
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np
import requests

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from search.result import Result  # noqa: E402
from search.run import write_run  # noqa: E402

VECTORS = Path("data/final/chunk_vectors.jsonl")
COLLECTION = Path("data/final/collection.jsonl")
SOLR = "http://localhost:8983/solr"
MODEL = "all-MiniLM-L6-v2"


def unit(matrix: np.ndarray) -> np.ndarray:
    """Scale rows to length one so a dot product is the cosine similarity."""
    norms = np.linalg.norm(matrix, axis=1, keepdims=True)
    return matrix / np.where(norms == 0, 1, norms)


def load_passages(path: Path) -> tuple[np.ndarray, np.ndarray, dict[int, str]]:
    vectors, movie_ids, titles = [], [], {}
    with path.open(encoding="utf-8") as handle:
        for line in handle:
            row = json.loads(line)
            vectors.append(row["vector"])
            movie_ids.append(row["movie_id"])
            titles[row["movie_id"]] = row.get("title")
    return np.asarray(vectors, dtype=np.float32), np.asarray(movie_ids), titles


def build_whole(collection: Path, model) -> tuple[np.ndarray, np.ndarray]:
    """One vector per film from its full text, letting the model truncate."""
    ids, texts = [], []
    with collection.open(encoding="utf-8") as handle:
        for line in handle:
            film = json.loads(line)
            parts = [film.get("plot") or ""]
            parts += [(r.get("text") or "") for r in (film.get("reviews") or [])]
            ids.append(int(film["movie_id"]))
            texts.append(" ".join(p for p in parts if p))
    vectors = model.encode(texts, batch_size=256, normalize_embeddings=True,
                           show_progress_bar=True, convert_to_numpy=True)
    return vectors.astype(np.float32), np.asarray(ids)


def build_average(vectors: np.ndarray, movie_ids: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """One vector per film, the mean of its passages, scaled back to length one."""
    order = np.argsort(movie_ids, kind="stable")
    sorted_ids = movie_ids[order]
    unique, starts = np.unique(sorted_ids, return_index=True)
    sums = np.add.reduceat(vectors[order], starts, axis=0)
    counts = np.diff(np.append(starts, len(sorted_ids)))[:, None]
    return unit(sums / counts).astype(np.float32), unique


def allowed_films(need: dict, uri: str) -> set[int] | None:
    """The films a need's filters allow, resolved on the keyword core."""
    filters = list(need.get("filters") or [])
    if not filters:
        return None
    response = requests.post(
        f"{uri}/movies/select",
        data={"q": "*:*", "fq": ["doc_type:movie", *filters],
              "fl": "movie_id", "rows": 100000, "wt": "json"},
        timeout=60,
    )
    response.raise_for_status()
    return {int(d["movie_id"]) for d in response.json()["response"]["docs"]}


def rank(query: np.ndarray, vectors: np.ndarray, movie_ids: np.ndarray,
         keep: set[int] | None, depth: int, by_film: bool) -> list[tuple[int, float]]:
    """Score every vector, pool to films if needed, and take the best."""
    scores = vectors @ query
    if by_film:
        best: dict[int, float] = defaultdict(lambda: -2.0)
        for movie_id, score in zip(movie_ids.tolist(), scores.tolist()):
            if score > best[movie_id]:
                best[movie_id] = score
        pairs = best.items()
    else:
        pairs = zip(movie_ids.tolist(), scores.tolist())

    if keep is not None:
        pairs = ((m, s) for m, s in pairs if m in keep)
    return sorted(pairs, key=lambda item: (-item[1], item[0]))[:depth]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--queries", type=Path, default=Path("queries/setup_a"))
    parser.add_argument("--vectors", type=Path, default=VECTORS)
    parser.add_argument("--collection", type=Path, default=COLLECTION)
    parser.add_argument("--runs", type=Path, default=Path("runs"))
    parser.add_argument("--uri", default=SOLR)
    parser.add_argument("--depth", type=int, default=100)
    args = parser.parse_args()

    from sentence_transformers import SentenceTransformer
    model = SentenceTransformer(MODEL)

    print("loading passage vectors...")
    passage_vectors, passage_ids, titles = load_passages(args.vectors)
    print(f"  {len(passage_vectors)} passages over {len(set(passage_ids.tolist()))} films")

    print("building the average-of-passages representation...")
    avg_vectors, avg_ids = build_average(passage_vectors, passage_ids)

    print("encoding whole films (the model truncates these)...")
    whole_vectors, whole_ids = build_whole(args.collection, model)

    arms = {
        "CHUNK_WHOLE": (whole_vectors, whole_ids, False),
        "CHUNK_AVG": (avg_vectors, avg_ids, False),
        "CHUNK_PASSAGES": (passage_vectors, passage_ids, True),
    }

    needs = []
    for path in sorted(args.queries.glob("Q*.json")):
        need = json.loads(path.read_text(encoding="utf-8"))
        needs.append((need.get("qid") or path.stem, need, allowed_films(need, args.uri)))

    for run_id, (vectors, ids, by_film) in arms.items():
        rankings = {}
        for qid, need, keep in needs:
            query = np.asarray(model.encode(need["need"], normalize_embeddings=True),
                               dtype=np.float32)
            ranked = rank(query, vectors, ids, keep, args.depth, by_film)
            rankings[qid] = [
                Result(movie_id=int(m), title=titles.get(int(m)), score=float(s))
                for m, s in ranked
            ]
        path = args.runs / f"{run_id.lower()}.run"
        write_run(rankings, path, run_id)
        counts = ", ".join(f"{q}:{len(r)}" for q, r in rankings.items())
        print(f"wrote {path}  ({counts})")


if __name__ == "__main__":
    main()
