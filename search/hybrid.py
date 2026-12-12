"""Hybrid retrieval: Setup B's lexical ranking merged with semantic search.

This is the system evaluated as ``runs/w_minmax.run``, the best in the
Milestone 3 comparison, run live for one need:

1. Setup B's Solr query (overview rerank for story needs, review join for
   review needs) with ``rows`` raised to 100.
2. Semantic search over the passage vectors, a film scoring as its best
   passage, also 100 films.
3. Each list's scores rescaled to 0..1 (min-max) and summed with equal
   weights, using the same function as ``scripts/fuse.py``, so the order is
   identical to the saved run for the same need.

A film found by only one of the two searches still counts; it gains nothing
from the other.
"""

from __future__ import annotations

from scripts.fuse import fuse_query

from . import lexical
from .result import Result, SearchResponse
from .semantic import VECTOR_COLLECTION, run_semantic
from .solr import DEFAULT_COLLECTION, DEFAULT_SOLR_URI, post

DEPTH = 100
WEIGHTS = (0.5, 0.5)  # lexical, semantic: not tuned, see the report


def run_hybrid(
    need: dict,
    *,
    uri: str = DEFAULT_SOLR_URI,
    collection: str = DEFAULT_COLLECTION,
    vector_collection: str = VECTOR_COLLECTION,
    depth: int = DEPTH,
) -> SearchResponse:
    """Run the weighted min-max hybrid for one need; ``collection`` is the keyword core."""
    source = need.get("source", "story")
    params = dict(lexical.query_params(need, "B"), rows=depth)
    payload = post(params, uri, collection)
    lexical_results = lexical.to_results(payload, source=source, setup="B")

    semantic_response = run_semantic(need, uri=uri, collection=vector_collection, limit=depth)
    semantic_results = semantic_response.results

    fused = fuse_query(
        [
            [(str(r.movie_id), float(r.score or 0.0)) for r in lexical_results],
            [(str(r.movie_id), float(r.score or 0.0)) for r in semantic_results],
        ],
        "weighted",
        "minmax",
        list(WEIGHTS),
        60,
    )[:depth]

    by_lexical = {r.movie_id: r for r in lexical_results}
    by_semantic = {r.movie_id: r for r in semantic_results}
    results = []
    for docid, score in fused:
        movie_id = int(docid)
        lex, sem = by_lexical.get(movie_id), by_semantic.get(movie_id)
        found_by = "lexical+semantic" if lex and sem else "lexical" if lex else "semantic"
        base = lex or sem
        results.append(
            Result(
                movie_id=movie_id,
                title=base.title,
                year=base.year,
                score=score,
                # The matching passage says why semantic search found the film;
                # a lexical-only match falls back to its overview.
                snippet=(sem.snippet if sem and sem.snippet else base.snippet),
                matched_field=found_by,
            )
        )

    return SearchResponse(
        results=results,
        query_params={
            "lexical": params,
            "semantic": semantic_response.query_params,
            "fusion": {"method": "weighted", "norm": "minmax", "weights": list(WEIGHTS)},
        },
        num_found=len(results),
    )
