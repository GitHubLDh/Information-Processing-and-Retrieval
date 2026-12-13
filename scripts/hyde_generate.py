#!/usr/bin/env python3
"""Generate fake plot and review texts for each information need."""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

import requests

ROOT = Path(__file__).resolve().parent.parent
WORD_RE = re.compile(r"\b[\w]+(?:['’][\w]+)?\b")
PLOT_WORD_RANGE = (130, 180)
REVIEW_WORD_RANGE = (60, 80)
DEFAULT_SEED = 42


def word_count(text: str) -> int:
    return len(WORD_RE.findall(text))


def validate_texts(payload: Any) -> dict[str, str]:
    if not isinstance(payload, dict) or not isinstance(payload.get("plot"), str) or not isinstance(
        payload.get("review"), str
    ):
        raise ValueError("model response must be a JSON object with string plot and review fields")

    texts = {key: payload[key].strip() for key in ("plot", "review")}
    if not all(texts.values()):
        raise ValueError("model response contains an empty plot or review")

    plot_words = word_count(texts["plot"])
    review_words = word_count(texts["review"])
    if not PLOT_WORD_RANGE[0] <= plot_words <= PLOT_WORD_RANGE[1]:
        raise ValueError(
            f"plot has {plot_words} words; expected {PLOT_WORD_RANGE[0]}-{PLOT_WORD_RANGE[1]}"
        )
    if not REVIEW_WORD_RANGE[0] <= review_words <= REVIEW_WORD_RANGE[1]:
        raise ValueError(
            f"review has {review_words} words; expected {REVIEW_WORD_RANGE[0]}-{REVIEW_WORD_RANGE[1]}"
        )
    return texts


def _parse_json_response(raw: str) -> Any:
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", raw, re.DOTALL)
        if match:
            return json.loads(match.group(0))
        raise


def _extract_field(payload: Any, field: str) -> str | None:
    if isinstance(payload, str):
        return payload
    if not isinstance(payload, dict):
        return None
    if isinstance(payload.get(field), str):
        return payload[field]
    for key, value in payload.items():
        if isinstance(key, str) and key.strip().lower() == field and isinstance(value, str):
            return value
    string_values = [value for value in payload.values() if isinstance(value, str)]
    if len(string_values) == 1:
        return string_values[0]
    return None


def _ollama_json(
    prompt: str,
    *,
    model: str,
    ollama_url: str,
    timeout: float,
    temperature: float = 0.0,
    seed: int = DEFAULT_SEED,
) -> Any:
    response = requests.post(
        f"{ollama_url.rstrip('/')}/api/generate",
        json={
            "model": model,
            "prompt": prompt,
            "format": "json",
            "stream": False,
            "options": {"temperature": temperature, "seed": seed},
        },
        timeout=timeout,
    )
    response.raise_for_status()
    return _parse_json_response(response.json()["response"])


def _generate_field(
    field: str,
    need: str,
    *,
    qid: str,
    model: str,
    ollama_url: str,
    timeout: float,
    seed: int = DEFAULT_SEED,
    context: str = "",
) -> str:
    if field == "plot":
        low, high = PLOT_WORD_RANGE
        target = 150
        spec = (
            "an original movie plot summary. Write 8-10 complete sentences with concrete "
            "details: characters, setting, conflict, complications, and resolution."
        )
    else:
        low, high = REVIEW_WORD_RANGE
        target = 70
        spec = (
            "a first-person viewer review. Write 4-5 complete sentences with natural "
            'evaluative language such as "witty", "hilarious", or "clever" where it fits.'
        )
    context_line = f"\nThe plot of the film being reviewed:\n{context}\n" if context else ""
    base_prompt = f"""Create one original, search document for this movie-search need.
Need: {need}
{context_line}
Return JSON only with exactly one string field: "{field}".
- "{field}": {spec} Target exactly {target} words (must be {low}-{high}).
- Keep the text plausible as a standalone search document and closely matched to the need's
  tone and vocabulary.
- Do not copy or name an existing movie, existing characters, or existing plot. Do not add
  a title, headings, or word counts.
- This is hypothetical text, not a claim about a real film.
Query id: {qid}
"""
    last_error: ValueError | None = None
    for attempt in range(6):
        prompt = base_prompt
        if attempt:
            prompt += (
                f'\nThe previous answer failed: {last_error}. Reply with only a JSON object like '
                f'{{"{field}": "..."}} where "{field}" has {low}-{high} words (target {target}).'
            )
        try:
            payload = _ollama_json(
                prompt,
                model=model,
                ollama_url=ollama_url,
                timeout=timeout,
                temperature=0.0,
                seed=seed,
            )
            text = _extract_field(payload, field)
            if text is None:
                raise ValueError(f'model response has no string "{field}" field')
            text = text.strip()
            count = word_count(text)
            if not text:
                raise ValueError(f'"{field}" is empty')
            if not low <= count <= high:
                raise ValueError(f"{field} has {count} words; expected {low}-{high}")
            return text
        except (KeyError, json.JSONDecodeError, ValueError) as error:
            last_error = ValueError(f"{qid}: {field} attempt {attempt + 1}: {error}")
    raise last_error or RuntimeError(
        f"{qid}: {field} generation failed without a validation error"
    )


def generate(
    qid: str,
    need: str,
    *,
    model: str,
    ollama_url: str,
    timeout: float,
    seed: int = DEFAULT_SEED,
) -> dict[str, str]:
    plot = _generate_field(
        "plot", need, qid=qid, model=model, ollama_url=ollama_url, timeout=timeout, seed=seed
    )
    review = _generate_field(
        "review",
        need,
        qid=qid,
        model=model,
        ollama_url=ollama_url,
        timeout=timeout,
        seed=seed,
        context=plot,
    )
    return validate_texts({"plot": plot, "review": review})


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--queries", type=Path, default=Path("queries/setup_b"))
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("queries/hyde"),
        help="Output directory (writes one Q*.json per query) or a .jsonl file path",
    )
    parser.add_argument("--model", default="llama3.1:8b")
    parser.add_argument("--ollama-url", default="http://localhost:11434")
    parser.add_argument("--timeout", type=float, default=600)
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    args = parser.parse_args()

    query_files = sorted(args.queries.glob("Q*.json"))
    if not query_files:
        parser.error(f"no Q*.json query configs in {args.queries}")

    records = []
    for query_file in query_files:
        query = json.loads(query_file.read_text(encoding="utf-8"))
        qid, need = query.get("qid"), query.get("need")
        if not isinstance(qid, str) or not isinstance(need, str) or not need.strip():
            raise ValueError(f"{query_file}: expected non-empty qid and need strings")
        texts = generate(
            qid,
            need,
            model=args.model,
            ollama_url=args.ollama_url,
            timeout=args.timeout,
            seed=args.seed,
        )
        record = {
            "qid": qid,
            "need": need,
            "synthetic": True,
            "model": args.model,
            "seed": args.seed,
            "plot": texts["plot"],
            "review": texts["review"],
            "plot_word_count": word_count(texts["plot"]),
            "review_word_count": word_count(texts["review"]),
        }
        records.append(record)
        print(
            f"{qid}: plot {record['plot_word_count']} words; "
            f"review {record['review_word_count']} words"
        )

    output = ROOT / args.output
    if output.suffix == ".jsonl":
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(
            "".join(json.dumps(record, ensure_ascii=False) + "\n" for record in records),
            encoding="utf-8",
        )
        print(f"Saved {len(records)} hypothetical document pairs to {output.relative_to(ROOT)}")
    else:
        output.mkdir(parents=True, exist_ok=True)
        for record in records:
            path = output / f"{record['qid']}.json"
            path.write_text(json.dumps(record, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"Saved {len(records)} hypothetical document pairs to {output.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
