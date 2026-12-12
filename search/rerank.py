"""Hybrid + cross-encoder: the evaluated CE_W20 system, run live for one need.

1. The weighted hybrid (search/hybrid.py) returns its top 100 films.
2. ``cross-encoder/ms-marco-MiniLM-L-6-v2`` reads the need together with each
   of the top 20 films' passages (story needs: overview and plot; review
   needs: reviews; 150 words, 30 shared) and a film scores as its best
   passage.
3. The top 20 are re-sorted by that score; ranks 21-100 keep the hybrid's
   order.

Steps 2-3 call the functions of ``scripts/cross_encoder_rerank.py`` that
produced ``runs/CE_W20.run``, so for the evaluation needs the order is the
same. The evaluation found this lowers nDCG@10 (0.716 against the hybrid's
0.732) at about 3.5 s of extra CPU time per query: it is on the page to compare,
not as an improvement.
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

from .hybrid import run_hybrid
from .result import Result, SearchResponse
from .solr import DEFAULT_COLLECTION, DEFAULT_SOLR_URI

ROOT = Path(__file__).resolve().parent.parent
COLLECTION_PATH = ROOT / "data" / "final" / "collection.jsonl"
DEPTH = 20
WORDS, OVERLAP, BATCH_SIZE = 150, 30, 32

_model = None


def _ce():
    # Imported here: the script imports ``search`` itself, so a top-level
    # import would be circular while the package is still loading.
    from scripts import cross_encoder_rerank

    return cross_encoder_rerank


def load_model():
    """Load the cross-encoder once and reuse it (start-up cost, not query time)."""
    global _model
    if _model is None:
        ce = _ce()
        _model = ce.load_model(ce.MODEL_NAME, ce.MAX_LENGTH)
    return _model


@lru_cache(maxsize=1)
def _films() -> dict[int, dict]:
    """The text the cross-encoder reads, for every film, loaded once."""
    films: dict[int, dict] = {}
    with COLLECTION_PATH.open(encoding="utf-8") as handle:
        for line in handle:
            if line.strip():
                film = json.loads(line)
                films[int(film["movie_id"])] = {
                    "overview": film.get("overview"),
                    "plot": film.get("plot"),
                    "reviews": [{"text": r.get("text")} for r in film.get("reviews") or []],
                }
    return films


def run_hybrid_cross_encoder(
    need: dict,
    *,
    uri: str = DEFAULT_SOLR_URI,
    collection: str = DEFAULT_COLLECTION,
    depth: int = DEPTH,
) -> SearchResponse:
    """Rerank the hybrid's top ``depth`` films with the cross-encoder."""
    ce = _ce()
    first = run_hybrid(need, uri=uri, collection=collection)
    ranked = [(r.movie_id, float(r.score or 0.0)) for r in first.results]
    candidates = [movie_id for movie_id, _ in ranked[:depth]]
    source = need.get("source", "story")

    scored, pairs = ce.score_films(load_model(), need["need"], candidates, _films(), source,
                                   WORDS, OVERLAP, BATCH_SIZE)
    order = ce.rerank(ranked, scored, depth)

    by_id = {r.movie_id: r for r in first.results}
    reranked = set(candidates)
    results = []
    for movie_id, score in order:
        base = by_id[movie_id]
        if movie_id in reranked:
            passage = scored[movie_id][1]
            results.append(Result(movie_id=movie_id, title=base.title, year=base.year,
                                  score=float(score), snippet=passage[:300] or base.snippet,
                                  matched_field="cross-encoder"))
        else:
            results.append(base)  # below the rerank depth: the hybrid's own result

    params = dict(first.query_params)
    params["rerank"] = {"model": ce.MODEL_NAME, "depth": depth, "passage_words": WORDS,
                        "passage_overlap": OVERLAP, "pairs_scored": pairs}
    return SearchResponse(results=results, query_params=params, num_found=first.num_found)
