"""Tests for /v1/chat/completions support on the simulated engine."""

from __future__ import annotations

import asyncio
import json

import pytest

from tools.measurement.simulated_engine import SimulatedEngine


@pytest.mark.parametrize("backend", ["vllm", "sglang", "trtllm", "llamacpp"])
def test_chat_completions_non_streaming_across_backends(backend):
    async def run():
        engine = SimulatedEngine("e0", prefill_s=0.0, backend=backend)
        payload = {
            "model": "test-model",
            "messages": [{"role": "user", "content": "hello"}],
            "stream": False,
        }
        if backend == "sglang":
            payload["bootstrap_room"] = 1
            engine.rooms = None
        reply = await engine.handle(
            "POST", "/v1/chat/completions", {}, json.dumps(payload).encode()
        )
        assert reply.status == 200
        body = json.loads(reply.body)
        assert body["object"] == "chat.completion"
        assert body["choices"][0]["message"] == {"role": "assistant", "content": " t0"}
        assert body["usage"] == {"prompt_tokens": 5, "total_tokens": 6, "completion_tokens": 1}

    asyncio.run(run())


def test_chat_completions_streaming_with_usage():
    async def run():
        engine = SimulatedEngine("e0", prefill_s=0.0, backend="vllm")
        payload = {
            "model": "test-model",
            "messages": [{"role": "user", "content": "hi"}],
            "max_tokens": 3,
            "stream": True,
            "stream_options": {"include_usage": True},
        }
        reply = await engine.handle(
            "POST", "/v1/chat/completions", {}, json.dumps(payload).encode()
        )
        assert reply.status == 200
        assert reply.stream is not None
        frames = [f.decode() for f in reply.stream.take(3) + reply.stream.tail()]
        events = [
            json.loads(line.removeprefix("data: "))
            for line in frames
            if line.startswith("data: {")
        ]
        assert frames[-1] == "data: [DONE]\n\n"
        assert len(events) == 4
        assert events[0]["object"] == "chat.completion.chunk"
        assert events[0]["choices"][0]["delta"] == {"role": "assistant", "content": " t0"}
        assert events[1]["choices"][0]["delta"] == {"content": " t1"}
        assert events[2]["choices"][0]["finish_reason"] == "length"
        assert events[3]["choices"] == []
        assert events[3]["usage"] == {
            "prompt_tokens": 2,
            "completion_tokens": 3,
            "total_tokens": 5,
        }

    asyncio.run(run())
