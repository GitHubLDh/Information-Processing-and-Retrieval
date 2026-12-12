# Information Processing and Retrieval

Course project for **Information Processing and Retrieval (PRI)**, M.EIC, FEUP.

## Idea

Build a searchable movie collection by combining:
- **Kaggle movies dataset** — structured metadata (title, year, genre, cast, ratings, etc.)
- **Wikipedia plot summaries** — long free-text plot descriptions, fetched via the Wikipedia/MediaWiki API and linked to each movie

The goal is a document collection suitable for text-based search, where each document = a movie's metadata + its Wikipedia plot.

## Status

- [x] Topic and data sources selected
- [x] Data collection pipeline (Kaggle + Wikipedia API join)
- [x] Exploratory data analysis / dataset characterization
- [x] Information needs defined
- [x] Solr indexing, Setup A/B retrieval runs, pooled judgments, and evaluation metrics (Milestone 2)
- The natural-language A/B runs use the same needs and constraints. See the [retrieval experiments](docs/query_specification.md) and [current judgment coverage and results](eval/output/results.md).
- [x] M3 lexical runner, config format and rejected-variant experiments (P1)
- [x] Flask search page over the shared registry; semantic/hybrid degrade gracefully (P1)
- [x] Rubric-based query rewriting experiment (P1, static/manual baseline)
- [x] Automatic WordNet query rewriting system/workflow (P1, for arbitrary queries)
- [ ] Semantic retrieval and vector field (Milestone 3, P2)
- [ ] Query encoding and hybrid retrieval (Milestone 3, P3)
- [ ] Final multi-system evaluation and report (Milestone 3, P4)

P1 details: [M3 lexical changes](docs/m3_lexical.md),
[query rewriting](docs/query_rewriting.md), [P1 handoff](docs/p1_handoff.md),
and the [Flask page](web/README.md). The final M3 lexical system is frozen M2
Setup B; no lexical change was adopted. Query rewriting now has an automatic
WordNet mode for arbitrary queries (`m3_rewrite_wordnet`); the old rubric
rewrite is kept as a static historical experiment.

## Milestones

1. **Data Preparation** — collect, clean, and characterize the dataset
2. **Information Retrieval** — index with Solr, run and evaluate free-text queries
3. **Search System** — add semantic retrieval, compare approaches

## Repository structure

```
data/
  raw/       original Kaggle CSVs (movies, cast, crew, genres, reviews) — never edit these
  sample/    small 75-movie subset for testing scripts before running on full data
  interim/   per-stage cleaned outputs plus cached Wikipedia API responses
  final/     the final joined document collection, ready for Solr indexing

scripts/
  make_sample.py          builds data/sample/ from data/raw/
  clean_movies.py         cleans movies.csv + reviews.csv -> data/interim/
  aggregate_cast_crew.py  aggregates cast/crew rows -> data/interim/castcrew_agg.csv
  link_wikidata.py        links movies to Wikipedia via Wikidata
  wiki_fetch.py           caches Wikipedia API responses in data/interim/wikipedia_responses.jsonl
  wiki_parse.py           extracts plots -> data/interim/wikipedia_plot.csv
  build_collection.py     joins interim files -> data/final/collection.jsonl + Solr upload file
  solr_client.py          runs Setup A or B query files and writes JSON and TREC runs
  trec_eval_run.py        THE shared evaluation script: trec_eval metrics for any saved runs (see eval/README.md)
  quick_metrics.py        plain-Python fallback for trec_eval_run.py when trec_eval is not installed
  build_p1_pool.py        builds the unjudged P1 candidate pool from saved runs
  demo_queries.py         prints a side-by-side A/B demo against the running index
  verify_index.py         checks the indexed collection against the source documents
  fuse.py                 merges two or more TREC runs with RRF or weighted score fusion
  cross_encoder_rerank.py re-ranks Setup B's top-X with a MiniLM cross-encoder over plot/review passages

eval/
  README.md         evaluation workflow and directory layout
  pool.py           unions A/B top-20 runs into the pooled judgment set
  judge.py          interactive relevance-judging helper
  pool_m3.py        pools any number of runs (headline systems to depth 20) for judging
  metrics.py        Setup A vs B report: P@k, MAP, nDCG, recall, PR curves, and LaTeX tables
  data/
    pool.csv        pooled candidate set
    qrels.csv       cumulative manual grades (including earlier pools)
    qrels_milestone2.csv  frozen manual grades for fixed-candidate experiments
    qrels_template.csv  blank judgment sheet
    evidence.csv    pooled evidence used in manual judging
  judging/          human-readable movie evidence sheets used during manual grading
  output/
    results.md      current metrics or pending judgment coverage
    pr_curve.pdf    current mean precision–recall chart used in the report

search/         shared result contract, registry and Solr/TREC helpers
web/            Flask demo page over the shared registry (see web/README.md)
docs/           experiment notes, M3 logs and the P1-to-P4 handoff
```

## Requirements

- Python 3.10+
- `trec_eval` v10.0 on PATH to reproduce the current evaluation
- Docker Desktop / Docker Engine (for Solr, and optionally Ollama for HyDE: no
  Ollama install is needed on the host)
- `curl`, `jq` (Solr startup/verification)
- `latexmk` with `pdflatex` (report build)
- Python packages:

```bash
python3 -m pip install requests pandas beautifulsoup4 jsonschema flask
```

Semantic search, the hybrid, HyDE and cross-encoder reranking also need
`sentence-transformers` (`python3 -m pip install sentence-transformers`).

`matplotlib` is only needed for the optional EDA charts. For the automatic
WordNet query-rewriting experiment, also install `nltk` and download the WordNet
data:

```bash
python3 -m pip install nltk
python3 -m nltk.downloader wordnet omw-1.4
```

## Running the project

Run all commands from the repository root.

### 1. Build the collection

```bash
python3 scripts/clean_movies.py
python3 scripts/aggregate_cast_crew.py
python3 scripts/link_wikidata.py data/interim/movies_clean.csv
python3 scripts/wiki_fetch.py
python3 scripts/wiki_parse.py
python3 scripts/build_collection.py
```

This produces `data/final/collection.jsonl` and `data/final/solr_documents.json`.
`link_wikidata.py` and `wiki_fetch.py` call external APIs and checkpoint their
progress, so rerunning resumes instead of starting over. If `data/final/` already
exists, skip to step 2.

### 2. Start Solr and index

```bash
bash solr/startup.sh
python3 scripts/verify_index.py
```

`startup.sh` recreates the `solr_pri` container and wipes/reindexes the `movies`
core, so do not run it while an index you need is already loaded.

Semantic search and the hybrid also need the passage vector core. Building it
embeds about 56,000 passages, which takes roughly 20 minutes on a laptop CPU:

```bash
bash solr/vector_startup.sh
python3 scripts/chunk_text.py
python3 scripts/embed_chunks.py
python3 scripts/index_vectors.py
```

Optional, only for HyDE on a new query typed into the search page (the five
evaluation needs use the hypothetical documents saved in `queries/hyde/`):

```bash
bash solr/ollama_startup.sh
```

This runs Ollama in a Docker container (`ollama_pri`, port 11434) and downloads
`llama3.1:8b` once into a Docker volume (about 5 GB). On a CPU, generating the
hypothetical plot and review takes one to a few minutes per new query.

### 3. Run retrieval

```bash
python3 scripts/solr_client.py --queries queries/setup_a --setup A
python3 scripts/solr_client.py --queries queries/setup_b --setup B
python3 scripts/demo_queries.py
```

The two `solr_client.py` calls write `runs/A_Q*.json`, `runs/B_Q*.json`,
`runs/A.run`, and `runs/B.run`. `demo_queries.py` prints a side-by-side A/B
comparison without writing files.
B reranks the top 20 plot matches using their overviews. Review searches are identical in both setups.

### 4. Evaluate

Build the shared pool from the top 20 results of both setups, then judge the
pooled candidates. Judgments are saved to `eval/data/qrels.csv` as you go, so you
can resume later without re-entering grades:

```bash
python3 eval/pool.py
python3 eval/judge.py --judge "Your Name"
python3 eval/metrics.py
```

The judge accepts grades `0` (not relevant), `1` (partially relevant), and `2`
(highly relevant). It skips candidates already judged; use `--review` to revisit
existing grades. See [eval/README.md](eval/README.md) for the full judging
workflow and options.

### 5. Search page (optional demo)

```bash
python3 web/app.py
```

Open <http://127.0.0.1:5000/>. The page runs every system: four keyword ones
(M2-A, M2-B, the M3 baseline and its WordNet rewrite), semantic embedding
search, HyDE, the keyword + semantic hybrid (the best system in the
evaluation) and the hybrid reranked by a cross-encoder. Semantic and hybrid need the vector core; HyDE on a new query
needs the Ollama container. See [web/README.md](web/README.md) for Solr overrides
and details.

### 6. Build the report

```bash
cd report
latexmk -pdf main.tex
```

The PDF is written to `report/main.pdf`. Run `latexmk -c main.tex` from
`report/` to clear intermediate build files while keeping the PDF.

### Shortest end-to-end path

With the indexed `movies` core running and `data/final/` available:

```bash
python3 scripts/verify_index.py
python3 scripts/solr_client.py --queries queries/setup_a --setup A
python3 scripts/solr_client.py --queries queries/setup_b --setup B
python3 eval/pool.py
python3 eval/judge.py --judge "Your Name"
python3 eval/metrics.py
cd report && latexmk -pdf main.tex
```

After changing a run, rebuild the pool and judge any new candidates. The terminal
judge saves directly. When using the offline judging page, save its CSV export
as `eval/data/qrels.csv` before computing metrics.
