"""HyDE helpers built on top of the existing semantic search primitives.

This module intentionally does not modify ``search.semantic``. It reuses the
existing embedding, Solr KNN, and pooling functions to run retrieval against a
generated hypothetical document instead of the raw information need.
"""

from __future__ import annotations

import json
import os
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

HYDE_DOCS = Path("queries/hyde")
DEFAULT_OLLAMA_URL = os.getenv("PRI_OLLAMA_URL", "http://localhost:11434")
DEFAULT_HYDE_MODEL = os.getenv("PRI_HYDE_MODEL", "llama3.1:8b")
DEFAULT_HYDE_TIMEOUT = float(os.getenv("PRI_HYDE_TIMEOUT", "600"))
_hyde_cache: dict[Path, dict[str, dict[str, str]]] = {}


def _read_hyde_record(record: dict, source: Path) -> tuple[str, dict[str, str]]:
    qid = record.get("qid")
    plot = record.get("plot")
    review = record.get("review")
    if not isinstance(qid, str) or not isinstance(plot, str) or not isinstance(review, str):
        raise ValueError(f"{source}: each HyDE record needs string qid, plot and review")
    return qid, {"plot": plot, "review": review}


def load_hyde_docs(path: Path | str = HYDE_DOCS) -> dict[str, dict[str, str]]:
    """Load hypothetical plot/review documents keyed by qid."""
    path = Path(path)
    cached = _hyde_cache.get(path)
    if cached is not None:
        return cached

    docs: dict[str, dict[str, str]] = {}
    if not path.exists():
        _hyde_cache[path] = docs
        return docs
    if path.is_dir():
        for file in sorted(path.glob("Q*.json")):
            record = json.loads(file.read_text(encoding="utf-8"))
            qid, value = _read_hyde_record(record, file)
            docs[qid] = value
        _hyde_cache[path] = docs
        return docs

    with path.open(encoding="utf-8") as handle:
        for line in handle:
            if not line.strip():
                continue
            record = json.loads(line)
            qid, value = _read_hyde_record(record, path)
            docs[qid] = value
    _hyde_cache[path] = docs
    return docs


def generate_hypothetical(
    need: dict,
    *,
    model: str = DEFAULT_HYDE_MODEL,
    ollama_url: str = DEFAULT_OLLAMA_URL,
    timeout: float = DEFAULT_HYDE_TIMEOUT,
) -> dict[str, str]:
    """Generate a hypothetical plot/review for an arbitrary need via Ollama."""
    from scripts.hyde_generate import generate

    qid = str(need.get("qid") or "WEB")
    text = str(need.get("need") or "").strip()
    if not text:
        raise ValueError("need text is empty")
    print(f"[hyde] generating hypothetical document via Ollama ({model} @ {ollama_url}) for {qid}: {text[:120]}")
    texts = generate(qid, text, model=model, ollama_url=ollama_url, timeout=timeout)
    print(f"[hyde] generated hypothetical document for {qid}")
    return texts


def resolve_hypothetical(
    need: dict,
    *,
    docs: dict[str, dict[str, str]] | None = None,
    model: str = DEFAULT_HYDE_MODEL,
    ollama_url: str = DEFAULT_OLLAMA_URL,
    timeout: float = DEFAULT_HYDE_TIMEOUT,
) -> dict[str, str]:
    """Use a precomputed HyDE doc when available, else generate one via Ollama."""
    qid = need.get("qid")
    records = load_hyde_docs() if docs is None else docs
    if isinstance(qid, str) and qid in records:
        return records[qid]
    return generate_hypothetical(need, model=model, ollama_url=ollama_url, timeout=timeout)


def hyde_query_text(
    need: dict,
    *,
    docs: dict[str, dict[str, str]] | None = None,
    model: str = DEFAULT_HYDE_MODEL,
    ollama_url: str = DEFAULT_OLLAMA_URL,
    timeout: float = DEFAULT_HYDE_TIMEOUT,
) -> str:
    """Build the HyDE query text from a precomputed or generated document."""
    record = resolve_hypothetical(need, docs=docs, model=model, ollama_url=ollama_url, timeout=timeout)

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
    model: str = DEFAULT_HYDE_MODEL,
    ollama_url: str = DEFAULT_OLLAMA_URL,
    timeout: float = DEFAULT_HYDE_TIMEOUT,
) -> SearchResponse:
    """Search passage vectors using a hypothetical document."""
    if pooling not in POOLING:
        raise ValueError(f"unknown pooling method {pooling!r}; expected one of {POOLING}")
    if source not in ("both", "plot", "review"):
        raise ValueError(f"unknown source {source!r}; expected both, plot or review")

    docs = load_hyde_docs() if hyde_docs is None else hyde_docs
    record = resolve_hypothetical(need, docs=docs, model=model, ollama_url=ollama_url, timeout=timeout)
    source_for_text = need.get("source", "story")
    if source_for_text == "reviews":
        parts = [record["review"], record["plot"]]
    else:
        parts = [record["plot"], record["review"]]
    hyde_text = "\n\n".join(part.strip() for part in parts if part.strip())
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
    saved["hyde_plot"] = record.get("plot")
    saved["hyde_review"] = record.get("review")
    saved["hyde_model"] = model
    saved["hyde_ollama_url"] = ollama_url
    return SearchResponse(results=results, query_params=saved, num_found=payload["response"].get("numFound"))
