"""Semantic retrieval over passage vectors in the movies_vec core.

The need is turned into numbers with the same model used on the passages, and
Solr returns the nearest passages. Those are passages, not films, so a film's
passages are pooled back into a single score for that film.

Unlike the lexical system this does not look at the need's "source" label. It
searches plot and review passages together for every need, so a film with no
reviews can still be found through its plot.
"""

from __future__ import annotations

from collections import defaultdict

from .result import Result, SearchResponse
from .solr import DEFAULT_SOLR_URI, post

VECTOR_COLLECTION = "movies_vec"
MODEL_NAME = "all-MiniLM-L6-v2"
POOLING = ("max", "avg", "sum")

# How many passages to ask Solr for. A film owns several passages, so this has
# to be far larger than the number of films we want back. The passage text is
# fetched separately afterwards, so asking for a lot here stays cheap.
DEFAULT_TOPK = 20000

_loaded: tuple[str, object] | None = None


def load_model(name: str = MODEL_NAME):
    """Load the embedding model once and reuse it.

    The web page answers one query per request, and reloading the model each
    time would add seconds to every search.
    """
    global _loaded
    if _loaded is None or _loaded[0] != name:
        try:
            from sentence_transformers import SentenceTransformer
        except ImportError:
            raise RuntimeError(
                "sentence-transformers is missing. Activate the virtual "
                "environment: source .venv/bin/activate"
            ) from None
        _loaded = (name, SentenceTransformer(name))
    return _loaded[1]


def encode_query(text: str, model_name: str = MODEL_NAME) -> list[float]:
    """Turn the need into the same kind of vector the passages have."""
    vector = load_model(model_name).encode(text, normalize_embeddings=True)
    return [float(value) for value in vector]


def pool(scores: list[float], method: str) -> float:
    """Combine one film's passage scores into a single score for the film.

    max   one strong passage is enough, which suits a long plot where only
          part of it is on topic.
    avg   penalises films with many passages that do not match.
    sum   rewards films with many matching passages, which quietly favours
          heavily reviewed films.
    """
    if method == "max":
        return max(scores)
    if method == "avg":
        return sum(scores) / len(scores)
    if method == "sum":
        return sum(scores)
    raise ValueError(f"unknown pooling method {method!r}; expected one of {POOLING}")


def resolve_filters(need: dict, uri: str, collection: str = "movies") -> list[str] | None:
    """Work out which films a need's filters allow, using the keyword core.

    The filters are written against film fields: genres, but also cast.name
    and plot for Q5. A passage document has none of those, so the filters are
    resolved here and the vector search is then restricted to the films that
    survived. That also guarantees both systems retrieve under exactly the
    same constraints, which the comparison depends on.
    """
    filters = list(need.get("filters") or [])
    if not filters:
        return None
    payload = post(
        {"q": "*:*", "fq": ["doc_type:movie", *filters],
         "fl": "movie_id", "rows": 100000, "wt": "json"},
        solr_uri=uri,
        collection=collection,
    )
    return [str(doc["movie_id"]) for doc in payload["response"]["docs"]]


def query_params(vector: list[float], topk: int, movie_ids: list[str] | None,
                 source: str = "both") -> dict:
    """Build the Solr request against the passage core."""
    literal = "[" + ",".join(f"{value:.6f}" for value in vector) + "]"
    filters = []
    if movie_ids is not None:
        filters.append("{!terms f=movie_id}" + ",".join(movie_ids))
    if source != "both":
        filters.append(f"source:{source}")
    return {
        "q": f"{{!knn f=vector topK={topk}}}{literal}",
        "fq": filters,
        # The passage text is left out on purpose. At this size it would be
        # megabytes per query, and only the winning passages are ever shown.
        "fl": "id,movie_id,title,year,source,score",
        "rows": topk,
        "wt": "json",
    }


def fetch_texts(ids: list[str], uri: str, collection: str) -> dict[str, str]:
    """Look up the text of just the passages that won, for display."""
    if not ids:
        return {}
    payload = post(
        {"q": "{!terms f=id}" + ",".join(ids), "fl": "id,text", "rows": len(ids), "wt": "json"},
        solr_uri=uri,
        collection=collection,
    )
    return {doc["id"]: doc.get("text", "") for doc in payload["response"]["docs"]}


def pool_passages(payload: dict, method: str, limit: int | None) -> list[tuple[float, dict]]:
    """Group passages by film and rank the films.

    Returns the film's pooled score together with its best-scoring passage,
    which is what gets shown as the snippet.
    """
    scores: dict[int, list[float]] = defaultdict(list)
    best: dict[int, dict] = {}

    for doc in payload["response"]["docs"]:
        movie_id = int(doc["movie_id"])
        score = float(doc["score"])
        scores[movie_id].append(score)
        if movie_id not in best or score > float(best[movie_id]["score"]):
            best[movie_id] = doc

    ranked = sorted(
        ((pool(values, method), best[movie_id]) for movie_id, values in scores.items()),
        # Ties broken by movie_id so the same settings always give the same list.
        key=lambda item: (-item[0], int(item[1]["movie_id"])),
    )
    return ranked[:limit] if limit else ranked


def to_results(ranked: list[tuple[float, dict]], texts: dict[str, str]) -> list[Result]:
    """Turn pooled films into the shared Result shape."""
    return [
        Result(
            movie_id=int(doc["movie_id"]),
            title=doc.get("title"),
            year=doc.get("year"),
            score=score,
            # The passage that matched is a better snippet than a fixed
            # excerpt, because it is the part of the film the system reacted to.
            snippet=texts.get(doc["id"], "")[:300],
            matched_field=doc.get("source"),
        )
        for score, doc in ranked
    ]


def run_semantic(
    need: dict,
    *,
    uri: str = DEFAULT_SOLR_URI,
    collection: str = VECTOR_COLLECTION,
    pooling: str = "max",
    topk: int = DEFAULT_TOPK,
    limit: int | None = 100,
    source: str = "both",
) -> SearchResponse:
    """Search the passage vectors and return a ranked list of films."""
    if pooling not in POOLING:
        raise ValueError(f"unknown pooling method {pooling!r}; expected one of {POOLING}")
    if source not in ("both", "plot", "review"):
        raise ValueError(f"unknown source {source!r}; expected both, plot or review")

    vector = encode_query(need["need"])
    movie_ids = resolve_filters(need, uri)
    if movie_ids is not None and not movie_ids:
        return SearchResponse(results=[], query_params={"filters": need.get("filters")}, num_found=0)

    params = query_params(vector, topk, movie_ids, source)
    payload = post(params, solr_uri=uri, collection=collection, timeout=120)

    ranked = pool_passages(payload, pooling, limit)
    texts = fetch_texts([doc["id"] for _, doc in ranked], uri, collection)
    results = to_results(ranked, texts)

    passages = len(payload["response"]["docs"])
    if passages >= topk:
        # Solr gave us everything we asked for, so there were probably more
        # relevant passages it never looked at. Raise topK.
        print(f"warning: hit the topK limit of {topk} passages; results may be cut short")

    # The vector itself is huge and useless in a saved run, so record its size
    # rather than its contents.
    saved = dict(params, q=f"{{!knn f=vector topK={topk}}}<{len(vector)} numbers>")
    saved["fq"] = list(need.get("filters") or [])  # the readable form, not the id list
    saved["pooling"] = pooling
    saved["source"] = source
    return SearchResponse(
        results=results,
        query_params=saved,
        num_found=payload["response"].get("numFound"),
    )
