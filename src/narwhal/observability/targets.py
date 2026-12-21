"""Prometheus scrape targets for the engines of a fleet."""

from __future__ import annotations

from collections.abc import Iterable
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

from ..backends import load as load_backend
from ..engines.attestation import ENGINE_METRICS_PATH

if TYPE_CHECKING:
    from ..config import EngineSpec, FleetConfig


_DEFAULT_PORTS = {"http": 80, "https": 443}
_ATTESTATION_SUFFIX = "/v1/attestation"


def _format_target(url) -> str:
    """Format host:port for Prometheus HTTP SD, preserving IPv6 brackets and default ports."""
    hostname = url.hostname
    if not hostname:
        return url.netloc.rpartition("@")[2]
    host = f"[{hostname}]" if ":" in hostname else hostname
    port = url.port if url.port is not None else _DEFAULT_PORTS.get(url.scheme.lower())
    return f"{host}:{port}" if port is not None else host


def _attestation_metrics_path(attestation_path: str) -> str:
    """Join any path prefix before /v1/attestation with the sidecar metrics path."""
    trimmed = attestation_path.rstrip("/")
    if trimmed.endswith(_ATTESTATION_SUFFIX):
        prefix = trimmed[: -len(_ATTESTATION_SUFFIX)].rstrip("/")
    else:
        prefix = trimmed
    return f"{prefix}{ENGINE_METRICS_PATH}"


def scrape_targets(cfg: FleetConfig, engines: Iterable[EngineSpec]) -> list[dict[str, Any]]:
    """Prometheus targets per engine, routed via sidecar when auth is required."""
    backend = load_backend(cfg.backend)
    through_sidecar = bool(cfg.engine_api_key_env) and backend.identity.identity_needs_key
    groups = []
    for spec in engines:
        url = urlsplit(spec.url)
        path = url.path.rstrip("/") + backend.metrics.path
        if through_sidecar and spec.attestation_url:
            url = urlsplit(spec.attestation_url)
            path = _attestation_metrics_path(url.path)
        groups.append(
            {
                "targets": [_format_target(url)],
                "labels": {
                    "iid": spec.iid,
                    "backend": cfg.backend,
                    "__scheme__": url.scheme,
                    "__metrics_path__": path,
                },
            }
        )
    return groups
