"""HyDE helpers built on top of the existing semantic search primitives.

This module intentionally does not modify ``search.semantic``. It reuses the
existing embedding, Solr KNN, and pooling functions to run retrieval against a
generated hypothetical document instead of the raw information need.
"""

from __future__ import annotations

import json
from pathlib import Path

from .result import SearchResponse
from .semantic import (
    DEFAULT_TOPK,
    POOLING,
    VECTOR_COLLECTION,
    encode_query,
    fetch_texts,
    pool_passages,
    post,
    query_params,
    resolve_filters,
    to_results,
)
from .solr import DEFAULT_SOLR_URI

HYDE_DOCS = Path("queries/hyde/hypothetical_documents.jsonl")
_hyde_cache: dict[Path, dict[str, dict[str, str]]] = {}


def load_hyde_docs(path: Path | str = HYDE_DOCS) -> dict[str, dict[str, str]]:
    """Load hypothetical plot/review documents keyed by qid."""
    path = Path(path)
    cached = _hyde_cache.get(path)
    if cached is not None:
        return cached

    docs: dict[str, dict[str, str]] = {}
    with path.open(encoding="utf-8") as handle:
        for line in handle:
            if not line.strip():
                continue
            record = json.loads(line)
            qid = record.get("qid")
            plot = record.get("plot")
            review = record.get("review")
            if not isinstance(qid, str) or not isinstance(plot, str) or not isinstance(review, str):
                raise ValueError(f"{path}: each HyDE record needs string qid, plot and review")
            docs[qid] = {"plot": plot, "review": review}
    _hyde_cache[path] = docs
    return docs


def hyde_query_text(need: dict, *, docs: dict[str, dict[str, str]] | None = None) -> str:
    """Build the HyDE query text from the generated documents for a need."""
    qid = need.get("qid")
    if not isinstance(qid, str) or not qid:
        raise ValueError("need must include a qid for HyDE lookup")
    records = load_hyde_docs() if docs is None else docs
    record = records.get(qid)
    if record is None:
        raise ValueError(f"no HyDE document found for {qid}")

    source = need.get("source", "story")
    if source == "reviews":
        parts = [record["review"], record["plot"]]
    else:
        parts = [record["plot"], record["review"]]
    return "\n\n".join(part.strip() for part in parts if part.strip())


def run_hyde(
    need: dict,
    *,
    hyde_docs: dict[str, dict[str, str]] | None = None,
    uri: str = DEFAULT_SOLR_URI,
    collection: str = VECTOR_COLLECTION,
    pooling: str = "max",
    topk: int = DEFAULT_TOPK,
    limit: int | None = 100,
    source: str = "both",
) -> SearchResponse:
    """Search passage vectors using a generated hypothetical document."""
    if pooling not in POOLING:
        raise ValueError(f"unknown pooling method {pooling!r}; expected one of {POOLING}")
    if source not in ("both", "plot", "review"):
        raise ValueError(f"unknown source {source!r}; expected both, plot or review")

    docs = load_hyde_docs() if hyde_docs is None else hyde_docs
    hyde_text = hyde_query_text(need, docs=docs)
    vector = encode_query(hyde_text)
    movie_ids = resolve_filters(need, uri)
    if movie_ids is not None and not movie_ids:
        return SearchResponse(
            results=[],
            query_params={"filters": need.get("filters"), "hyde": True, "hyde_qid": need.get("qid")},
            num_found=0,
        )

    params = query_params(vector, topk, movie_ids, source)
    payload = post(params, solr_uri=uri, collection=collection, timeout=120)
    ranked = pool_passages(payload, pooling, limit)
    texts = fetch_texts([doc["id"] for _, doc in ranked], uri, collection)
    results = to_results(ranked, texts)

    passages = len(payload["response"]["docs"])
    if passages >= topk:
        print(f"warning: hit the topK limit of {topk} passages; results may be cut short")

    saved = dict(params, q=f"{{!knn f=vector topK={topk}}}<{len(vector)} numbers>")
    saved["fq"] = list(need.get("filters") or [])
    saved["pooling"] = pooling
    saved["source"] = source
    saved["hyde"] = True
    saved["hyde_qid"] = need.get("qid")
    saved["hyde_query"] = hyde_text
    return SearchResponse(results=results, query_params=saved, num_found=payload["response"].get("numFound"))
