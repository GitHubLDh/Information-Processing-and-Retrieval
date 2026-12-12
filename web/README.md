# Flask search page

A small demo interface over the shared retrieval registry. It does not write
run files and does not change the frozen M2 query builders.

## Run

Install the root requirements (including `flask`), start/index Solr as usual,
then:

```bash
python3 web/app.py
```

Open <http://127.0.0.1:5000/>.

While editing `templates/index.html` or `static/style.css`, enable live reload so
you only need to refresh the browser after a change:

```bash
PRI_WEB_DEBUG=1 python3 web/app.py
```

Override the defaults when needed:

```bash
PRI_SOLR_URI=http://127.0.0.1:18984/solr \
PRI_SOLR_COLLECTION=movies \
PRI_WEB_PORT=5000 \
PRI_WEB_DEBUG=1 \
python3 web/app.py
```

## What the page does

- `/` shows the query form, system dropdown and the five saved M3 needs as
  clickable examples. The hybrid is selected by default, as the best system in the
  evaluation.
- `/search?q=...&system=...&source=...` calls
  `registry.search_response()` with the selected system.
- Systems, as named in the dropdown: four keyword ones (plot only = M2-A;
  plot + overview rerank = M2-B; the M3 baseline, which is the same as M2-B;
  the M3 baseline + WordNet synonyms), two semantic ones (embedding search;
  HyDE) and two hybrids (keyword + semantic, the best in the evaluation; the
  same reranked by a cross-encoder).
- `semantic` searches the passage vectors in the `movies_vec` core and scores a
  film by its best passage (the evaluated `runs/semantic.run`). `hybrid` merges
  M2-B's ranking (top 100) with the semantic one by min-max weighted fusion,
  the best system in the Milestone 3 evaluation (`runs/w_minmax.run`); for the
  five evaluation needs both reproduce the saved runs exactly. Both need the
  vector core built (`solr/vector_startup.sh`, then `scripts/chunk_text.py`,
  `scripts/embed_chunks.py`, `scripts/index_vectors.py`) and
  `sentence-transformers`; the page loads the embedding model at start-up so
  the first search does not wait for it. A hybrid result's matched field says
  which search found it: `lexical`, `semantic` or `lexical+semantic`.
- `hybrid + cross-encoder` reranks the hybrid's top 20 with
  `cross-encoder/ms-marco-MiniLM-L-6-v2`, reusing the code that produced
  `runs/CE_W20.run` (same order for the five evaluation needs). It takes about
  3-7 s per query on a CPU and, in the evaluation, ranks slightly worse than the
  plain hybrid: it is there to compare. Reranked results show `cross-encoder` as
  their matched field and the passage the model scored highest as the snippet.
- `HyDE` uses the saved hypothetical documents for the five example needs. A new
  query asks Ollama to write one first, which needs `bash solr/ollama_startup.sh`
  (Ollama in Docker) and takes one to a few minutes on a CPU.
- `source=story` searches `plot`; `source=reviews` uses the parent/child review
  join. Review needs such as Q1/Q2 should use the latter.
- `M3-lexical` uses the current frozen M3 baseline: Setup B's Solr parameters,
  including the top-20 overview rerank for story needs.
- `M3-rewrite` keeps the same baseline and adds low-weight WordNet-derived
  `bq` clauses at query time (automatic; no qrels/judged docs). It requires
  `nltk` and the WordNet corpus.
- Results show rank, poster thumbnail, title, year, score, matched field, a
  roughly 240-character snippet centred on the first matching query term, and
  a Wikipedia link when the movie has one. The page also shows Solr's
  `numFound` and measured search latency.

Plot text and Wikipedia URLs are display-only lookups from
`data/final/collection.jsonl`; they are not added to the frozen Solr `fl`
parameter. If that file is unavailable, the snippet falls back to the
`overview` returned by Solr and no Wikipedia link is shown.

Posters come from the `poster_path` values in
`data/interim/movies_clean.csv`, turned into TMDB image URLs at display time.
They are also display-only: the Solr index, schema, qrels and saved runs are
unchanged. If the CSV is missing, a poster path is empty, or the browser cannot
reach TMDB, the result card shows a styled fallback tile instead of a broken
image.

## Error handling

- Empty query: the form is redisplayed with a message.
- Unknown `system`: a clear 400 page lists the available systems.
- Solr unreachable or HTTP error: a 502 page reports the endpoint.
- Bad query/config: a 400 page reports the underlying validation message.

Free-text web searches deliberately omit the genre filters used by the saved
Q1–Q5 runner configs, so web results are a demo and are not comparable with the
evaluation runs.
