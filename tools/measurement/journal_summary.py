"""Offline JSON summary of a Narwhal router journal and its rotated sibling."""

from __future__ import annotations

import argparse
import json
import math
import sys
from collections import Counter
from pathlib import Path
from typing import Any

from narwhal.observability.journal import journal_files

DESCRIPTION = (
    "Read a router journal.jsonl (and any rotated journal.jsonl.1 beside it) and print a "
    "request summary as JSON."
)


def _percentiles(samples: list[float]) -> dict[str, float | None]:
    if not samples:
        return {"p50": None, "p95": None, "p99": None}
    ordered = sorted(samples)

    def pick(q: float) -> float:
        return round(ordered[max(0, math.ceil(q * len(ordered)) - 1)], 6)

    return {"p50": pick(0.50), "p95": pick(0.95), "p99": pick(0.99)}


def _is_finite_number(value: object) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool) and math.isfinite(value)


def summarize_journal(path: Path, *, strict: bool = False) -> dict[str, Any]:
    """Summarize request outcomes, latency percentiles, cache hits, lends, and retries."""
    files = journal_files(path)
    if not files:
        raise FileNotFoundError(f"no journal file found at {path}")

    requests = 0
    malformed_lines = 0
    by_outcome: Counter[str] = Counter()
    by_status: Counter[str] = Counter()
    retry_count = 0
    retry_reasons: Counter[str] = Counter()
    prefill_on_decode = 0
    prompt_tokens_total = 0
    cached_tokens_total = 0
    ttft_samples: list[float] = []
    tpot_samples: list[float] = []

    for file in files:
        with file.open(encoding="utf-8") as stream:
            for line_no, raw in enumerate(stream, 1):
                if not raw.strip():
                    continue
                try:
                    row = json.loads(raw)
                except ValueError as exc:
                    if strict:
                        raise ValueError(f"{file}:{line_no}: malformed JSON: {exc}") from exc
                    malformed_lines += 1
                    continue
                if not isinstance(row, dict):
                    if strict:
                        raise ValueError(f"{file}:{line_no}: expected a JSON object")
                    malformed_lines += 1
                    continue
                if "meta" in row and "request" not in row and "outcome" not in row:
                    continue

                requests += 1
                outcome = row.get("outcome")
                if outcome is not None:
                    by_outcome[str(outcome)] += 1
                status = row.get("status")
                if status is None:
                    status = row.get("http_status")
                if status is not None:
                    by_status[str(status)] += 1

                if row.get("prefill_role") == "decode":
                    prefill_on_decode += 1

                ttft = row.get("ttft_s")
                if _is_finite_number(ttft):
                    ttft_samples.append(float(ttft))
                tpot = row.get("tpot_s")
                if _is_finite_number(tpot):
                    tpot_samples.append(float(tpot))

                cache = row.get("cache_placement")
                if isinstance(cache, dict):
                    cached = cache.get("cached_tokens")
                    prompt = cache.get("prompt_tokens")
                else:
                    cached = row.get("cached_tokens")
                    prompt = row.get("prompt_tokens")
                if _is_finite_number(cached) and _is_finite_number(prompt) and float(prompt) > 0:
                    cached_tokens_total += int(cached)
                    prompt_tokens_total += int(prompt)

                retries = row.get("retries")
                if isinstance(retries, list):
                    for attempt in retries:
                        retry_count += 1
                        reason = (
                            attempt.get("reason") if isinstance(attempt, dict) else str(attempt)
                        )
                        if reason:
                            retry_reasons[str(reason)] += 1
                elif isinstance(retries, int) and not isinstance(retries, bool) and retries > 0:
                    retry_count += retries
                    reason = row.get("retry_reason")
                    if reason:
                        retry_reasons[str(reason)] += retries

    cache_share = (
        round(cached_tokens_total / prompt_tokens_total, 4) if prompt_tokens_total > 0 else None
    )
    return {
        "files": [str(f) for f in files],
        "requests": requests,
        "by_outcome": dict(sorted(by_outcome.items())),
        "by_status": dict(sorted(by_status.items())),
        "ttft_s": _percentiles(ttft_samples),
        "tpot_s": _percentiles(tpot_samples),
        "prefix_cache_hit_share": cache_share,
        "prefill_on_decode": prefill_on_decode,
        "retries": {"count": retry_count, "by_reason": dict(sorted(retry_reasons.items()))},
        "malformed_lines": malformed_lines,
    }


def main(argv: list[str] | None = None) -> int:
    """Parse CLI arguments and print the journal summary as JSON."""
    parser = argparse.ArgumentParser(description=DESCRIPTION)
    parser.add_argument(
        "--journal",
        required=True,
        type=Path,
        help="path to journal.jsonl; a rotated journal.jsonl.1 beside it is read first",
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help="fail with exit status 1 on malformed or truncated JSONL lines",
    )
    args = parser.parse_args(argv)
    try:
        summary = summarize_journal(args.journal, strict=args.strict)
    except (OSError, ValueError) as exc:
        print(f"Summary failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
