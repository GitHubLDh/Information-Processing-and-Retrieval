"""Automatic query rewriting/expansion for lexical retrieval.

This module generates low-weight expansion clauses for any need text. It uses
WordNet when available and never reads qrels or judged documents. The original
need remains the primary query; expansions are only additive boosts.
"""

from __future__ import annotations

import re
from copy import deepcopy
from typing import Any

TOKEN_RE = re.compile(r"[A-Za-z][A-Za-z'-]*")
STOPWORDS = {
    "a", "about", "after", "an", "and", "are", "as", "at", "away", "be",
    "before", "but", "by", "film", "films", "for", "from", "get", "he", "her",
    "hers", "him", "his", "home", "i", "in", "into", "is", "it", "its",
    "movie", "movies", "need", "of", "on", "or", "other", "others", "out",
    "reviewer", "reviewers", "reviews", "she", "story", "than", "that", "the",
    "their", "them", "then", "they", "this", "to", "up", "want", "was", "who",
    "whose", "with", "yet",
}
# Generic lemmas that tend to add noise rather than meaning.
GENERIC_LEMMAS = {
    "earth", "world", "globe", "home", "make", "get", "take", "good", "bad",
    "big", "small", "new", "old", "people", "person", "man", "woman", "thing",
    "things", "time", "year", "years", "way", "part", "place",
}
MAX_TERMS = 8
MAX_PER_KEYWORD = 2


def _wordnet():
    try:
        from nltk.corpus import wordnet as wn  # type: ignore
    except ImportError as exc:
        raise RuntimeError(
            "Automatic WordNet rewriting requires nltk. Install it with "
            "`python3 -m pip install nltk` and download data with "
            "`python3 -m nltk.downloader wordnet omw-1.4`."
        ) from exc
    try:
        wn.ensure_loaded()
    except LookupError as exc:
        raise RuntimeError(
            "WordNet data is missing. Download it with "
            "`python3 -m nltk.downloader wordnet omw-1.4`."
        ) from exc
    return wn


def extract_keywords(text: str, *, limit: int = MAX_TERMS) -> list[str]:
    """Return distinct content words from a query, in order."""
    keywords: list[str] = []
    seen: set[str] = set()
    for token in TOKEN_RE.findall(text.casefold()):
        token = token.strip("'-")
        if len(token) < 3 or token in STOPWORDS or token in seen:
            continue
        seen.add(token)
        keywords.append(token)
        if len(keywords) >= limit:
            break
    return keywords


def _normalize_lemma(name: str) -> str:
    return " ".join(part for part in name.replace("_", " ").casefold().split() if part)


def _lemma_tokens(text: str) -> set[str]:
    return {token.casefold() for token in TOKEN_RE.findall(text)}


def expand_terms(
    keywords: list[str],
    *,
    max_per_term: int = MAX_PER_KEYWORD,
    max_total: int = MAX_TERMS,
) -> list[dict[str, Any]]:
    """Expand keywords with WordNet synonyms/related lemmas.

    Returns dicts with ``term`` (Solr term/phrase), ``weight`` and ``source``.
    """
    wn = _wordnet()
    expansions: list[dict[str, Any]] = []
    seen: set[str] = set(keywords)
    for keyword in keywords:
        added = 0
        for synset in wn.synsets(keyword)[:3]:
            for lemma in synset.lemmas()[:4]:
                term = _normalize_lemma(lemma.name())
                if not term or term in seen:
                    continue
                tokens = _lemma_tokens(term)
                if not tokens or tokens & STOPWORDS:
                    continue
                if tokens & GENERIC_LEMMAS:
                    continue
                if keyword.casefold() in tokens and len(tokens) == 1:
                    continue
                # Keep expansions lexically close/simple; avoid noisy long variants.
                if len(tokens) > 3 or any(len(token) < 3 for token in tokens):
                    continue
                seen.add(term)
                weight = 0.2 if added == 0 else 0.1
                expansions.append({"term": term, "weight": weight, "source": keyword})
                added += 1
                if added >= max_per_term or len(expansions) >= max_total:
                    break
            if added >= max_per_term or len(expansions) >= max_total:
                break
        if len(expansions) >= max_total:
            break
    return expansions


def _as_solr_term(term: str) -> str:
    return f'"{term}"' if " " in term else term


def build_clauses(text: str, source: str) -> list[dict[str, Any]]:
    """Build weighted Solr boost clauses for a query text and field source."""
    field = "review_text" if source == "reviews" else "plot"
    keywords = extract_keywords(text)
    clauses: list[dict[str, Any]] = []
    for item in expand_terms(keywords):
        solr_term = _as_solr_term(item["term"])
        clauses.append(
            {
                "field": field,
                "term": solr_term,
                "weight": item["weight"],
                "source": item["source"],
                "clause": f"{field}:{solr_term}^{item['weight']:.1f}",
            }
        )
    return clauses


def rewrite_need(need: dict[str, Any]) -> dict[str, Any]:
    """Return a copy of ``need`` with automatic WordNet rewrite metadata.

    The function only computes rewrite clauses/metadata. It does not execute
    Solr requests and does not consult qrels or judged documents.
    """
    rewritten = deepcopy(need)
    text = str(rewritten.get("need") or "").strip()
    source = str(rewritten.get("source") or "story")
    if source not in {"story", "reviews"}:
        raise ValueError(f"unknown source {source!r}; expected 'story' or 'reviews'")

    clauses = build_clauses(text, source)
    params = rewritten.get("params")
    if isinstance(params, dict):
        params = dict(params)
        if clauses:
            params["rw"] = [item["clause"] for item in clauses]
            if source == "reviews":
                params["childq"] = "{!edismax v=$text bq=$rw}"
            else:
                params["q"] = "{!edismax v=$text bq=$rw}"
        rewritten["params"] = params

    rewritten["rewrite"] = {
        "mode": "wordnet_auto",
        "field": "review_text" if source == "reviews" else "plot",
        "clauses": [item["clause"] for item in clauses],
        "terms": [
            {
                "term": item["term"],
                "weight": item["weight"],
                "source": item["source"],
            }
            for item in clauses
        ],
        "evidence": "automatic WordNet expansion from query text only",
    }
    return rewritten
