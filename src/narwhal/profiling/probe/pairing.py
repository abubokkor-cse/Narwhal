"""HTTP transport that sends each probe request to an engine and its KV peer."""

from __future__ import annotations

import asyncio
import contextlib
import json
from collections.abc import AsyncIterator, Callable, Coroutine, Mapping
from dataclasses import dataclass
from typing import Any, TypeVar

import httpx

from ...config import EngineSpec
from ...engines.attestation import attested_launches
from ...engines.connector import KvHandoff
from ...engines.dialect import EngineDialect
from ...engines.handoff import HandoffLegs
from ...types import Role
from ..tasks import cancel_tasks

COMPLETION_PATHS = frozenset(("/v1/completions", "/v1/chat/completions"))
PEER_REJECT_GRACE_S = 0.1
PeerResult = tuple[int, str]
T = TypeVar("T")


@dataclass(frozen=True)
class Pairing:
    """Role, peer and producer launch of a paired engine."""

    role: Role
    peer: str
    producer: Mapping[str, Any]


def origin(url: str | httpx.URL) -> str:
    """Scheme, host and port of a URL."""
    parsed = httpx.URL(url)
    return f"{parsed.scheme}://{parsed.host}:{parsed.port}"


def _peer_error(peer_url: str, status: int, detail: str) -> httpx.RemoteProtocolError:
    suffix = f": {detail}" if detail else ""
    return httpx.RemoteProtocolError(f"peer leg failed on {peer_url} ({status}){suffix}")


def _peer_exception(
    peer: asyncio.Task[PeerResult], peer_url: str, *, allow_4xx: bool = False
) -> BaseException | None:
    if peer.cancelled():
        return None
    if (exc := peer.exception()) is not None:
        return exc
    status, detail = peer.result()
    if status >= 500 or (not allow_4xx and status != 200):
        return _peer_error(peer_url, status, detail)
    return None


async def _next_part(iterator: AsyncIterator[bytes]) -> bytes:
    return await iterator.__anext__()


async def _await_with_peer(
    work: Coroutine[Any, Any, T],
    peer: asyncio.Task[PeerResult],
    peer_url: str,
    *,
    grace_4xx: bool = False,
) -> T:
    if peer.done():
        exc = _peer_exception(peer, peer_url, allow_4xx=grace_4xx)
        if exc is not None:
            work.close()
            raise exc
        if not grace_4xx or peer.cancelled() or peer.result()[0] == 200:
            return await work
    own_task = asyncio.create_task(work)
    try:
        if not peer.done():
            done, _ = await asyncio.wait((own_task, peer), return_when=asyncio.FIRST_COMPLETED)
            if own_task in done:
                return own_task.result()
        exc = _peer_exception(peer, peer_url, allow_4xx=grace_4xx)
        if exc is not None:
            await cancel_tasks([own_task])
            raise exc
        if grace_4xx and not peer.cancelled() and peer.result()[0] != 200:
            done, _ = await asyncio.wait((own_task,), timeout=PEER_REJECT_GRACE_S)
            if own_task in done:
                return own_task.result()
            status, detail = peer.result()
            await cancel_tasks([own_task])
            raise _peer_error(peer_url, status, detail)
        return await own_task
    except BaseException:
        if not own_task.done():
            await cancel_tasks([own_task])
        raise


class _Joined(httpx.AsyncByteStream):
    """Response stream that fails with a broken peer leg and waits for the peer on close."""

    def __init__(
        self,
        inner: httpx.AsyncByteStream,
        peer: asyncio.Task[PeerResult],
        wait_s: float | None,
        *,
        peer_url: str = "",
        fail_with_peer: bool = True,
    ):
        self.inner = inner
        self.peer = peer
        self.wait_s = wait_s
        self.peer_url = peer_url
        self.fail_with_peer = fail_with_peer
        self._closed = False

    async def __aiter__(self) -> AsyncIterator[bytes]:
        iterator = self.inner.__aiter__()
        while True:
            if self.fail_with_peer and not self.peer.done():
                try:
                    part = await _await_with_peer(_next_part(iterator), self.peer, self.peer_url)
                except StopAsyncIteration:
                    return
                except BaseException:
                    await self.aclose()
                    raise
            else:
                if (
                    self.fail_with_peer
                    and (exc := _peer_exception(self.peer, self.peer_url)) is not None
                ):
                    await self.aclose()
                    raise exc
                try:
                    part = await iterator.__anext__()
                except StopAsyncIteration:
                    return
            yield part

    async def aclose(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            await self.inner.aclose()
            with contextlib.suppress(TimeoutError, httpx.HTTPError):
                async with asyncio.timeout(self.wait_s):
                    await asyncio.shield(self.peer)
        finally:
            if not self.peer.done():
                await cancel_tasks([self.peer])


class PairedTransport(httpx.AsyncBaseTransport):
    """Transport that sends the other handoff leg of each completion request to the peer engine."""

    def __init__(
        self, inner: httpx.AsyncBaseTransport, kv: KvHandoff, dialect: EngineDialect
    ) -> None:
        self.inner = inner
        self.kv = kv
        self.dialect = dialect
        self.pairs: dict[str, Pairing] = {}

    def pair(self, url: str, role: Role, peer: str, producer: Mapping[str, Any] | None) -> None:
        """Pair an engine with a peer for the role that it serves."""
        self.pairs[origin(url)] = Pairing(role, origin(peer), producer or {})

    def unpair(self, url: str) -> None:
        """Remove the pairing of an engine."""
        self.pairs.pop(origin(url), None)

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        """Send a request, with the other handoff leg to the peer when the engine is paired."""
        pairing = self.pairs.get(origin(request.url))
        if pairing is None or request.method != "POST" or request.url.path not in COMPLETION_PATHS:
            return await self.inner.handle_async_request(request)
        body = json.loads(await request.aread())
        handoff = HandoffLegs(self.kv, pairing.producer)
        url = str(request.url)
        endpoint = request.url.path
        if pairing.role is Role.PREFILL:
            own = self.kv.prefill_body(body, handoff.rendezvous)
            peer = handoff.decode_body(body, url=url, endpoint=endpoint)
        else:
            own = {
                **handoff.decode_body(body, url=url, endpoint=endpoint),
                "stream": bool(body.get("stream")),
            }
            peer = handoff.prefill_body(body, self.dialect)
        peer_url = pairing.peer + request.url.raw_path.decode()
        task = asyncio.create_task(self._drain(_rebuilt(request, peer_url, peer)))
        try:
            response = await _await_with_peer(
                self.inner.handle_async_request(_rebuilt(request, str(request.url), own)),
                task,
                peer_url,
                grace_4xx=True,
            )
        except BaseException:
            await cancel_tasks([task])
            raise
        wait_s = handoff.first_token_bound(None)
        response.stream = _Joined(
            response.stream,  # type: ignore[arg-type]
            task,
            wait_s,
            peer_url=peer_url,
            fail_with_peer=response.status_code == 200,
        )
        return response

    async def _drain(self, request: httpx.Request) -> PeerResult:
        response = await self.inner.handle_async_request(request)
        chunks: list[bytes] = []
        size = 0
        try:
            async for part in response.stream:  # type: ignore[union-attr]
                if response.status_code != 200 and size < 200:
                    take = part[: 200 - size]
                    chunks.append(take)
                    size += len(take)
        finally:
            await response.aclose()
        detail = b"".join(chunks).decode("utf-8", "replace").strip() if chunks else ""
        return response.status_code, detail

    async def aclose(self) -> None:
        """Close the wrapped transport."""
        await self.inner.aclose()


async def paired_transport(
    inner: Callable[[], httpx.AsyncBaseTransport],
    kv: KvHandoff,
    dialect: EngineDialect,
    specs: list[EngineSpec],
    *,
    timeout_s: float,
) -> tuple[PairedTransport | None, dict[str, dict[str, Any]]]:
    """Paired transport and attested launches for a concurrent KV connector."""
    if not kv.concurrent:
        if dialect.context_limit_flag is None:
            return None, {}
        return None, await attested_launches(specs, timeout_s=timeout_s)
    pairing = PairedTransport(inner(), kv, dialect)
    return pairing, await attested_launches(specs, timeout_s=timeout_s)


def _rebuilt(request: httpx.Request, url: str, body: dict[str, Any]) -> httpx.Request:
    headers = {
        name: value
        for name, value in request.headers.items()
        if name.lower() not in ("host", "content-length")
    }
    return httpx.Request(
        request.method, url, headers=headers, json=body, extensions=request.extensions
    )
