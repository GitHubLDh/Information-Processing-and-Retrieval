#!/usr/bin/env python3
"""The shared evaluation script: score any saved runs with trec_eval v10.0.

Every system in the project is evaluated the same way:

    relevance   manual 0/1/2 grades from eval/data/qrels.csv
    binary      grade >= --threshold (default 1) is relevant
    graded      nDCG@10 uses the qrel grade as its gain
    depth       every run is cut to --cutoff (default 20) by its saved rank
                before scoring, so a run saved to depth 100 is not
                credited for relevant films below rank 20 that the A/B runs
                never had a chance to return
    unjudged    a retrieved film with no grade counts as not relevant; the
                ``unjudged`` column says how many there were in the top cutoff
    measures    P@5, P@10, AP (mean: MAP), nDCG@10, Recall@20 (pooled recall),
                MRR@10; means are unweighted over the five needs

With no run arguments it scores the headline systems: those pooled and judged
to depth 20 in eval/pool_m3.py (A, B, M3_DEEP, semantic, hybrid_rrf, the
cross-encoder runs CE_B20/CE_B50/CE_B100 and HyDE). A run can be given by name
(``CE_B20``) or by path (``runs/CE_B20.run``).

Usage:
    python3 scripts/trec_eval_run.py
    python3 scripts/trec_eval_run.py --per-query --csv eval/output/systems.csv
    python3 scripts/trec_eval_run.py B M3_MM2 runs/M3_MM70.run --per-query

trec_eval must be on PATH (https://github.com/usnistgov/trec_eval, v10.0).
"""

from __future__ import annotations

import argparse
import csv
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
for candidate in (ROOT, ROOT / "scripts", ROOT / "eval"):
    if str(candidate) not in sys.path:
        sys.path.insert(0, str(candidate))

import common  # noqa: E402
import metrics as trec_metrics  # noqa: E402
from pool_m3 import MAIN as DEFAULT_RUNS  # noqa: E402

DEFAULT_CUTOFF = 20
MEASURES = ("P_5", "P_10", "map", "ndcg_cut_10", "recall_20", "recip_rank")
LABELS = {
    "P_5": "P@5",
    "P_10": "P@10",
    "map": "AP",
    "ndcg_cut_10": "nDCG@10",
    "recall_20": "Recall@20",
    "recip_rank": "MRR@10",
}


def write_qrels(qrels: dict[str, dict[str, int]], path: Path) -> None:
    """Write graded qrels in the TREC format expected by trec_eval."""
    trec_metrics.write_trec_qrels(qrels, path)


def resolve_run(name: str | Path) -> Path:
    """Accept a run file path or a bare run name such as ``CE_B20``."""
    path = Path(name)
    if path.exists():
        return path
    named = ROOT / "runs" / f"{name}.run"
    if named.exists():
        return named
    raise SystemExit(f"no run file {path} or {named.relative_to(ROOT)}")


def read_run(run_path: Path, cutoff: int | None) -> list[list[str]]:
    """Return the run's rows down to ``cutoff`` by their saved rank."""
    rows = []
    for line in Path(run_path).read_text(encoding="utf-8").splitlines():
        parts = line.split()
        if len(parts) != 6:
            continue
        if cutoff is None or int(parts[3]) <= cutoff:
            rows.append(parts)
    return rows


def qrels_from_trec(path: Path) -> dict[str, dict[str, int]]:
    qrels: dict[str, dict[str, int]] = {}
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        parts = line.split()
        if len(parts) == 4:
            qrels.setdefault(parts[0], {})[parts[2]] = int(parts[3])
    return qrels


def evaluate_run(
    run_path: Path,
    qrels_path: Path,
    threshold: int = 1,
    cutoff: int | None = DEFAULT_CUTOFF,
) -> dict:
    """Return per-query and mean official metrics for one TREC run.

    The run is cut to ``cutoff`` by its saved rank first (``None`` keeps it
    whole). Queries a run has no row for score 0 and still count in the mean.
    """
    trec_eval = shutil.which("trec_eval")
    if not trec_eval:
        raise RuntimeError("trec_eval is not on PATH")

    rows = read_run(run_path, cutoff)
    judged = qrels_from_trec(qrels_path)
    unjudged = {
        qid: sum(1 for r in rows if r[0] == qid and r[2] not in judged.get(qid, {}))
        for qid in common.QIDS
    }

    with tempfile.TemporaryDirectory(prefix="pri-trec-run-") as tmp:
        cut_path = Path(tmp) / Path(run_path).name
        cut_path.write_text("".join(" ".join(r) + "\n" for r in rows), encoding="utf-8")
        base = [trec_eval, "-q", "-l", str(threshold)]
        first = subprocess.run(
            [*base, "-m", "map", "-m", "P.5,10", "-m", "recall.20",
             "-m", "ndcg_cut.10", str(qrels_path), str(cut_path)],
            capture_output=True,
            text=True,
        )
        second = subprocess.run(
            [*base, "-M", "10", "-m", "recip_rank", str(qrels_path), str(cut_path)],
            capture_output=True,
            text=True,
        )
    parsed = trec_metrics.parse_trec_eval(first.stdout + second.stdout)
    if not parsed and (first.returncode or second.returncode):
        raise RuntimeError(
            f"trec_eval failed for {run_path}: {(first.stderr or second.stderr).strip()}"
        )

    displays = tuple(LABELS[measure] for measure in MEASURES)
    per_query: dict[str, dict[str, float]] = {}
    for qid in common.QIDS:
        per_query[qid] = {
            LABELS[measure]: parsed.get(measure, {}).get(qid, 0.0)
            for measure in MEASURES
        }
        per_query[qid]["unjudged"] = unjudged[qid]
    means = {
        name: sum(per_query[qid][name] for qid in common.QIDS) / len(common.QIDS)
        for name in displays
    }
    means["unjudged"] = sum(unjudged.values())
    return {"per_query": per_query, "mean": means, "measures": displays}


def print_table(all_results: dict[str, dict], cutoff: int | None, per_query: bool) -> None:
    measures = next(iter(all_results.values()))["measures"]
    depth = "full run" if cutoff is None else f"top {cutoff}"
    header = f"{'system':<18}{'qid':<6}" + "".join(f"{m:>11}" for m in measures)
    print(header + f"{'unjudged':>10}")
    print("-" * (len(header) + 10))
    for name, results in all_results.items():
        mean = results["mean"]
        print(f"{name:<18}{'mean':<6}" + "".join(f"{mean[m]:>11.3f}" for m in measures)
              + f"{mean['unjudged']:>10}")
        if per_query:
            for qid in common.QIDS:
                row = results["per_query"][qid]
                print(f"{'':<18}{qid:<6}" + "".join(f"{row[m]:>11.3f}" for m in measures)
                      + f"{row['unjudged']:>10}")
    print(f"\nunjudged = retrieved films in the {depth} with no grade, scored as not relevant.")
    if any(results["mean"]["unjudged"] for results in all_results.values()):
        print("warning: some runs have unjudged films; their scores are provisional. "
              "Judge them with eval/judge.py before reporting.")


def write_csv(all_results: dict[str, dict], path: Path) -> None:
    measures = next(iter(all_results.values()))["measures"]
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["system", "qid", *measures, "unjudged"])
        for name, results in all_results.items():
            for qid in common.QIDS:
                row = results["per_query"][qid]
                writer.writerow([name, qid, *(f"{row[m]:.4f}" for m in measures), row["unjudged"]])
            mean = results["mean"]
            writer.writerow([name, "mean", *(f"{mean[m]:.4f}" for m in measures), mean["unjudged"]])
    print(f"wrote {path}")


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("runs", nargs="*",
                        help="run names or TREC run files (default: the headline systems)")
    parser.add_argument("--qrels", type=Path, default=common.DEFAULT_QRELS)
    parser.add_argument("--threshold", type=int, default=1, choices=[1, 2],
                        help="minimum grade counted as relevant for binary measures")
    parser.add_argument("--cutoff", type=int, default=DEFAULT_CUTOFF,
                        help="score each run down to this saved rank (default 20); 0 keeps the whole run")
    parser.add_argument("--per-query", action="store_true",
                        help="print each information need in addition to the mean")
    parser.add_argument("--csv", type=Path, help="also write per-query and mean rows to this CSV")
    args = parser.parse_args()
    if args.cutoff < 0:
        parser.error("--cutoff must be 0 or positive")
    cutoff = args.cutoff or None

    runs = [resolve_run(name) for name in (args.runs or DEFAULT_RUNS)]
    qrels = common.load_qrels(args.qrels)
    all_results: dict[str, dict] = {}
    with tempfile.TemporaryDirectory() as tmp:
        qrels_path = Path(tmp) / "qrels.trec"
        write_qrels(qrels, qrels_path)
        for run_path in runs:
            all_results[run_path.stem] = evaluate_run(run_path, qrels_path, args.threshold, cutoff)

    print_table(all_results, cutoff, args.per_query)
    if args.csv:
        write_csv(all_results, args.csv)
    return 0


if __name__ == "__main__":
    sys.exit(main())
