#!/usr/bin/env python3
"""Build the combined system: the hybrid with a WordNet-expanded lexical half.

The Milestone 3 explorations were evaluated one at a time. Their results
pick out which ones to combine:

    semantic + hybrid   best system (runs/w_minmax.run)            -> keep
    WordNet rewriting   small recall gain on the lexical side       -> keep
    HyDE                weakest system                              -> drop
    cross-encoder       lowers the hybrid's nDCG@10 (CE_W20) and is
                        13-90x slower per query                     -> drop

So the combined system is the weighted hybrid of runs/w_minmax.run with one
change: its lexical half is Setup B's query with the automatic WordNet
expansion of search/rewrite.py (runs/rewrite_wordnet.run), instead of
plain Setup B.

1. Run the WordNet-rewritten Setup B to depth 100, as the hybrid needs
   (rewrite_wordnet.run stops at 20), and check that its top 20 is the
   saved run's.
2. Merge it with runs/semantic.run by min-max weighted fusion, equal
   weights, exactly as runs/w_minmax.run was made (scripts/fuse.py).

    python3 scripts/combined_system.py      # Solr running, nltk + WordNet data

Writes runs/rewrite_wordnet100.run and runs/hybrid_wordnet.run.
"""

from __future__ import annotations

import argparse
import json
import sys
from copy import deepcopy
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
for candidate in (ROOT, ROOT / "scripts"):
    if str(candidate) not in sys.path:
        sys.path.insert(0, str(candidate))

from fuse import fuse_query, load_run  # noqa: E402
from search import rewrite  # noqa: E402
from search.solr import DEFAULT_COLLECTION, DEFAULT_SOLR_URI, post  # noqa: E402

DEPTH = 100
CONFIGS = ROOT / "queries" / "m3"
RUNS = ROOT / "runs"


def write_trec(rankings: dict[str, list[tuple[str, float]]], path: Path, run_id: str) -> None:
    lines = [f"{qid} Q0 {docid} {rank} {score:.6f} {run_id}"
             for qid in sorted(rankings, key=lambda q: int(q[1:]))
             for rank, (docid, score) in enumerate(rankings[qid], 1)]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"wrote {path.relative_to(ROOT)}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--uri", default=DEFAULT_SOLR_URI)
    args = parser.parse_args()

    # 1. WordNet-rewritten Setup B, depth 100
    lexical: dict[str, list[tuple[str, float]]] = {}
    for path in sorted(CONFIGS.glob("Q*.json")):
        need = rewrite.rewrite_need(json.loads(path.read_text(encoding="utf-8")))
        params = deepcopy(need["params"])
        params["rows"] = DEPTH
        payload = post(params, args.uri, DEFAULT_COLLECTION)
        lexical[need["qid"]] = [(str(d["movie_id"]), float(d["score"])) for d in payload["response"]["docs"]]
    write_trec(lexical, RUNS / "rewrite_wordnet100.run", "rewrite_wordnet100")

    saved = load_run(RUNS / "rewrite_wordnet.run")
    for qid, ranked in lexical.items():
        same = [d for d, _ in ranked[:20]] == [d for d, _ in saved.get(qid, [])][:20]
        print(f"  {qid}: top 20 {'matches' if same else 'DIFFERS FROM'} runs/rewrite_wordnet.run")

    # 2. Weighted min-max fusion with the semantic run, as for w_minmax
    semantic = load_run(RUNS / "semantic.run")
    combined = {qid: fuse_query([lexical[qid], semantic.get(qid, [])], "weighted", "minmax",
                                [0.5, 0.5], 60)[:DEPTH]
                for qid in lexical}
    write_trec(combined, RUNS / "hybrid_wordnet.run", "HYBRID_WORDNET")

    baseline = load_run(RUNS / "w_minmax.run")
    for qid, ranked in combined.items():
        top = [d for d, _ in ranked[:20]]
        before = [d for d, _ in baseline.get(qid, [])][:20]
        print(f"  {qid}: {len(set(top) - set(before))} films in the top 20 that w_minmax's top 20 lacks")
    return 0


if __name__ == "__main__":
    sys.exit(main())
