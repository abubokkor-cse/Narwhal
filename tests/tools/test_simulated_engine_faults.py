"""Tests for deterministic fault and latency-drift injection on the simulated engine."""

from __future__ import annotations

import asyncio
import json

import pytest

from tools.measurement.simulated_engine import SimulatedEngine, parse_args


def test_latency_scales_adjust_prefill_and_decode_intervals():
    engine = SimulatedEngine(
        "e0",
        token_interval_s=0.02,
        prefill_s=0.005,
        prefill_scale=3.0,
        decode_scale=2.5,
    )
    assert engine.prefill_s == pytest.approx(0.015)
    assert engine.token_interval_s == pytest.approx(0.05)


def test_fail_every_injects_deterministic_error_status():
    async def run():
        engine = SimulatedEngine("e0", prefill_s=0.0, fail_every=2, fail_status=503)
        body = json.dumps({"model": "m", "prompt": "hi", "stream": False}).encode()
        statuses = [
            (await engine.handle("POST", "/v1/completions", {}, body)).status for _ in range(4)
        ]
        assert statuses == [200, 503, 200, 503]

    asyncio.run(run())


def test_parse_args_validates_fault_and_scale_flags():
    parsed = parse_args(
        [
            "--iid",
            "e0",
            "--prefill-scale",
            "2.0",
            "--decode-scale",
            "1.5",
            "--fail-every",
            "3",
            "--fail-status",
            "500",
        ]
    )
    assert parsed.prefill_scale == 2.0
    assert parsed.decode_scale == 1.5
    assert parsed.fail_every == 3
    assert parsed.fail_status == 500
    with pytest.raises(SystemExit):
        parse_args(["--iid", "e0", "--fail-every", "-1"])
    with pytest.raises(SystemExit):
        parse_args(["--iid", "e0", "--prefill-scale", "0"])
    with pytest.raises(SystemExit):
        parse_args(["--iid", "e0", "--fail-status", "200"])
