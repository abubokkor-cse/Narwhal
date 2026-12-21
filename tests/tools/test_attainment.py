"""Tests for the SLO attainment of a benchmark point from its AIPerf records."""

from __future__ import annotations

import json

import pytest

from tools.measurement.attainment import score


def test_score_names_unreadable_record_line(tmp_path):
    path = tmp_path / "records.jsonl"
    row = {
        "metadata": {"x_request_id": "r", "benchmark_phase": "profiling"},
        "metrics": {"time_to_first_token": {"value": 1.0, "unit": "h"}},
        "error": None,
    }
    path.write_text(json.dumps(row) + "\n")

    with pytest.raises(ValueError, match=r"records\.jsonl:1: time_to_first_token has unit"):
        score(path, 1, 0.5, 0.1, 0.9)


def test_score_reports_miss_breakdown_and_latency_percentiles(tmp_path):
    path = tmp_path / "records.jsonl"
    rows = [
        # Passing multi-token request
        {
            "metadata": {"x_request_id": "ok1", "benchmark_phase": "profiling"},
            "metrics": {
                "time_to_first_token": {"value": 100.0, "unit": "ms"},
                "inter_token_latency": {"value": 20.0, "unit": "ms"},
            },
            "error": None,
        },
        # Passing single-token request (no inter_token_latency)
        {
            "metadata": {"x_request_id": "ok-single", "benchmark_phase": "profiling"},
            "metrics": {
                "time_to_first_token": {"value": 200.0, "unit": "ms"},
                "output_sequence_length": {"value": 1, "unit": "tokens"},
            },
            "error": None,
        },
        # TTFT exceeded only
        {
            "metadata": {"x_request_id": "slow-ttft", "benchmark_phase": "profiling"},
            "metrics": {
                "time_to_first_token": {"value": 800.0, "unit": "ms"},
                "inter_token_latency": {"value": 30.0, "unit": "ms"},
            },
            "error": None,
        },
        # TPOT exceeded only
        {
            "metadata": {"x_request_id": "slow-tpot", "benchmark_phase": "profiling"},
            "metrics": {
                "time_to_first_token": {"value": 300.0, "unit": "ms"},
                "inter_token_latency": {"value": 150.0, "unit": "ms"},
            },
            "error": None,
        },
        # Both exceeded
        {
            "metadata": {"x_request_id": "slow-both", "benchmark_phase": "profiling"},
            "metrics": {
                "time_to_first_token": {"value": 900.0, "unit": "ms"},
                "inter_token_latency": {"value": 200.0, "unit": "ms"},
            },
            "error": None,
        },
        # Non-completed HTTP 429
        {
            "metadata": {"x_request_id": "shed", "benchmark_phase": "profiling"},
            "metrics": {},
            "error": {"code": 429, "message": "rate limited"},
        },
    ]
    path.write_text("\n".join(json.dumps(r) for r in rows) + "\n")

    # Offered 7 -> 1 unrecorded
    result = score(path, 7, 0.5, 0.1, 0.9)
    assert result["offered"] == 7
    assert result["recorded"] == 6
    assert result["within_slo"] == 2
    assert result["met"] is False
    misses = result["misses"]
    assert misses["ttft_exceeded"] == 1
    assert misses["tpot_exceeded"] == 1
    assert misses["both_exceeded"] == 1
    assert misses["unrecorded"] == 1
    assert sum(misses.values()) == result["offered"] - result["within_slo"]
    assert result["ttft_s"]["p50"] == pytest.approx(0.3)
    assert result["ttft_s"]["p99"] == pytest.approx(0.9)
    assert result["tpot_s"]["p50"] == pytest.approx(0.03)
    assert result["tpot_s"]["p99"] == pytest.approx(0.2)


def test_score_percentiles_are_none_when_no_completed_samples(tmp_path):
    path = tmp_path / "empty.jsonl"
    path.write_text("")
    result = score(path, 2, 0.5, 0.1, 0.9)
    assert result["misses"]["unrecorded"] == 2
    assert result["ttft_s"] == {"p50": None, "p95": None, "p99": None}
    assert result["tpot_s"] == {"p50": None, "p95": None, "p99": None}
