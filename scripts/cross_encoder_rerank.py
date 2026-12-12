#!/usr/bin/env python3
"""Re-rank Setup B's top-X films with a cross-encoder.

B's overview rerank (reRankDocs=20) is still lexical: a film only moves up if
its overview shares words with the need. A cross-encoder reads the need and a
passage together, so "astronauts stranded far from Earth" can match "left
behind on Mars after the crew evacuates" by meaning, not by shared words.

For each need:

  1. First stage. B's exact Solr query (search.lexical.query_params(need, "B"))
     with rows raised to 100. Ranks 1-20 are B's frozen run, overview rerank
     included; ranks 21-100 are the plain BM25 order that B never reranked.
  2. Passages. Story needs: the overview, plus the plot cut into passages.
     Review needs: every review cut into passages. Cutting reuses
     scripts/chunk_text.py (150 words, 30 shared, so about 200 tokens), which
     keeps every pair well under the model's 512-token limit instead of letting
     it silently drop the end of a long plot.
  3. Scoring. cross-encoder/ms-marco-MiniLM-L-6-v2 scores every
     (need, passage) pair. A film scores as its best passage (max pooling,
     as in search/semantic.py): one on-topic scene is enough.
  4. The top X films are re-sorted by that score. Films X+1..100 keep B's
     order underneath, so recall@100 cannot change.

For each X in --depths (default 20,50,100) this writes runs/CE_B{X}.run and
runs/CE_B{X}_Q*.json (with per-query latency), plus runs/B100.run, the
"before" list. X=20 swaps B's lexical rerank for the cross-encoder on the same
20 films: does it beat B's own rerank? X=100 asks whether it pulls relevant
films up from ranks 21-100 into the top 20.

The before/after lists, metrics and latency go to
eval/output/cross_encoder_rerank.md.

    python scripts/cross_encoder_rerank.py
    python scripts/cross_encoder_rerank.py --depths 20,100 --words 200 --overlap 40
    python scripts/cross_encoder_rerank.py --first-stage runs/w_minmax.run --tag CE_W \
        --report eval/output/cross_encoder_rerank_hybrid.md
    python scripts/cross_encoder_rerank.py --from-runs   # rebuild the report only

--from-runs skips Solr and the model: it reads the saved runs (B100.run, or
--first-stage, and the CE JSONs) and rewrites the report, e.g. after new
judgments.

Needs Solr (unless --first-stage is given) and sentence-transformers.
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
for candidate in (ROOT, ROOT / "scripts", ROOT / "eval"):
    if str(candidate) not in sys.path:
        sys.path.insert(0, str(candidate))

import common  
import quick_metrics  
from chunk_text import split_into_passages  
from search import Result, write_run  
from search.lexical import query_params  
from search.solr import DEFAULT_COLLECTION, DEFAULT_SOLR_URI, post  

MODEL_NAME = "cross-encoder/ms-marco-MiniLM-L-6-v2"
MAX_LENGTH = 512
COLLECTION = ROOT / "data" / "final" / "collection.jsonl"
REPORT = ROOT / "eval" / "output" / "cross_encoder_rerank.md"
TOP = 20  # the cut-off the objective is about: ranks 21-100 -> top 20


# --------------------------------------------------------------------------
# First stage
# --------------------------------------------------------------------------

def first_stage_solr(need: dict, depth: int, uri: str, collection: str) -> tuple[list[tuple[int, float]], float]:
    """Run B's query with ``rows=depth``; return [(movie_id, score)] and ms."""
    params = dict(query_params(need, "B"))
    params["rows"] = depth
    started = time.perf_counter()
    payload = post(params, uri, collection)
    elapsed = (time.perf_counter() - started) * 1000
    ranked = [(int(doc["movie_id"]), float(doc["score"])) for doc in payload["response"]["docs"]]
    return ranked, elapsed


def first_stage_run(path: Path, depth: int) -> dict[str, list[tuple[int, float]]]:
    """Read candidates from a saved TREC run instead of asking Solr."""
    rows: dict[str, list[tuple[int, int, float]]] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            qid, _, docid, rank, score, _ = line.split()
            rows.setdefault(qid, []).append((int(rank), int(docid), float(score)))
    return {qid: [(d, s) for _, d, s in sorted(entries)[:depth]] for qid, entries in rows.items()}


# --------------------------------------------------------------------------
# Passages and scoring
# --------------------------------------------------------------------------

def load_films(ids: set[int], path: Path) -> dict[int, dict]:
    """Stream the collection and keep only the candidate films."""
    films: dict[int, dict] = {}
    with path.open(encoding="utf-8") as handle:
        for line in handle:
            film = json.loads(line)
            if int(film["movie_id"]) in ids:
                films[int(film["movie_id"])] = film
    return films


def film_passages(film: dict, source: str, words: int, overlap: int) -> list[str]:
    """The text the cross-encoder reads for one film, cut to fit the model.

    Story needs read the overview (what B's own rerank reads) and the plot.
    Review needs read the reviews, which is what B's review query matches.
    """
    if source == "reviews":
        passages = []
        for review in film.get("reviews") or []:
            passages += split_into_passages((review.get("text") or "").strip(), words, overlap)
        return passages
    passages = split_into_passages((film.get("overview") or "").strip(), words, overlap)
    return passages + split_into_passages(film.get("plot") or "", words, overlap)


def load_model(name: str, max_length: int):
    try:
        from sentence_transformers import CrossEncoder
    except ImportError:
        raise SystemExit("sentence-transformers is missing: pip install sentence-transformers") from None
    model = CrossEncoder(name, max_length=max_length)
    model.predict([("warm up", "the first call pays for lazy setup")])  # keep it out of the timings
    return model


def score_films(model, need: str, candidates: list[int], films: dict[int, dict],
                source: str, words: int, overlap: int, batch_size: int):
    """Return {movie_id: (score, best passage)} and the number of pairs scored."""
    pairs, owners = [], []
    for movie_id in candidates:
        for passage in film_passages(films.get(movie_id, {}), source, words, overlap):
            pairs.append((need, passage))
            owners.append(movie_id)
    scores = model.predict(pairs, batch_size=batch_size, show_progress_bar=False) if pairs else []

    best: dict[int, tuple[float, str]] = {}
    for movie_id, (_, passage), score in zip(owners, pairs, scores):
        if movie_id not in best or score > best[movie_id][0]:
            best[movie_id] = (float(score), passage)
    # A film with no text at all cannot be read; it sinks below every film that can.
    floor = min((s for s, _ in best.values()), default=0.0) - 1.0
    return {m: best.get(m, (floor, "")) for m in candidates}, len(pairs)


def rerank(first: list[tuple[int, float]], scored: dict[int, tuple[float, str]], depth: int) -> list[tuple[int, float]]:
    """Re-sort the top ``depth`` by cross-encoder score and keep the tail in order.

    trec_eval orders a run by score, not by the rank column, so the tail gets
    scores strictly below the lowest reranked one to keep the written order.
    Ties break on B's rank so reruns give the same list.
    """
    b_rank = {m: i for i, (m, _) in enumerate(first)}
    head = sorted((m for m, _ in first[:depth]), key=lambda m: (-scored[m][0], b_rank[m]))
    out = [(m, scored[m][0]) for m in head]
    floor = min((s for _, s in out), default=0.0)
    out += [(m, floor - i) for i, (m, _) in enumerate(first[depth:], 1)]
    return out


# --------------------------------------------------------------------------
# Evaluation
# --------------------------------------------------------------------------

LABELS = ("P@5", "P@10", "AP", "nDCG@10", "Recall@20", "MRR@10")


def evaluate(run_path: Path, qrels: dict[str, dict[str, int]]) -> tuple[dict, str]:
    """trec_eval when it is on PATH, else the same measures in Python."""
    if shutil.which("trec_eval"):
        import trec_eval_run
        with tempfile.TemporaryDirectory() as tmp:
            qrels_path = Path(tmp) / "qrels.trec"
            trec_eval_run.write_qrels(qrels, qrels_path)
            result = trec_eval_run.evaluate_run(run_path, qrels_path)
        return result, "trec_eval"

    ranked_by_qid = quick_metrics.load_run(run_path)
    per_query = {}
    for qid in common.QIDS:
        ranked, grades = ranked_by_qid.get(qid, [])[:quick_metrics.CUTOFF], qrels.get(qid, {})
        first_hit = next((i for i, d in enumerate(ranked[:10], 1) if grades.get(d, 0) >= 1), None)
        per_query[qid] = {
            "P@5": quick_metrics.precision_at(ranked, grades, 5),
            "P@10": quick_metrics.precision_at(ranked, grades, 10),
            "AP": quick_metrics.average_precision(ranked, grades) or 0.0,
            "nDCG@10": quick_metrics.ndcg_at(ranked, grades, 10) or 0.0,
            "Recall@20": quick_metrics.recall_at(ranked, grades, 20) or 0.0,
            "MRR@10": 1 / first_hit if first_hit else 0.0,
        }
    mean = {name: sum(per_query[q][name] for q in common.QIDS) / len(common.QIDS) for name in LABELS}
    return {"per_query": per_query, "mean": mean, "measures": LABELS}, "python fallback (scripts/quick_metrics.py)"


def grade_mark(grades: dict[str, int], movie_id: int) -> str:
    grade = grades.get(str(movie_id))
    return "?" if grade is None else str(grade)


def movement(before: list[int], after: list[int], grades: dict[str, int]) -> dict:
    """How the top 20 changed, in terms of judged relevance."""
    relevant = {int(d) for d, g in grades.items() if g >= 1}
    top_before, top_after = set(before[:TOP]), set(after[:TOP])
    b_rank = {m: i for i, m in enumerate(before, 1)}
    return {
        "relevant_top20_before": len(top_before & relevant),
        "relevant_top20_after": len(top_after & relevant),
        "promoted": sorted((b_rank[m] for m in top_after & relevant if b_rank[m] > TOP)),
        "dropped": sorted((b_rank[m] for m in (top_before & relevant) - top_after)),
        "unjudged_top20_after": sum(1 for m in after[:TOP] if str(m) not in grades),
    }


# --------------------------------------------------------------------------
# Report
# --------------------------------------------------------------------------

def metrics_table(rows: list[tuple[str, dict]]) -> list[str]:
    lines = ["| run | " + " | ".join(LABELS) + " |", "|---" * (len(LABELS) + 1) + "|"]
    for name, result in rows:
        lines.append(f"| {name} | " + " | ".join(f"{result['mean'][m]:.3f}" for m in LABELS) + " |")
    return lines


def write_report(path: Path, args, tag: str, needs: dict, first: dict, after: dict, timings: dict,
                 evaluations: list[tuple[str, dict]], engine: str, qrels: dict, titles: dict) -> None:
    depths = args.depths
    deepest = f"{tag}{max(depths)}"
    base = args.first_stage.stem if args.first_stage else "B"
    lines = [
        f"# Cross-encoder re-ranking of {'Setup B' if base == 'B' else base}",
        "",
        f"Model `{args.model}` (max {args.max_length} tokens), passages of {args.words} words "
        f"with {args.overlap} shared, film score = best passage. First stage: "
        f"{'Setup B in Solr, rows=' + str(args.candidates) if not args.first_stage else args.first_stage}. "
        f"Metrics: {engine}. Generated by `scripts/cross_encoder_rerank.py`.",
        "",
        "## Metrics",
        "",
        *metrics_table(evaluations),
        "",
        f"Every run is cut to its top {TOP} before scoring, the depth the pools were judged to "
        "(as in `scripts/trec_eval_run.py`)"
        f"{', so B and B100 score the same' if base == 'B' else ''}. "
        "Unjudged films count as non-relevant (column `unjudged` below), which penalises any run "
        "that surfaces films the pools never saw.",
        "",
        "## Movement into the top 20",
        "",
        f"`promoted` lists the {base} ranks of relevant films that entered the top 20; "
        f"`dropped` the {base} ranks of relevant films that left it.",
        "",
        f"| run | need | relevant in top 20 ({base} -> after) | promoted from | dropped from | unjudged in top 20 |",
        "|---|---|---|---|---|---|",
    ]
    for depth in depths:
        run = f"{tag}{depth}"
        for qid in needs:
            grades = qrels.get(qid, {})
            m = movement([d for d, _ in first[qid]], [d for d, _ in after[run][qid]], grades)
            lines.append(
                f"| {run} | {qid} | {m['relevant_top20_before']} -> {m['relevant_top20_after']} | "
                f"{', '.join(map(str, m['promoted'])) or '-'} | {', '.join(map(str, m['dropped'])) or '-'} | "
                f"{m['unjudged_top20_after']} |"
            )

    lines += ["", "## Latency per query (ms)", "",
              "First stage is the Solr call; rerank is cutting passages plus cross-encoder inference.", "",
              "| run | need | first stage | rerank | total | pairs scored |", "|---|---|---|---|---|---|"]
    for depth in depths:
        run = f"{tag}{depth}"
        for qid in needs:
            t = timings[run][qid]
            fs = "n/a" if t["first_stage_ms"] is None else f"{t['first_stage_ms']:.0f}"
            total = t["rerank_ms"] + (t["first_stage_ms"] or 0)
            lines.append(f"| {run} | {qid} | {fs} | {t['rerank_ms']:.0f} | {total:.0f} | {t['pairs']} |")
        mean_ms = sum(timings[run][q]["rerank_ms"] for q in needs) / len(needs)
        lines.append(f"| {run} | mean | | {mean_ms:.0f} | | |")

    lines += ["", f"## Before and after ({deepest})", "",
              "Grade: 2 highly relevant, 1 partially, 0 not, ? unjudged.", ""]
    for qid, need in needs.items():
        grades = qrels.get(qid, {})
        before = [d for d, _ in first[qid]]
        new = [d for d, _ in after[deepest][qid]]
        b_rank = {m: i for i, m in enumerate(before, 1)}
        lines += [f"### {qid}: {need['need']}", "",
                  "| # | before | g | after | g | was |", "|---|---|---|---|---|---|"]
        for i in range(TOP):
            left = before[i] if i < len(before) else None
            right = new[i] if i < len(new) else None
            lines.append(
                f"| {i + 1} | {titles.get(left, '') if left else ''} | {grade_mark(grades, left) if left else ''} "
                f"| {titles.get(right, '') if right else ''} | {grade_mark(grades, right) if right else ''} "
                f"| {b_rank.get(right, '') if right else ''} |"
            )
        lines.append("")

    path.parent.mkdir(parents=True, exist_ok=True)
    # utf-8-sig: the BOM makes Windows tools decode titles like "2½" or "clichéd" as UTF-8.
    path.write_text("\n".join(lines), encoding="utf-8-sig")


# --------------------------------------------------------------------------

def load_saved(args, needs: dict):
    """Rebuild first stage, reranked lists, timings and titles from saved runs."""
    before_path = args.first_stage or args.runs / "B100.run"
    if not before_path.exists():
        raise SystemExit(f"--from-runs needs {before_path}")
    first = first_stage_run(before_path, args.candidates)
    after: dict[str, dict[str, list[tuple[int, float]]]] = {}
    timings: dict[str, dict[str, dict]] = {}
    titles: dict[int, str] = {}
    for depth in args.depths:
        run_id = f"{args.tag}{depth}"
        after[run_id], timings[run_id] = {}, {}
        for qid in needs:
            path = args.runs / f"{run_id}_{qid}.json"
            if not path.exists():
                raise SystemExit(f"--from-runs needs {path}")
            saved = json.loads(path.read_text(encoding="utf-8"))
            after[run_id][qid] = [(r["movie_id"], r["score"]) for r in saved["results"]]
            timings[run_id][qid] = {"first_stage_ms": saved["first_stage_ms"],
                                    "rerank_ms": saved["rerank_ms"], "pairs": saved["pairs_scored"]}
            titles.update({r["movie_id"]: f"{r['title']} ({r['year']})" for r in saved["results"]})
    return first, after, timings, titles


def score_and_rerank(args, needs: dict):
    """Run the first stage, score with the cross-encoder and write the runs."""
    # 1. First stage
    first: dict[str, list[tuple[int, float]]] = {}
    first_ms: dict[str, float | None] = {}
    if args.first_stage:
        saved = first_stage_run(args.first_stage, args.candidates)
        for qid in needs:
            first[qid], first_ms[qid] = saved.get(qid, []), None
    else:
        for qid, need in needs.items():
            first[qid], first_ms[qid] = first_stage_solr(need, args.candidates, args.uri, args.solr_collection)
        before_path = args.runs / "B100.run"
        write_run({q: [Result(movie_id=m, score=s) for m, s in r] for q, r in first.items()}, before_path, "B100")
        print(f"before list: {before_path}")
        frozen = args.runs / "B.run"
        if frozen.exists():
            frozen_run = quick_metrics.load_run(frozen)
            for qid in needs:
                if frozen_run.get(qid) and [str(m) for m, _ in first[qid][:TOP]] != frozen_run[qid][:TOP]:
                    print(f"warning: {qid} top 20 differs from the frozen runs/B.run; has the index changed?")
    for qid in needs:
        if len(first[qid]) < args.candidates:
            print(f"note: {qid} has only {len(first[qid])} candidates")

    ids = {m for ranked in first.values() for m, _ in ranked}
    films = load_films(ids, args.collection)
    titles = {m: f"{f.get('title')} ({f.get('year')})" for m, f in films.items()}

    # 2-4. Score and rerank, once per depth so each latency is honest
    print(f"loading {args.model}...")
    model = load_model(args.model, args.max_length)

    after: dict[str, dict[str, list[tuple[int, float]]]] = {}
    timings: dict[str, dict[str, dict]] = {}
    for depth in args.depths:
        run_id = f"{args.tag}{depth}"
        after[run_id], timings[run_id] = {}, {}
        rankings = {}
        for qid, need in needs.items():
            candidates = [m for m, _ in first[qid][:depth]]
            source = need.get("source", "story")
            started = time.perf_counter()
            scored, pairs = score_films(model, need["need"], candidates, films, source,
                                        args.words, args.overlap, args.batch_size)
            new = rerank(first[qid], scored, depth)
            rerank_ms = (time.perf_counter() - started) * 1000

            after[run_id][qid] = new
            timings[run_id][qid] = {"first_stage_ms": first_ms[qid], "rerank_ms": rerank_ms, "pairs": pairs}
            rankings[qid] = [Result(movie_id=m, title=films.get(m, {}).get("title"), score=s) for m, s in new]

            b_rank = {m: i for i, (m, _) in enumerate(first[qid], 1)}
            output = {
                "system": "cross_encoder_rerank",
                "run_id": run_id,
                "qid": qid,
                "need": need["need"],
                "source": source,
                "model": args.model,
                "rerank_depth": depth,
                "passage_words": args.words,
                "passage_overlap": args.overlap,
                "first_stage": str(args.first_stage) if args.first_stage else "setup_b",
                "first_stage_ms": None if first_ms[qid] is None else round(first_ms[qid], 3),
                "rerank_ms": round(rerank_ms, 3),
                "pairs_scored": pairs,
                "results": [
                    {
                        "rank": rank,
                        "movie_id": m,
                        "title": films.get(m, {}).get("title"),
                        "year": films.get(m, {}).get("year"),
                        "first_stage_rank": b_rank[m],
                        "score": s,
                        "best_passage": scored[m][1] if m in scored else None,
                    }
                    for rank, (m, s) in enumerate(new, 1)
                ],
            }
            (args.runs / f"{run_id}_{qid}.json").write_text(
                json.dumps(output, indent=2, ensure_ascii=False), encoding="utf-8")
            print(f"{run_id} {qid}: {pairs} pairs, {rerank_ms:.0f} ms")
        write_run(rankings, args.runs / f"{run_id}.run", run_id)
    return first, after, timings, titles


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--queries", type=Path, default=ROOT / "queries" / "setup_b")
    parser.add_argument("--depths", default="20,50,100", help="comma-separated X values to rerank")
    parser.add_argument("--candidates", type=int, default=100, help="first-stage depth")
    parser.add_argument("--first-stage", type=Path, help="rerank a saved run instead of querying Solr")
    parser.add_argument("--tag", default="CE_B", help="run id prefix; X is appended")
    parser.add_argument("--model", default=MODEL_NAME)
    parser.add_argument("--max-length", type=int, default=MAX_LENGTH)
    parser.add_argument("--words", type=int, default=150, help="passage length in words")
    parser.add_argument("--overlap", type=int, default=30, help="words shared with the previous passage")
    parser.add_argument("--batch-size", type=int, default=32)
    parser.add_argument("--runs", type=Path, default=ROOT / "runs")
    parser.add_argument("--report", type=Path, default=REPORT)
    parser.add_argument("--collection", type=Path, default=COLLECTION)
    parser.add_argument("--qrels", type=Path, default=common.DEFAULT_QRELS)
    parser.add_argument("--uri", default=DEFAULT_SOLR_URI)
    parser.add_argument("--solr-collection", default=DEFAULT_COLLECTION)
    parser.add_argument("--from-runs", action="store_true",
                        help="rebuild the report from the saved runs, without Solr or the model")
    args = parser.parse_args()

    args.depths = sorted({int(x) for x in args.depths.split(",")})
    if args.overlap >= args.words:
        parser.error("--overlap must be smaller than --words")
    if max(args.depths) > args.candidates:
        parser.error("a rerank depth cannot exceed --candidates")

    needs = {}
    for path in sorted(args.queries.glob("Q*.json")):
        need = json.loads(path.read_text(encoding="utf-8"))
        needs[need["qid"]] = need
    if not needs:
        parser.error(f"no Q*.json in {args.queries}")

    if args.from_runs:
        first, after, timings, titles = load_saved(args, needs)
    else:
        first, after, timings, titles = score_and_rerank(args, needs)

    # Evaluation
    qrels = common.load_qrels(args.qrels)
    evaluations = []
    engine = ""
    compared = [args.first_stage] if args.first_stage else [args.runs / "B.run", args.runs / "B100.run"]
    compared += [args.runs / f"{args.tag}{d}.run" for d in args.depths]
    for path in compared:
        if path.exists():
            result, engine = evaluate(path, qrels)
            evaluations.append((path.stem, result))

    print(f"\nmetrics: {engine}")
    print(f"{'run':<12}" + "".join(f"{m:>11}" for m in LABELS))
    for name, result in evaluations:
        print(f"{name:<12}" + "".join(f"{result['mean'][m]:>11.3f}" for m in LABELS))

    write_report(args.report, args, args.tag, needs, first, after, timings, evaluations, engine, qrels, titles)
    print(f"\nreport: {args.report}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
