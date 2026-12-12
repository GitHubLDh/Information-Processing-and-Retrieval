#!/usr/bin/env python3
"""Time the first stages the cross-encoder reranks, per query.

The cross-encoder runs record their own rerank time, but CE_W* read the
weighted hybrid from a saved run, so the hybrid's own query time was never
measured. This times, for each need, every step that produces a first-stage
ranking of 100 films, exactly as the saved runs were made:

    lexical   Setup B's Solr query with rows=100 (runs/B100.run, the
              lexical half of runs/w_minmax.run)
    encode    the need through all-MiniLM-L6-v2 (model already loaded)
    filters   resolving the need's filters to film ids on the keyword core
    knn       the passage KNN query on movies_vec
    pool      collapsing passages to films (best passage)
    fusion    min-max weighted fusion of the two lists (scripts/fuse.py)

semantic = encode + filters + knn + pool; hybrid = lexical + semantic + fusion.
Snippet text, which only the search page shows, is not fetched.

Each need runs once to warm up, then --repeats times; the median per step is
kept. Before timing, the fused list is checked against runs/w_minmax.run, so
the times belong to the ranking that was actually reranked.

    python3 scripts/time_first_stage.py            # Solr with both cores up

Writes eval/output/first_stage_latency.csv and .md.
"""

from __future__ import annotations

import argparse
import csv
import json
import statistics
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
for candidate in (ROOT, ROOT / "scripts"):
    if str(candidate) not in sys.path:
        sys.path.insert(0, str(candidate))

from fuse import fuse_query, load_run  # noqa: E402
from search import semantic  # noqa: E402
from search.lexical import query_params as lexical_params  # noqa: E402
from search.solr import DEFAULT_COLLECTION, DEFAULT_SOLR_URI, post  # noqa: E402

DEPTH = 100
STEPS = ("lexical", "encode", "filters", "knn", "pool", "fusion")
OUT = ROOT / "eval" / "output" / "first_stage_latency"


def ms(start: float) -> float:
    return (time.perf_counter() - start) * 1000


def first_stage(need: dict, uri: str) -> tuple[dict[str, float], list[tuple[str, float]]]:
    """Run the hybrid first stage once; return per-step ms and the fused list."""
    t: dict[str, float] = {}

    start = time.perf_counter()
    params = dict(lexical_params(need, "B"), rows=DEPTH)
    payload = post(params, uri, DEFAULT_COLLECTION)
    t["lexical"] = ms(start)
    lexical = [(str(d["movie_id"]), float(d["score"])) for d in payload["response"]["docs"]]

    start = time.perf_counter()
    vector = semantic.encode_query(need["need"])
    t["encode"] = ms(start)

    start = time.perf_counter()
    movie_ids = semantic.resolve_filters(need, uri)
    t["filters"] = ms(start)

    start = time.perf_counter()
    knn = post(semantic.query_params(vector, semantic.DEFAULT_TOPK, movie_ids, "both"),
               solr_uri=uri, collection=semantic.VECTOR_COLLECTION, timeout=120)
    t["knn"] = ms(start)

    start = time.perf_counter()
    ranked = semantic.pool_passages(knn, "max", DEPTH)
    sem = [(str(doc["movie_id"]), float(score)) for score, doc in ranked]
    t["pool"] = ms(start)

    start = time.perf_counter()
    fused = fuse_query([lexical, sem], "weighted", "minmax", [0.5, 0.5], 60)[:DEPTH]
    t["fusion"] = ms(start)
    return t, fused


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--queries", type=Path, default=ROOT / "queries" / "setup_b")
    parser.add_argument("--repeats", type=int, default=5)
    parser.add_argument("--uri", default=DEFAULT_SOLR_URI)
    parser.add_argument("--check", type=Path, default=ROOT / "runs" / "w_minmax.run")
    args = parser.parse_args()

    needs = [json.loads(p.read_text(encoding="utf-8")) for p in sorted(args.queries.glob("Q*.json"))]
    saved = load_run(args.check)
    semantic.load_model()  # loading the model is start-up cost, not query time

    rows = []
    for need in needs:
        qid = need["qid"]
        _, fused = first_stage(need, args.uri)  # warm-up
        expected = [d for d, _ in saved.get(qid, [])][:DEPTH]
        got = [d for d, _ in fused]
        same = got == expected
        overlap = len(set(got[:20]) & set(expected[:20]))
        print(f"{qid}: fused list {'matches' if same else 'DIFFERS FROM'} {args.check.name}"
              + ("" if same else f" (top-20 overlap {overlap}/20)"))
        runs = [first_stage(need, args.uri)[0] for _ in range(args.repeats)]
        row = {"qid": qid, **{s: statistics.median(r[s] for r in runs) for s in STEPS}}
        row["semantic"] = row["encode"] + row["filters"] + row["knn"] + row["pool"]
        row["hybrid"] = row["lexical"] + row["semantic"] + row["fusion"]
        row["matches_saved_run"] = same
        rows.append(row)

    cols = [*STEPS, "semantic", "hybrid"]
    mean = {"qid": "mean", **{c: statistics.mean(r[c] for r in rows) for c in cols},
            "matches_saved_run": all(r["matches_saved_run"] for r in rows)}
    rows.append(mean)

    OUT.parent.mkdir(parents=True, exist_ok=True)
    with OUT.with_suffix(".csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["qid", *(f"{c}_ms" for c in cols), "matches_saved_run"])
        for r in rows:
            writer.writerow([r["qid"], *(f"{r[c]:.1f}" for c in cols), r["matches_saved_run"]])

    lines = [
        "# First-stage latency per query",
        "",
        f"Median of {args.repeats} timed runs per need after one warm-up, in ms; generated by "
        "`scripts/time_first_stage.py`. semantic = encode + filters + knn + pool; "
        "hybrid = lexical + semantic + fusion. The embedding model is loaded before timing.",
        "",
        "| need | " + " | ".join(cols) + " | same list as w_minmax.run |",
        "|---" + "|---:" * len(cols) + "|---|",
    ]
    for r in rows:
        lines.append(f"| {r['qid']} | " + " | ".join(f"{r[c]:.0f}" for c in cols)
                     + f" | {'yes' if r['matches_saved_run'] else 'no'} |")
    OUT.with_suffix(".md").write_text("\n".join(lines) + "\n", encoding="utf-8")

    print("\n" + "\n".join(lines[4:]))
    print(f"\nwrote {OUT.with_suffix('.csv')} and .md")
    return 0


if __name__ == "__main__":
    sys.exit(main())
