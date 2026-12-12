# Movie retrieval evaluation

This directory contains the workflow for building a shared candidate pool,
assigning relevance judgments, and comparing Setup A and Setup B.
The workflow is organized into separate sections:

- `eval/data/qrels.csv` is the authoritative, cumulative manual judgment file. The fixed-pool experiment reads the separate 135-grade snapshot in `eval/data/qrels_milestone2.csv`.
- `eval/data/pool.csv`, `evidence.csv` and `qrels_template.csv` are regenerated from the current rankings and collection.
- `eval/judging/` stores the human-readable evidence sheets for manual judging.
- `eval/output/` stores the generated metrics tables and PR-curve outputs.
- the top-level scripts remain in `eval/` for the everyday workflow.

Run commands from the repository root.

## Evaluation flow

1. Run Setup A and Setup B retrieval to produce ranked run files under `runs/`.
   Every need must have a saved ranking. For a query with zero hits, keep its
   empty per-query JSON as the TREC format has no row for it.
2. Build the pooled candidates with `pool.py`. It combines each setup's top 20
   results for every query and deduplicates movies by `movie_id`.
3. Judge each pooled candidate, assigning a relevance grade of 0, 1, or 2.
4. Calculate metrics with `metrics.py`, which converts the rankings and
   judgments to TREC format and calls `trec_eval`.
5. Current tables and precision-recall charts are written to `eval/output/`. The report loads its natural-language A/B charts directly from this directory.

## Build the pool

If `eval/data/pool.csv` is missing or the retrieval runs have changed, build or rebuild
the pool and its evidence files:

```bash
python3 eval/pool.py
```

This requires the A/B run files under `runs/` and
`data/final/collection.jsonl`. It writes `eval/data/pool.csv`,
`eval/data/qrels_template.csv`, `eval/data/evidence.csv`, and human-readable
judging sheets under `eval/judging/`.
Rebuilding the pool may add candidates; those need judgments before final
evaluation.
The offline judging page in `eval/judging/index.html` includes the rebuilt
pool and the grades already in `qrels.csv` at generation time. Its export
keeps historical judgments outside the current pool. Save the exported CSV as
`eval/data/qrels.csv` before running metrics. Use one grading session at a time.

## Judge candidates in the terminal

Start an interactive session for all queries:

```bash
python3 eval/judge.py --judge "Your Name"
```

To judge one query only, specify its ID:

```bash
python3 eval/judge.py --judge "Your Name" --qid Q1
```

The judge displays each movie's overview, matching plot/review snippets, and
ranks in Setup A and B. Grade each candidate:

- `2` — highly relevant: explicit evidence satisfies the information need.
- `1` — partially relevant: evidence is weak, indirect, or mixed.
- `0` — not relevant: no supporting evidence, or the evidence contradicts the need.

Use `s` to skip, `p` to go to the previous candidate, `q` to save and quit, and
`?` to show help. Each grade is saved to `eval/data/qrels.csv` immediately.
Already graded candidates are skipped by default, so you can resume a session.

To review existing grades:

```bash
python3 eval/judge.py --judge "Your Name" --review
```

When reviewing, press Enter to keep the current grade or enter `0`, `1`, or `2`
to change it. The `judge` column records the name supplied with `--judge`.

For historical comparisons, `python3 eval/seed_qrels.py` can regenerate the
preliminary sheet locally. Manual grading superseded those seed grades.

## Evaluate any system (shared script)

Every system is scored with one script, `scripts/trec_eval_run.py`, so all
numbers in the report are comparable. With no arguments it scores the headline
systems pooled to depth 20 in `eval/pool_m3.py`: A, B, M3_DEEP, semantic,
hybrid_rrf, w_minmax (the weighted hybrid), HyDE and the cross-encoder runs
(CE_B*, CE_W*, CE12_*).

```bash
python3 scripts/trec_eval_run.py
python3 scripts/trec_eval_run.py --per-query --csv eval/output/systems.csv
python3 scripts/trec_eval_run.py B M3_MM2 runs/M3_MM70.run   # names or paths
```

The evaluation method is fixed for every system:

- **Judgments:** manual grades 0/1/2 in `eval/data/qrels.csv` (criteria under
  "Judge candidates in the terminal" below), pooled from every system's top 20.
- **Binary relevance:** grade >= 1 (`--threshold 1`); `--threshold 2` is the
  strict variant. nDCG@10 uses the grade itself as gain.
- **Depth:** each run is cut to rank 20 by its saved rank before scoring
  (`--cutoff 20`). Runs saved to depth 100 are not credited for relevant films
  below rank 20, which A and B never return. Only MAP depends on this, but the
  difference is large: M3_DEEP scores MAP 0.506 on the full run and 0.351 at
  depth 20. `--cutoff 0` keeps the whole run, for diagnostics only.
- **Measures:** P@5, P@10, AP/MAP, nDCG@10, Recall@20 (pooled recall) and
  MRR@10, as defined below. Means are unweighted over the five needs; a need a
  run returns nothing for scores 0.
- **Unjudged films** count as not relevant. The `unjudged` column reports how
  many a run has in its top 20; a non-zero count means the run is not yet
  covered by the pool, so judge those films before reporting it.

Ablation runs (`semantic_avg`, `semantic_sum`, `w_zscore`, `w_none`, `chunk_*`) are only
pooled to depth 10, so report P@5, P@10, nDCG@10 and MRR@10 for them, not
MAP or Recall@20.

### Combined system

`scripts/combined_system.py` builds the hybrid with a WordNet-expanded lexical
half (`runs/hybrid_wordnet.run`): it reruns the WordNet rewrite of Setup B to
depth 100 (`runs/rewrite_wordnet100.run`, whose top 20 matches
`runs/rewrite_wordnet.run`) and merges it with `runs/semantic.run` exactly as
`runs/w_minmax.run` was made. It is pooled to depth 20 like the other
headline systems and needs Solr with the keyword core plus `nltk` and the
WordNet data.

### All-systems tables and plots

`eval/compare_systems.py` scores every system with the same script and writes
everything the results discussion uses: `systems.csv` (per need and mean),
`systems_pr.csv`, `systems.md`, and the LaTeX tables `systems_table.tex`,
`systems_per_need_table.tex` and `rerank_table.tex`. `eval/plot_systems.py`
draws `systems_heatmap.pdf`, `systems_pr.pdf` and `rerank_cost.pdf` from those
CSVs (matplotlib only, no trec_eval needed).

```bash
python3 eval/compare_systems.py     # needs trec_eval on PATH
python3 eval/plot_systems.py
```

### Cross-encoder reranking

`scripts/cross_encoder_rerank.py` reranks a first stage's top 20/50/100. The
default reranks Setup B (`CE_B*`); the best system is reranked from its saved run:

```bash
python3 scripts/cross_encoder_rerank.py --first-stage runs/w_minmax.run --tag CE_W \
    --report eval/output/cross_encoder_rerank_hybrid.md
python3 scripts/cross_encoder_rerank.py --model cross-encoder/ms-marco-MiniLM-L-12-v2 \
    --first-stage runs/w_minmax.run --tag CE12_W --report eval/output/cross_encoder_rerank_l12_hybrid.md
```

Add `--from-runs` to rebuild a report from the saved runs after new judgments
(run it where trec_eval is on PATH so the report uses trec_eval).

The rerank runs record their own time per query, but `CE_W*` read the hybrid
from a saved run. `scripts/time_first_stage.py` times the first stages per
query (B's lexical query, and the hybrid's lexical query, passage search and
fusion; median of 5 after a warm-up) and checks the fused list against
`runs/w_minmax.run`. It needs Solr with both cores (`solr/startup.sh`,
`solr/vector_startup.sh`, then `scripts/chunk_text.py`, `scripts/embed_chunks.py`
and `scripts/index_vectors.py`). It writes `eval/output/first_stage_latency.csv`
and `.md`, which `compare_systems.py` adds to the rerank times so the tables
show total time per query.

`scripts/quick_metrics.py` reimplements the same measures in Python (without
MRR@10) for machines without trec_eval. Report the trec_eval numbers.
`eval/metrics.py` below is the original Setup A vs B report with
precision-recall curves and LaTeX tables; it uses the same conventions.

## Calculate and interpret metrics

After judging, calculate the results:

```bash
python3 eval/metrics.py
```

Use the [trec_eval v10.0 release](https://github.com/usnistgov/trec_eval/tree/v10.0)
on `PATH` to reproduce the current curves. Version 10 rounds recall cutoffs to
the nearest document count. Version 9 can give different interpolated precision
and 11-point average values for the same rankings and grades.
It reads the A/B rankings and `eval/data/qrels.csv`, writes temporary TREC qrels and
run files, and calls `trec_eval` with `-q` for per-query and aggregate values.
Following the tutorial's `solr_to_trec.py`, the run files keep each Solr score
and use the position in the saved ranking as the TREC rank; `trec_eval` sorts
by score, so equal scores are resolved by its own tie-breaking.

By default, grades 1 and 2 count as relevant for binary metrics
(`--threshold 1`); `--threshold 2` counts only grade 2 as relevant. If grades are missing, the script writes coverage and paired precision bounds to
`results.md`, `results.csv` and `results.json` under `eval/output/` and removes
stale final tables and charts from that directory. The default ranking depth is 20
(`--cutoff 20`).

It reports the corresponding `trec_eval` measures for each query and as
averages across queries:

- **P@5 / P@10 (precision):** proportion of the first 5 or 10 results that are
  relevant under the selected threshold (`trec_eval -m P.5,10`).
- **AP / MAP (average precision / mean average precision):** rewards relevant
  results that appear early in the ranking. AP is per query; MAP is its mean
  across queries (`trec_eval -m map`).
- **nDCG@10:** measures ranking quality in the top 10 using graded judgments.
  `trec_eval` uses the qrel grade as the gain, so grade 2 contributes twice as
  much as grade 1, and relevant results near the top contribute more
  (`trec_eval -m ndcg_cut.10`).
- **Recall@20:** proportion of all judged-relevant pooled candidates found in
  the top 20 (`trec_eval -m recall.20`).
- **MRR@10 (mean reciprocal rank at 10):** based on the rank of the first
  relevant result in the top 10; earlier is better (`trec_eval -M 10 -m
  recip_rank`).

Queries with no relevant judged candidates have undefined AP, nDCG, and recall
and are omitted from the corresponding averages.

### Precision-recall curve

The precision-recall data comes directly from `trec_eval`'s
`iprec_at_recall_0.00` through `iprec_at_recall_1.00` measures, as in the
tutorial's `plot_pr_curve.py`. `11pt_avg` is reported as the area under the
curve (AUC). For the mean curve, the script averages each of the 11 recall
levels across queries, separately for Setup A and B. It also writes
tutorial-style per-query plots for each setup, labelled with AP, AUC, and P@10.
At a given recall level, higher interpolated precision generally indicates
better retrieval.

## Generated files

By default, `metrics.py` writes its outputs to `eval/output/`:

- `results.csv`, `results.json`, and `results.md`: per-query and aggregate
  metrics, including the Setup B minus Setup A differences.
- `results_table.tex`, `results_per_query_table.tex`, and
  `results_compact_table.tex`: LaTeX tables for the report.
- `pr_curve.csv` and `pr_curve_mean.csv`: per-query precision-recall points and
  the 11-point mean curve, both from `trec_eval`.
- `pr_curve.tex` and, when `pdflatex` is installed, `pr_curve.pdf`: mean chart
  source and compiled chart.
- `pr_curve_A.tex`/`pr_curve_A.pdf` and `pr_curve_B.tex`/`pr_curve_B.pdf`:
  per-query plots in the tutorial's `plot_pr_curve.py` style.

The [current mean curve](output/pr_curve.pdf) and the per-query charts for
[Setup A](output/pr_curve_A.pdf) and [Setup B](output/pr_curve_B.pdf) use the
natural-language runs. The hand-written query charts are preserved at Git
revision `74e164f` under `report/figures/`. The earlier Python tables and curves
are available in the [original evaluation snapshot](https://github.com/GitHubLDh/Information-Processing-and-Retrieval/tree/f06387fe46592d9c44279da862e73639a4100915/eval).
The [controlled experiments](../docs/query_specification.md) use the frozen
judgments. The [current results](output/results.md) use the unrestricted A/B runs
and all 219 manual grades. All 100 pairs in the current top-20 pool are judged.
