"""Tests for ShareGPT conversion and token-length percentiles in trace_convert."""

from __future__ import annotations

import json

from tools.measurement.trace_convert import main


def test_sharegpt_conversion_is_deterministic_and_reports_token_percentiles(tmp_path, capsys):
    src = tmp_path / "sharegpt.json"
    src.write_text(
        json.dumps(
            [
                {
                    "conversations": [
                        {"from": "human", "value": "a" * 40},
                        {"from": "gpt", "value": "b" * 80},
                    ]
                },
                {"input_length": 100, "output_length": 50},
                {"input_length": 200, "output_length": 10},
                {"conversations": [{"from": "human", "value": "only prompt"}]},
            ]
        )
    )
    out1 = tmp_path / "out1.jsonl"
    out2 = tmp_path / "out2.jsonl"

    assert (
        main(
            [
                "--format",
                "sharegpt",
                "--input",
                str(src),
                "--out",
                str(out1),
                "--offered-rps",
                "2.0",
                "--seed",
                "7",
            ]
        )
        == 0
    )
    summary = json.loads(capsys.readouterr().out)
    assert (
        main(
            [
                "--format",
                "sharegpt",
                "--input",
                str(src),
                "--out",
                str(out2),
                "--offered-rps",
                "2.0",
                "--seed",
                "7",
            ]
        )
        == 0
    )
    capsys.readouterr()

    assert out1.read_text() == out2.read_text()
    assert summary["requests"] == 3
    assert summary["skipped"] == 1
    assert summary["input_tokens"] == {"min": 10, "p50": 100, "p95": 200, "max": 200}
    assert summary["output_tokens"] == {"min": 10, "p50": 20, "p95": 50, "max": 50}
