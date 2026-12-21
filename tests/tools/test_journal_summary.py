"""Tests for the offline router journal summary CLI."""

from __future__ import annotations

import json

import pytest

from tools.measurement.journal_summary import main, summarize_journal


def _write_lines(path, rows):
    path.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")


def test_single_file_and_rotated_journal_summary(tmp_path, capsys):
    rotated = tmp_path / "journal.jsonl.1"
    current = tmp_path / "journal.jsonl"
    _write_lines(
        rotated,
        [
            {"meta": {"schema": "narwhal.journal"}},
            {
                "request": "r1",
                "outcome": "completed",
                "status": 200,
                "ttft_s": 0.1,
                "tpot_s": 0.02,
                "prefill_role": "decode",
                "cache_placement": {"cached_tokens": 50, "prompt_tokens": 100},
            },
        ],
    )
    _write_lines(
        current,
        [
            {"meta": {"schema": "narwhal.journal"}},
            {
                "request": "r2",
                "outcome": "completed",
                "status": 200,
                "ttft_s": 0.3,
                "tpot_s": 0.04,
                "prefill_role": "prefill",
                "cache_placement": {"cached_tokens": 50, "prompt_tokens": 100},
                "retries": [{"reason": "timeout"}],
            },
            {
                "request": "r3",
                "outcome": "failed",
                "status": 504,
                "retries": [{"reason": "timeout"}, {"reason": "overload"}],
            },
        ],
    )

    assert main(["--journal", str(current)]) == 0
    summary = json.loads(capsys.readouterr().out)
    assert summary["files"] == [str(rotated), str(current)]
    assert summary["requests"] == 3
    assert summary["by_outcome"] == {"completed": 2, "failed": 1}
    assert summary["by_status"] == {"200": 2, "504": 1}
    assert summary["ttft_s"] == {"p50": 0.1, "p95": 0.3, "p99": 0.3}
    assert summary["tpot_s"] == {"p50": 0.02, "p95": 0.04, "p99": 0.04}
    assert summary["prefix_cache_hit_share"] == pytest.approx(0.5)
    assert summary["prefill_on_decode"] == 1
    assert summary["retries"] == {"count": 3, "by_reason": {"overload": 1, "timeout": 2}}
    assert summary["malformed_lines"] == 0


def test_empty_journal_returns_zero_counts_and_none_percentiles(tmp_path):
    path = tmp_path / "journal.jsonl"
    path.write_text("", encoding="utf-8")
    summary = summarize_journal(path)
    assert summary["requests"] == 0
    assert summary["ttft_s"] == {"p50": None, "p95": None, "p99": None}
    assert summary["prefix_cache_hit_share"] is None
    assert summary["malformed_lines"] == 0


def test_corrupted_line_counted_or_rejected_under_strict(tmp_path, capsys):
    path = tmp_path / "journal.jsonl"
    path.write_text(
        '{"request":"r1","outcome":"completed","status":200}\n{truncated', encoding="utf-8"
    )

    summary = summarize_journal(path, strict=False)
    assert summary["requests"] == 1
    assert summary["malformed_lines"] == 1

    assert main(["--journal", str(path), "--strict"]) == 1
    assert "malformed JSON" in capsys.readouterr().err
