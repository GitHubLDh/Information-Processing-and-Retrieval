# HyDE: hypothetical document embeddings

*Experimental arm, reported as a negative result. Evaluated with `trec_eval` on
the fully judged Milestone 3 pool (369 of 369 candidates graded in
`eval/data/qrels.csv`).*

## Motivation

Plain semantic retrieval encodes the information need directly and searches the
passage index for the nearest passages. That works when the need reads like the
text we indexed, but an information need is short and keyword-like, while the
plots and reviews it must match are long and narrative. Hypothetical Document
Embeddings (HyDE) try to close that gap: ask a language model to write a
hypothetical plot and review that would satisfy the need, then encode *that*
text instead of the raw query.

## Design

HyDE reuses the existing semantic primitives unchanged (`search/hyde.py`); it
does not modify `search/semantic.py`.

- A hypothetical plot and review are generated per need with Ollama
  (`llama3.1:8b` by default, overridable via `PRI_HYDE_MODEL` / `PRI_OLLAMA_URL`
  / `PRI_HYDE_TIMEOUT`).
  `bash solr/ollama_startup.sh` runs Ollama in Docker (container `ollama_pri`,
  port 11434) and pulls the model once, so no Ollama install is needed.
- The generated text is embedded with `all-MiniLM-L6-v2` and searched against the
  same `movies_vec` passage core, using best-passage (max) pooling, exactly as
  plain semantic search does.
- For a review-sourced need the hypothetical review is placed first in the query
  text, mirroring the field emphasis of the real index.
- Generated documents are cached per need under `queries/hyde/` by
  `scripts/hyde_generate.py`, so evaluation is reproducible and does not depend
  on the model at scoring time. A web query with no cached document falls back
  to generating one on demand.

Generate or refresh the cached documents with:

```bash
python3 scripts/hyde_generate.py
```

Run the HyDE system into a TREC run file:

```bash
python3 scripts/search_hyde.py --queries queries/setup_b --output runs/hyde.run --run-id HYDE
```

## Results

`hyde` is a headline system in `eval/pool_m3.py`, so it is scored by the shared
script like every other system:

```bash
python3 scripts/trec_eval_run.py hyde semantic hybrid_rrf --per-query
```

Aggregate scores (run cut to depth 20, binary relevance at grade >= 1):

| System | P@10 | AP | nDCG@10 | Recall@20 | MRR@10 |
|---|---:|---:|---:|---:|---:|
| Semantic (passages, max) | 0.540 | 0.204 | 0.499 | 0.346 | 0.829 |
| Hybrid (RRF) | 0.660 | 0.329 | 0.609 | 0.419 | 0.900 |
| **HyDE** | **0.340** | **0.112** | **0.281** | **0.251** | **0.695** |

Per-need scores for HyDE:

| Query | P@5 | P@10 | AP | nDCG@10 | Recall@20 | MRR@10 |
|---|---:|---:|---:|---:|---:|---:|
| Q1 | 0.400 | 0.400 | 0.058 | 0.313 | 0.102 | 1.000 |
| Q2 | 0.600 | 0.500 | 0.099 | 0.358 | 0.154 | 1.000 |
| Q3 | 0.200 | 0.500 | 0.145 | 0.356 | 0.300 | 0.333 |
| Q4 | 0.000 | 0.100 | 0.012 | 0.037 | 0.077 | 0.143 |
| Q5 | 0.200 | 0.200 | 0.247 | 0.340 | 0.625 | 1.000 |

## Interpretation

HyDE scores below plain semantic retrieval on every aggregate measure and below
the hybrid on all of them. The damage is clearest on Q3, the topic-based need
that semantic search handles best: plain semantic reaches perfect P@10 (1.000)
and nDCG@10 0.928, while HyDE falls to P@10 0.500 and nDCG@10 0.356. HyDE's
comparatively strongest cell is Q5 (AP 0.247, Recall@20 0.625), and even there it
trails the hybrid.

The likely cause is that the hypothetical document is a plausible *generic* film
rather than a description of the films we actually indexed. The language model
invents believable plot and review prose, but that prose tends to describe film
conventions and genre vocabulary rather than the specific situations that make a
film relevant. The embedded query therefore drifts away from the real passages
instead of toward them. This is the same limitation the semantic case studies
identify for opinion-based needs: embedding similarity captures topic, and a
hallucinated document adds fluent but ungrounded topic text rather than sharper
evidence.

## Decision

HyDE is recorded as a negative result rather than adopted into the headline
systems. It stays available as an experimental arm through
`scripts/search_hyde.py`, is pooled and scored like the other systems, and is
excluded from the report's headline comparison.
