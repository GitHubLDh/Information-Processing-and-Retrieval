"""Registry of retrieval systems used by runners and the search page.

P2 and P3 implement the ``semantic`` and ``hybrid`` stubs with the same
``(need, *, uri, collection) -> SearchResponse`` signature, then add them here.
"""

from __future__ import annotations

from functools import partial

from . import lexical
from . import rewrite
from .hyde import run_hyde as _run_hyde
from .result import Result, SearchResponse
from .semantic import VECTOR_COLLECTION
from .solr import DEFAULT_COLLECTION, DEFAULT_SOLR_URI

STUBS = {"semantic", "hybrid"}


def semantic(
    need: dict,
    *,
    uri: str = DEFAULT_SOLR_URI,
    collection: str = DEFAULT_COLLECTION,
) -> SearchResponse:
    """P2: encode the need and run KNN against the vector field."""
    raise NotImplementedError("semantic retrieval is not registered yet (P2/P3)")


def hybrid(
    need: dict,
    *,
    uri: str = DEFAULT_SOLR_URI,
    collection: str = DEFAULT_COLLECTION,
) -> SearchResponse:
    """P3: combine the lexical and semantic rankings."""
    raise NotImplementedError("hybrid retrieval is not registered yet (P2/P3)")


def hyde(
    need: dict,
    *,
    uri: str = DEFAULT_SOLR_URI,
    collection: str = VECTOR_COLLECTION,
) -> SearchResponse:
    """HyDE: semantic search using a generated hypothetical document."""
    try:
        return _run_hyde(need, uri=uri, collection=collection)
    except FileNotFoundError as exc:
        raise ValueError(
            "HyDE documents not found. Generate queries/hyde/hypothetical_documents.jsonl "
            "with scripts/hyde_generate.py first."
        ) from exc


def m3_rewrite_wordnet(
    need: dict,
    *,
    uri: str = DEFAULT_SOLR_URI,
    collection: str = DEFAULT_COLLECTION,
) -> SearchResponse:
    """M3 lexical retrieval with automatic WordNet query expansion."""
    rewritten = rewrite.rewrite_need(need)
    if "params" not in rewritten:
        rewritten["params"] = dict(lexical.query_params(rewritten, "B"))
        rewritten = rewrite.rewrite_need(rewritten)
    response = lexical.run_lexical(rewritten, "m3_lexical", uri=uri, collection=collection)
    return SearchResponse(
        results=response.results,
        query_params=response.query_params,
        num_found=response.num_found,
    )


SYSTEMS = {
    "m2_a": partial(lexical.run_lexical, system="m2_a"),
    "m2_b": partial(lexical.run_lexical, system="m2_b"),
    "m3_lexical": partial(lexical.run_lexical, system="m3_lexical"),
    "m3_rewrite_wordnet": m3_rewrite_wordnet,
    "semantic": semantic,
    "hyde": hyde,
    "hybrid": hybrid,
}


def system_names() -> tuple[str, ...]:
    """Return the registered system names in display order."""
    return tuple(SYSTEMS)


def is_implemented(system: str) -> bool:
    """Whether a registered system has a backend yet."""
    return system in SYSTEMS and system not in STUBS


def search_response(
    need: dict,
    system: str,
    *,
    uri: str = DEFAULT_SOLR_URI,
    collection: str = DEFAULT_COLLECTION,
) -> SearchResponse:
    """Run ``system`` for ``need`` and return results plus run metadata."""
    try:
        backend = SYSTEMS[system]
    except KeyError:
        raise ValueError(
            f"Unknown system {system!r}; available: {', '.join(system_names())}"
        ) from None
    return backend(need, uri=uri, collection=collection)


def search(
    need: dict,
    system: str,
    *,
    uri: str = DEFAULT_SOLR_URI,
    collection: str = DEFAULT_COLLECTION,
) -> list[Result]:
    """Run ``system`` for ``need`` and return a ranked list of movies."""
    return search_response(need, system, uri=uri, collection=collection).results
