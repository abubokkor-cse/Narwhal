---
description: Transfer prompt KV caches from prefill to decode engines using each backend's connector, time bounds, and transport.
type: concept
---

# KV handoff

During prefill, an engine builds the prompt's KV cache. The decode engine needs that cache before generating the first token. The fleet's KV connector determines how the cache moves between engines and how long the handoff may take. See [Engine backends](../reference/backends.md) for connector support per backend.

## Two legs

Each request runs as two engine calls:

- **Prefill leg**: The router sends the body to the prefill engine with `max_tokens: 1` and `stream: false`. The engine builds the prompt's KV cache, and the router discards the returned token.
- **Decode leg**: The router sends the original prompt to the decode engine with `stream: true`. The decode engine pulls the KV cache from prefill and generates the full reply.

On TensorRT-LLM, requests capped at 1 output token run as a single call to the prefill engine instead (see [Sequential connectors](#sequential-connectors)).

`engine.connector` in the router fleet file selects the KV connector shared by every engine in the fleet. The connector injects request fields to coordinate the transfer directly between engines, keeping KV cache bytes off the router.

With sequential connectors, decode can occasionally land on the same engine that ran prefill. That leg omits handoff fields and skips KV transfer. The scheduler avoids same-engine placement whenever another decode engine is available.

## Connectors

| Backend | Connector | Leg order | Handoff |
| --- | --- | --- | --- |
| vLLM | `nixl` | Sequential | The prefill reply identifies the prefill engine and KV blocks. Decode pulls those blocks using those parameters. |
| TensorRT-LLM | `ucx` or `nixl` | Sequential | Prefill runs context-only. Decode runs generation-only with the returned parameters and prompt token IDs. |
| SGLang | `mooncake` | Concurrent | Both legs include the prefill engine's bootstrap address and a router-generated room number. |
| llama.cpp | `slot-file` | Sequential, staged | The router saves the prefill engine's slot to a shared file and restores it into a decode engine slot. |

### Sequential connectors

Prefill completes before decode placement starts. The prefill reply must carry the connector's handoff parameters. Omitting them fails the attempt under class `kv_handoff`. See [Engine health](engine-health.md).

TensorRT-LLM decode legs always return at least 2 tokens. When a request sets an output limit of 1 (`max_completion_tokens`, or `max_tokens` if unset), the router sends one streamed call straight to the prefill engine without handoff fields. It estimates cost on that engine alone and skips [decode checks](admission.md#decode-checks). Missing `serving.prefill_timeout_s` counts as a `timeout` failure against that engine. The journal row marks `single_leg: true`.

### Concurrent connector

The router picks both engines up front, starts prefill in the background, and dispatches decode immediately. While prefill runs, the request holds a decode slot for up to 30 s (`decode_wait_s`). Once prefill finishes, the timer resets to `min(first_token_limit, 30 s)` (see [First token limit](#first-token-limit)). Because the slot is occupied during prefill, role control counts that mean wait in [slot time](profiles.md#decode-plane). If prefill fails, the router cancels decode and reports the prefill error.

### Staged connector

llama.cpp stores each prompt in a numbered slot, so the router stages handoffs in four steps:

1. Claim a free prefill slot and run prefill there.
2. Ask the prefill engine to save that slot to a file.
3. Claim a free decode slot and ask the decode engine to restore the file.
4. Run decode in the restored slot.

If an engine has no free slot, the request waits for one. Both engines must share the same slot-file directory.

## Handoff bound

Two separate deadlines govern the interval between prefill completion and the first decoded token:

| Limit | Span | Set by | When it is missed |
| --- | --- | --- | --- |
| Handoff bound | Prefill completion to decode dispatch | The prefill engine's KV lease | The attempt fails as an expired handoff. |
| [First token limit](#first-token-limit) | Decode call to first token, including KV transfer | `engine.first_token_timeout_s`, lent prefill, and projected seat wait | The decode leg fails against the decode engine. |

The handoff bound covers router-side seat waits before dispatch. The first-token limit covers waits after dispatch, either inside the engine or during `slot-file` slot claims.

With sequential connectors, the prefill engine retains a request's KV cache for a finite lease time. The router reads that KV lease from each engine's attested launch settings:

| Backend | KV lease | Bound |
| --- | --- | --- |
| vLLM | `kv_lease_duration` from NIXL connector config | Five-sixths of the lease |
| TensorRT-LLM | Engine KV transfer timeout | Five-sixths of the lease |
| SGLang, llama.cpp | None | None |

Decode must dispatch within the bound after prefill finishes. Waiting longer for a decode seat fails the attempt as an expired handoff. Expired handoffs are transient and retryable. Exhausting retries returns HTTP 504 with `handoff_expired`.

In `GET /narwhal/state`, `handoff` reports `kv_lease_s`, `renewal_s`, and `bound_s` per engine.

## First token limit

Once decode dispatches, the decode engine has a fixed limit to return its first token (including KV transfer time). With the concurrent connector, that timer starts when prefill completes and caps at 30 s.

The first token is the first stream chunk carrying an output token. TensorRT-LLM emits one chunk per decoding step, sometimes with empty text (for partial multi-byte characters or held-back text). The router counts each of those chunks as a token regardless.

At decode dispatch, the router sums up to three parts to set the limit:

- `engine.first_token_timeout_s`.
- Remaining cold-estimated duration of any lent prefill running on that decode engine at dispatch time (see [Prefill on decode engines](placement.md#prefill-on-decode-engines)).
- With `serving.admission: predictive` and a sequential connector, any remaining wait before admission's projected decode-slot opening (plus headroom, capped at the request's TTFT deadline; see [Decode checks](admission.md#decode-checks)). Concurrent connectors finish waiting before prefill ends, so nothing is added there.

The first two parts define the calibrated limit. Once a decode leg starts, its limit is fixed, and the scheduler caps new lent prefill at 80% of every waiting leg's remaining slack before its calibrated limit.

If a first token arrives past the calibrated limit during a seat-wait extension, the router still accepts it. It also records a role-controller risk event and excludes the handoff from admission's mean handoff delay (see [TTFT check](admission.md#ttft-check)).

Both extensions delay stall detection on a decode engine. Lent prefill can add up to about `slo.ttft_s` (since lending stays within the TTFT budget). Seat-wait extensions can also approach `slo.ttft_s` if prefill finishes faster than projected, starting decode earlier while the projected seat timestamp remains fixed.

A decode leg missing its first-token limit fails unless the engine is actively queueing it. Both conditions must hold for the leg to count as queued:

- Another request on that engine emitted a token within the last second.
- No leg started later on that engine has emitted its first token yet.

Queued legs wait up to three times their limit, failing immediately if a newer leg produces a first token or the engine is lost. Total seconds waited past the limit are written to `queued_past_limit_s` in the [journal row](../reference/files/journal.md#request-row). Failed attempts also record a risk event that resets demand evidence before moving a decode engine to prefill (see [Role control](role-control.md#demand-evidence)).

Deployments calibrate `engine.first_token_timeout_s` from measured handoffs (see [Running preflight and calibration](../measure/preflight.md)).

After the first token (or first chat chunk on SGLang), silence for `engine.decode_read_timeout_s` fails the decode leg. SGLang chat requests with `tools` are an exception (see [SGLang](../reference/configuration/engine-launch.md#sglang)).

## Stale handoff paths

SGLang engines track their own roles, and decode engines cache transfer endpoints for each prefill engine they've pulled from. Every time an engine re-enters prefill, it opens a fresh endpoint. A decode engine holding the old endpoint can't pull from it and times out after 30 s.

The router assigns each prefill engine a generation incremented on every entry into prefill. A path is stale if the decode engine last pulled from an earlier generation:

- The scheduler avoids stale pairs whenever a fresh prefill-to-decode path exists, waiting for seats on fresh engines instead.
- The monitoring loop's `transfer_refresh` stage refreshes one idle stale decode engine at a time by toggling it to prefill and back to decode. While a role's sole engine is switching, the router waits for the switch to finish before placing requests.
- If a prefill engine has no fresh decode engine, the router holds the least-loaded stale decode engine until idle, then refreshes it. A build's sole decode engine stays in placement while another prefill engine has a fresh path to it.
- SGLang rejects role switches while a decode engine holds KV memory from aborted transfers. The router keeps it out of placement and retries for up to 45 s, falling back to later passes if switching still fails.

Backends with router-assigned roles never develop stale paths.

## Transport

Deployments configure engines with one of two KV transports:

- **`ucx_tcp`**: UCX over TCP.
- **`ucx_rdma`**: UCX over remote direct memory access (RDMA), via each engine host's host channel adapter (HCA).

During deployment, `discover` picks `ucx_rdma` when engines span multiple hosts and every host has an active HCA port. Otherwise it picks `ucx_tcp`. Fleets can override this explicitly. See [Engine launch settings](../reference/configuration/engine-launch.md) for options and [Fabric qualification](fabric-qualification.md) for verification checks.
