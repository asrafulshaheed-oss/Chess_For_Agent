"""Provider interface and shared types."""
from __future__ import annotations

import abc
import asyncio
import email.utils
import json
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Awaitable, Callable

import httpx

from ..config import (
    DEFAULT_CONNECT_TIMEOUT,
    DEFAULT_FIRST_TOKEN_TIMEOUT,
    DEFAULT_HEADER_TIMEOUT,
    DEFAULT_IDLE_TIMEOUT,
    LOGS_DIR,
    redact_secrets,
)
from ..reasoning import ReasoningCapabilities

# Provider reliability tuning (see Extra/bugs22.md Part A).
IDLE_CONNECTION_EVICTION_SECONDS = 30.0
TRANSIENT_RETRY_ATTEMPTS = 3
TRANSIENT_RETRY_BACKOFF: tuple[float, ...] = (0.5, 1.0)
TRANSIENT_ERROR_MARKERS = (
    "econnreset",
    "invalid response body",
    "remote protocol error",
    "eof while parsing",
    "connection reset",
    "no choices in response",
    "server disconnected without sending a response",
    "incomplete chunked read",
    "connection closed",
)
RETRYABLE_STATUS_CODES = {402, 408, 429, 500, 502, 503, 504, 520, 521, 522, 524}

_CALL_LOG_LOCK = threading.Lock()


def default_provider_call_sink(record: dict[str, Any]) -> None:
    """Append one provider-call record to the default ``logs/provider_calls.jsonl``.

    Production binds the controller/server storage path; this fallback keeps
    direct adapter usage diagnosable as well. Never raises.
    """
    try:
        path = Path(LOGS_DIR) / "provider_calls.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        line = json.dumps(record, ensure_ascii=False, default=str)
        with _CALL_LOG_LOCK:
            with open(path, "a", encoding="utf-8") as fh:
                fh.write(line + "\n")
    except Exception:  # noqa: BLE001 - diagnostics must never crash inference
        pass


class ProviderError(Exception):
    """Structured provider failure with a stable category."""

    def __init__(
        self,
        message: str,
        *,
        category: str = "provider_error",
        retryable: bool = False,
        status_code: int | None = None,
        retry_after: float | None = None,
        detail: str | None = None,
        code: str | None = None,
        http_status: int | None = None,
    ) -> None:
        super().__init__(message)
        self.message = redact_secrets(message)
        self.category = category
        self.retryable = retryable
        self.status_code = status_code
        self.http_status = http_status if http_status is not None else status_code
        self.retry_after = retry_after
        self.detail = redact_secrets(detail) if detail else None
        self.code = str(code) if code is not None else None
        self.attempts: int = 1

    def to_dict(self) -> dict[str, Any]:
        return {
            "category": self.category,
            "message": self.message,
            "retryable": self.retryable,
            "status_code": self.status_code,
            "http_status": self.http_status,
            "code": self.code,
            "retry_after": self.retry_after,
            "attempts": self.attempts,
        }


@dataclass
class ProviderConfig:
    provider: str
    base_url: str = ""
    api_key: str = ""
    model: str = ""
    reasoning_effort: str = "auto"
    temperature: float | None = None
    max_tokens: int | None = None
    manual_reasoning_levels: list[str] | None = None
    manual_reasoning_parameter: str | None = None
    connect_timeout: float = DEFAULT_CONNECT_TIMEOUT
    header_timeout: float = DEFAULT_HEADER_TIMEOUT
    first_token_timeout: float = DEFAULT_FIRST_TOKEN_TIMEOUT
    idle_timeout: float = DEFAULT_IDLE_TIMEOUT
    stream: bool = True
    extra_headers: dict[str, str] = field(default_factory=dict)
    max_attempts: int = TRANSIENT_RETRY_ATTEMPTS
    retry_backoff: tuple[float, ...] = TRANSIENT_RETRY_BACKOFF

    def public_dict(self) -> dict[str, Any]:
        """Configuration safe to send to the browser (no secrets)."""
        return {
            "provider": self.provider,
            "base_url": self.base_url,
            "model": self.model,
            "reasoning_effort": self.reasoning_effort,
            "temperature": self.temperature,
            "max_tokens": self.max_tokens,
            "manual_reasoning_levels": list(self.manual_reasoning_levels or []),
            "manual_reasoning_parameter": self.manual_reasoning_parameter,
            "stream": self.stream,
            "connect_timeout": self.connect_timeout,
            "header_timeout": self.header_timeout,
            "first_token_timeout": self.first_token_timeout,
            "idle_timeout": self.idle_timeout,
            "has_api_key": bool(self.api_key),
            "max_attempts": self.max_attempts,
        }


@dataclass
class ModelInfo:
    id: str
    name: str | None = None
    context_window: int | None = None
    supported_parameters: list[str] | None = None
    raw: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name or self.id,
            "context_window": self.context_window,
            "supported_parameters": list(self.supported_parameters or []),
        }


@dataclass
class ConnectionResult:
    ok: bool
    message: str
    latency_ms: float | None = None
    models: list[ModelInfo] = field(default_factory=list)
    capabilities: ReasoningCapabilities | None = None
    model_found: bool | None = None
    verified_layers: list[str] = field(default_factory=list)
    details: dict[str, Any] = field(default_factory=dict)
    connection_ok: bool | None = None
    statuses: list[str] = field(default_factory=list)
    checks: list[dict[str, Any]] = field(default_factory=list)
    connection_health: dict[str, Any] = field(default_factory=dict)
    inference_health: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.connection_ok is None:
            self.connection_ok = bool(self.ok)

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "connection_ok": self.connection_ok,
            "message": self.message,
            "latency_ms": self.latency_ms,
            "models": [m.to_dict() for m in self.models],
            "capabilities": self.capabilities.to_dict() if self.capabilities else None,
            "model_found": self.model_found,
            "verified_layers": list(self.verified_layers),
            "details": self.details,
            "statuses": list(self.statuses),
            "checks": list(self.checks),
            "connection_health": dict(self.connection_health),
            "inference_health": dict(self.inference_health),
        }


@dataclass
class GenerationRequest:
    request_id: str
    model: str
    system_prompt: str
    user_prompt: str
    reasoning_effort: str = "auto"  # "auto" or a canonical level
    temperature: float | None = None
    max_tokens: int | None = None
    timeout: float | None = None  # overall deadline (None = unlimited)
    extra: dict[str, Any] = field(default_factory=dict)
    # Streaming/activity hook.  Called only with output the provider actually
    # exposes: kind is "content" (answer text delta) or "reasoning" (provider
    # exposed reasoning delta); meta may carry usage/status details.
    on_stream: Callable[[str, str, dict[str, Any]], None] | None = None
    stream: bool | None = None  # override ProviderConfig.stream for this request

    def emit_stream(self, kind: str, text: str, **meta: Any) -> bool:
        """Deliver one real provider output delta to the activity observer.

        Returns True when the observer indicates the stream can stop early
        (move-first generation: a complete legal move was already received).
        Exceptions in observers must never break generation.
        """
        cb = self.on_stream
        if cb is None or (not text and not meta):
            return False
        try:
            return bool(cb(kind, text, dict(meta)))
        except Exception:  # noqa: BLE001 - observer failure is non-fatal
            return False


@dataclass
class GenerationResult:
    text: str
    finish_reason: str | None = None
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    latency_ms: float = 0.0
    ttft_ms: float | None = None
    model: str | None = None
    chunks: int = 0
    raw_usage: dict[str, Any] | None = None
    reasoning_text: str = ""
    streamed: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "text": self.text,
            "finish_reason": self.finish_reason,
            "prompt_tokens": self.prompt_tokens,
            "completion_tokens": self.completion_tokens,
            "latency_ms": self.latency_ms,
            "ttft_ms": self.ttft_ms,
            "model": self.model,
            "chunks": self.chunks,
            "reasoning_text": self.reasoning_text,
            "streamed": self.streamed,
        }


def parse_retry_after(value: str | None) -> float | None:
    if not value:
        return None
    value = value.strip()
    try:
        return max(0.0, float(value))
    except ValueError:
        pass
    try:
        dt = email.utils.parsedate_to_datetime(value)
        return max(0.0, dt.timestamp() - time.time())
    except (TypeError, ValueError):
        return None


def extract_error_message(body: str) -> str:
    """Pull a short human-readable message out of an error response body."""
    body = (body or "").strip()
    if not body:
        return ""
    try:
        parsed = json.loads(body)
    except (ValueError, json.JSONDecodeError):
        return redact_secrets(body[:400])
    if isinstance(parsed, dict):
        err = parsed.get("error")
        if isinstance(err, dict):
            msg = err.get("message") or err.get("detail") or err.get("code")
            if msg:
                return redact_secrets(str(msg)[:400])
        if isinstance(err, str):
            return redact_secrets(err[:400])
        msg = parsed.get("message") or parsed.get("detail")
        if msg:
            return redact_secrets(str(msg)[:400])
    return redact_secrets(body[:400])


def _status_error_category(status: int) -> tuple[str, bool]:
    if status in (401, 403):
        return "auth", False
    if status == 404:
        return "not_found", False
    if status == 429:
        return "rate_limit", True
    if status == 402:
        return "payment_required", False  # caller may make it retryable when Retry-After is present
    if status in (408, 504):
        return "timeout", True
    if status in (400, 422):
        return "bad_request", False
    if status >= 500:
        return "server", True
    return "http_error", status >= 500


def error_from_status(status: int, body: str, headers: Any = None) -> ProviderError:
    """Map an HTTP error status to a structured, redacted ProviderError."""
    msg = extract_error_message(body)
    snippet = f" {msg}" if msg else ""
    retry_after = parse_retry_after(headers.get("retry-after") if headers else None)
    code: str | None = None
    try:
        parsed = json.loads(body)
        if isinstance(parsed, dict):
            err = parsed.get("error")
            if isinstance(err, dict) and err.get("code") is not None:
                code = str(err.get("code"))
            elif parsed.get("code") is not None:
                code = str(parsed.get("code"))
    except (ValueError, json.JSONDecodeError):
        pass
    if status in (401, 403):
        return ProviderError(
            f"Authentication failed (HTTP {status}).{snippet}",
            category="auth",
            retryable=False,
            status_code=status,
            detail=body[:600],
            code=code,
        )
    if status == 404:
        return ProviderError(
            f"Endpoint or model not found (HTTP 404).{snippet}",
            category="not_found",
            retryable=False,
            status_code=status,
            detail=body[:600],
            code=code,
        )
    if status == 429:
        return ProviderError(
            f"Rate limited by provider (HTTP 429).{snippet}",
            category="rate_limit",
            retryable=True,
            status_code=status,
            retry_after=retry_after,
            detail=body[:600],
            code=code,
        )
    if status == 402:
        return ProviderError(
            f"Provider requires payment or credits (HTTP 402).{snippet}",
            category="payment_required",
            retryable=retry_after is not None,
            status_code=status,
            retry_after=retry_after,
            detail=body[:600],
            code=code,
        )
    if status in (408, 504):
        return ProviderError(
            f"Provider timed out (HTTP {status}).{snippet}",
            category="timeout",
            retryable=True,
            status_code=status,
            retry_after=retry_after,
            detail=body[:600],
            code=code,
        )
    if status == 400 or status == 422:
        return ProviderError(
            f"Provider rejected the request (HTTP {status}).{snippet}",
            category="bad_request",
            retryable=False,
            status_code=status,
            detail=body[:600],
            code=code,
        )
    if status >= 500:
        return ProviderError(
            f"Provider server error (HTTP {status}).{snippet}",
            category="server",
            retryable=True,
            status_code=status,
            retry_after=retry_after,
            detail=body[:600],
            code=code,
        )
    return ProviderError(
        f"Provider returned HTTP {status}.{snippet}",
        category="http_error",
        retryable=status >= 500,
        status_code=status,
        retry_after=retry_after,
        detail=body[:600],
        code=code,
    )


def api_error_from_body(
    data: Any,
    *,
    http_status: int = 200,
    headers: Any = None,
    default_retryable: bool = True,
) -> ProviderError | None:
    """Parse an error object delivered inside a 200 response body.

    Returns a structured ProviderError when ``data`` contains a top-level (or
    first-choice) ``error`` object, else ``None``.
    """
    err: Any = None
    if isinstance(data, dict):
        err = data.get("error")
        if err is None:
            choices = data.get("choices")
            if isinstance(choices, list) and choices and isinstance(choices[0], dict):
                err = choices[0].get("error")
    if not err:
        return None
    code_raw: Any = None
    msg = ""
    if isinstance(err, dict):
        code_raw = err.get("code") if err.get("code") is not None else err.get("status")
        msg = str(err.get("message") or err.get("detail") or code_raw or "Provider returned an error")
    elif isinstance(err, str):
        msg = err
    else:
        msg = str(err)
    code_str = str(code_raw) if code_raw is not None else None
    status: int | None = None
    if isinstance(code_raw, (int, float)) and not isinstance(code_raw, bool) and 100 <= int(code_raw) <= 599:
        status = int(code_raw)
    elif isinstance(code_raw, str):
        try:
            n = int(code_raw)
            if 100 <= n <= 599:
                status = n
        except ValueError:
            pass
    retry_after = parse_retry_after(headers.get("retry-after") if headers else None)
    lower_code = (code_str or "").lower()
    lower_msg = msg.lower()
    if status is not None:
        category, retryable = _status_error_category(status)
        if status == 402:
            retryable = True
    elif any(k in lower_code for k in ("unauthor", "forbidden", "invalid_api_key", "invalid_key")) or any(
        k in lower_msg for k in ("invalid api key", "unauthorized", "authentication")
    ):
        category, retryable = "auth", False
    elif "rate" in lower_code or "rate limit" in lower_msg or "too many requests" in lower_msg:
        category, retryable = "rate_limit", True
    elif any(k in lower_code for k in ("invalid_request", "context_length", "bad_request")):
        category, retryable = "bad_request", False
    elif any(marker in lower_msg for marker in TRANSIENT_ERROR_MARKERS):
        category, retryable = "provider_error", True
    else:
        category, retryable = "api_error", default_retryable
    if isinstance(err, dict) and err.get("code") is None and not isinstance(err.get("status"), (int, float)):
        # Unknown explicit error codes: trust retryability rules above.
        pass
    if retry_after is not None:
        retryable = status not in (401, 403, 400, 404, 422)
    prefix = "Provider API error"
    if code_str:
        prefix += f" (code {code_str})"
    if status is not None and status != http_status:
        prefix += f" [HTTP {http_status}]"
    return ProviderError(
        f"{prefix}: {msg}",
        category=category,
        retryable=retryable,
        status_code=status if status is not None else http_status,
        retry_after=retry_after,
        detail=json.dumps(data, default=str)[:600],
        code=code_str,
        http_status=http_status,
    )


def wrap_transport_error(exc: Exception) -> ProviderError:
    """Map an httpx/network exception to a structured ProviderError."""
    if isinstance(exc, ProviderError):
        return exc
    if isinstance(exc, httpx.TimeoutException):
        return ProviderError(
            f"Request timed out: {type(exc).__name__}",
            category="timeout",
            retryable=True,
        )
    if isinstance(exc, httpx.ConnectError):
        return ProviderError(
            f"Could not connect to provider: {exc}",
            category="connection",
            retryable=True,
        )
    if isinstance(exc, httpx.RemoteProtocolError):
        return ProviderError(
            f"Connection lost while reading provider response: {exc}",
            category="connection",
            retryable=True,
            code="remote_protocol_error",
        )
    if isinstance(exc, httpx.HTTPError):
        return ProviderError(
            f"Network error: {type(exc).__name__}: {exc}",
            category="connection",
            retryable=True,
        )
    return ProviderError(
        f"Unexpected provider error: {type(exc).__name__}: {exc}",
        category="provider_error",
        retryable=False,
    )


def is_transient_error(exc: BaseException) -> bool:
    """True when a whole-request retry is justified (bugs22 Part A.3.3)."""
    if isinstance(exc, ProviderError):
        if not exc.retryable:
            return False
        status = exc.status_code if exc.status_code is not None else exc.http_status
        if status is not None and 400 <= status < 500 and status not in (402, 408, 429):
            return False
        if exc.category in ("auth", "bad_request", "config", "not_found"):
            return False
        return True
    if isinstance(exc, asyncio.CancelledError):
        return False
    if not isinstance(exc, Exception):
        # SystemExit / GeneratorExit and other non-Exception interrupts.
        return False
    status = getattr(exc, "status", None)
    if isinstance(status, int) and status >= 500:
        return True
    msg = str(exc).lower()
    return any(marker in msg for marker in TRANSIENT_ERROR_MARKERS)


def make_connection_checks(
    *,
    endpoint: str = "not_tested",
    auth: str = "not_tested",
    model: str = "not_tested",
    inference: str = "not_tested",
    streaming: str = "not_tested",
    details: dict[str, str] | None = None,
) -> list[dict[str, Any]]:
    """Build the canonical layered connection/inference status checks."""
    details = details or {}
    rows = [
        ("Endpoint reachable", "endpoint", endpoint),
        ("Authentication successful", "auth", auth),
        ("Model available", "model", model),
        ("Inference verified", "inference", inference),
        ("Streaming verified", "streaming", streaming),
    ]
    out: list[dict[str, Any]] = []
    for name, key, status in rows:
        item: dict[str, Any] = {"name": name, "status": status}
        if details.get(key):
            item["detail"] = details[key]
        out.append(item)
    return out


def statuses_from_checks(checks: list[dict[str, Any]], *, unavailable: bool = False) -> list[str]:
    if unavailable:
        return ["Provider unavailable"]
    return [str(c.get("name")) for c in checks if c.get("status") == "verified"]


def _connection_pool_size(client: httpx.AsyncClient | None) -> int:
    """Best-effort live connection count for diagnostics (never raises)."""
    if client is None:
        return 0
    try:
        transport = getattr(client, "_transport", None)
        pool = getattr(transport, "_pool", None)
        connections = getattr(pool, "connections", None)
        if connections is not None:
            return len(connections)
        # MockTransport / custom transports have no shared pool.
        return 0
    except Exception:  # noqa: BLE001 - diagnostics must never fail a call
        return 0


def summarize_provider_calls(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Aggregate provider_calls.jsonl records into per-provider diagnostics.

    Returns lifecycle/latency/TTFT/interruption/last success/failure/error
    category/retry count/recovery status for every (provider, model) pair.
    """
    groups: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for rec in records:
        if not isinstance(rec, dict):
            continue
        key = (str(rec.get("provider") or "unknown"), str(rec.get("model") or "unknown"))
        groups.setdefault(key, []).append(rec)
    out: list[dict[str, Any]] = []
    for (provider, model), rows in groups.items():
        rows_sorted = sorted(rows, key=lambda r: float(r.get("timestamp") or 0.0))
        successes = [r for r in rows_sorted if r.get("outcome") == "success"]
        failures = [r for r in rows_sorted if r.get("outcome") == "failed"]
        retried = [r for r in rows_sorted if r.get("outcome") == "retried"]
        latencies = [
            float(r.get("latency_ms"))
            for r in successes
            if isinstance(r.get("latency_ms"), (int, float))
        ]
        ttfts = [
            float(r.get("ttft_ms"))
            for r in successes
            if isinstance(r.get("ttft_ms"), (int, float))
        ]
        interruptions = sum(
            1
            for r in rows_sorted
            if r.get("streaming_interrupted")
            or str(r.get("error_code") or "") in ("stream_error", "remote_protocol_error")
        )
        last_success = successes[-1] if successes else None
        last_failure = failures[-1] if failures else None
        latest = rows_sorted[-1] if rows_sorted else None
        latest_outcome = latest.get("outcome") if latest else None
        if last_failure is None:
            lifecycle = "healthy" if successes else "idle"
            recovery = "stable" if successes else "unknown"
            error_category = None
            last_error_code = None
        elif latest_outcome == "success":
            lifecycle = "recovered"
            recovery = "recovered"
            error_category = last_failure.get("error_category") or last_failure.get("error_code")
            last_error_code = last_failure.get("error_code")
        elif latest_outcome == "retried":
            lifecycle = "recovering"
            recovery = "retrying"
            error_category = last_failure.get("error_category") or last_failure.get("error_code")
            last_error_code = last_failure.get("error_code")
        elif successes:
            lifecycle = "degraded"
            recovery = "failing"
            error_category = last_failure.get("error_category") or last_failure.get("error_code")
            last_error_code = last_failure.get("error_code")
        else:
            lifecycle = "failed"
            recovery = "failing"
            error_category = last_failure.get("error_category") or last_failure.get("error_code")
            last_error_code = last_failure.get("error_code")
        endpoint = ""
        for r in reversed(rows_sorted):
            if r.get("endpoint"):
                endpoint = str(r.get("endpoint"))
                break
        out.append(
            {
                "provider": provider,
                "model": model,
                "endpoint": endpoint,
                "calls": len(rows_sorted),
                "successes": len(successes),
                "failures": len(failures),
                "retries": len(retried),
                "retry_count": sum(max(0, int(r.get("attempt") or 1) - 1) for r in rows_sorted),
                "streaming_interruptions": interruptions,
                "latency_ms_avg": round(sum(latencies) / len(latencies), 1) if latencies else None,
                "latency_ms_last": round(latencies[-1], 1) if latencies else None,
                "ttft_ms_avg": round(sum(ttfts) / len(ttfts), 1) if ttfts else None,
                "ttft_ms_last": round(ttfts[-1], 1) if ttfts else None,
                "last_success": last_success.get("timestamp") if last_success else None,
                "last_failure": last_failure.get("timestamp") if last_failure else None,
                "last_error_category": error_category,
                "last_error_code": last_error_code,
                "last_attempt": rows_sorted[-1].get("attempt") if rows_sorted else None,
                "lifecycle": lifecycle,
                "recovery_status": recovery,
                "last_outcome": latest_outcome,
            }
        )
    out.sort(key=lambda r: (r["provider"], r["model"]))
    return out


class BaseProvider(abc.ABC):
    """Abstract base class for all AI provider adapters."""

    kind: str = "base"

    def __init__(self, config: ProviderConfig) -> None:
        self.config = config
        self._client: httpx.AsyncClient | None = None
        self._transport_override: httpx.AsyncBaseTransport | None = None
        self._active_clients: set[httpx.AsyncClient] = set()
        self.call_sink: Callable[[dict[str, Any]], None] | None = None

    def set_reasoning_effort(self, level: str) -> None:
        """Update the adapter's reasoning-effort setting for subsequent calls."""
        self.config.reasoning_effort = str(level or "auto")

    def bind_call_sink(self, sink: Callable[[dict[str, Any]], None] | None) -> None:
        """Attach a per-controller/server forensic call sink."""
        self.call_sink = sink

    # -------------------------------------------------------------- client
    def _new_isolation_id(self) -> str:
        return f"{self.kind or 'provider'}-{uuid.uuid4().hex[:12]}"

    def _make_isolated_client(self) -> httpx.AsyncClient:
        """Create a fresh, bounded-pool HTTP client for one provider attempt.

        The client is never shared across turns/attempts; callers must close it
        in a ``finally`` block (see ``_run_with_transient_retries``).  Keep-alive
        connections are evicted after 30 s (and the client is closed anyway).
        """
        timeout = httpx.Timeout(
            connect=self.config.connect_timeout,
            read=None,
            write=30.0,
            pool=self.config.connect_timeout,
        )
        headers = {
            "User-Agent": "ChessArena/1.0",
            "Accept": "application/json",
        }
        headers.update(self.config.extra_headers or {})
        kwargs: dict[str, Any] = {
            "timeout": timeout,
            "headers": headers,
            "follow_redirects": True,
            "limits": httpx.Limits(
                max_connections=8,
                max_keepalive_connections=4,
                keepalive_expiry=IDLE_CONNECTION_EVICTION_SECONDS,
            ),
        }
        transport = self._transport_override
        if transport is None and self._client is not None and not self._client.is_closed:
            # Backwards-compatible test injection: reuse an injected MockTransport.
            candidate = getattr(self._client, "_transport", None)
            if candidate is not None and type(candidate).__name__ == "MockTransport":
                transport = candidate
        if transport is not None:
            kwargs["transport"] = transport
        client = httpx.AsyncClient(**kwargs)
        self._active_clients.add(client)
        return client

    async def _close_client(self, client: httpx.AsyncClient | None) -> None:
        if client is None:
            return
        self._active_clients.discard(client)
        try:
            if not client.is_closed:
                await client.aclose()
        except Exception:  # noqa: BLE001 - best-effort cleanup
            try:
                await asyncio.shield(client.aclose())
            except Exception:  # noqa: BLE001
                pass

    def _get_client(self) -> httpx.AsyncClient:
        """Legacy persistent client helper (not used for generation calls)."""
        if self._client is None or self._client.is_closed:
            timeout = httpx.Timeout(
                connect=self.config.connect_timeout,
                read=None,
                write=30.0,
                pool=self.config.connect_timeout,
            )
            headers = {
                "User-Agent": "ChessArena/1.0",
                "Accept": "application/json",
            }
            headers.update(self.config.extra_headers or {})
            kwargs: dict[str, Any] = {
                "timeout": timeout,
                "headers": headers,
                "follow_redirects": True,
                "limits": httpx.Limits(max_connections=8, max_keepalive_connections=4, keepalive_expiry=IDLE_CONNECTION_EVICTION_SECONDS),
            }
            if self._transport_override is not None:
                kwargs["transport"] = self._transport_override
            self._client = httpx.AsyncClient(**kwargs)
        return self._client

    async def close(self) -> None:
        for client in list(self._active_clients):
            await self._close_client(client)
        if self._client is not None and not self._client.is_closed:
            await self._client.aclose()
        self._client = None

    async def __aenter__(self) -> "BaseProvider":
        return self

    async def __aexit__(self, *exc: Any) -> None:
        await self.close()

    # -------------------------------------------------------- call telemetry
    def _emit_call_record(self, record: dict[str, Any]) -> None:
        sink = self.call_sink
        if sink is None:
            return
        try:
            sink(record)
        except Exception:  # noqa: BLE001 - diagnostics never break inference
            pass

    def _endpoint_label(self) -> str:
        for attr in ("base_url", "root_url"):
            value = getattr(self, attr, None)
            if isinstance(value, str) and value:
                return value
        return str(self.config.base_url or "")

    def _emit_provider_retry(self, req: GenerationRequest, info: dict[str, Any]) -> None:
        cb = req.extra.get("provider_retry_cb") if isinstance(req.extra, dict) else None
        if callable(cb):
            try:
                cb(info)
            except Exception:  # noqa: BLE001 - observer failure is non-fatal
                pass

    async def _run_with_transient_retries(
        self,
        req: GenerationRequest,
        attempt_fn: Callable[[httpx.AsyncClient, int, dict[str, Any]], Awaitable[GenerationResult]],
        *,
        t0: float | None = None,
    ) -> GenerationResult:
        """Run one logical provider call with isolated clients + retries.

        - fresh bounded-pool HTTP client per attempt, always closed in ``finally``
        - whole-request retry on transient errors (5xx, transport drops,
          200-with-error/no-choices, mid-stream errors), max 3 attempts
        - 4xx auth/validation errors fail fast
        - honors ``Retry-After``; retries stay inside the move-time deadline
        - logs one ``provider_calls.jsonl`` record per attempt
        """
        t0 = time.perf_counter() if t0 is None else t0
        max_attempts = max(1, int(getattr(self.config, "max_attempts", TRANSIENT_RETRY_ATTEMPTS) or 1))
        backoff = tuple(getattr(self.config, "retry_backoff", TRANSIENT_RETRY_BACKOFF) or ())
        if not backoff:
            backoff = (0.0,)
        deadline = None
        if req.timeout is not None:
            deadline = time.monotonic() + max(0.05, float(req.timeout))

        attempt = 0
        last_err: ProviderError | None = None
        while attempt < max_attempts:
            attempt += 1
            client = self._make_isolated_client()
            isolation_id = self._new_isolation_id()
            pool_start = _connection_pool_size(client)
            telemetry: dict[str, Any] = {"http_status": None, "chunks": 0}
            attempt_t0 = time.perf_counter()
            result: GenerationResult | None = None
            err: ProviderError | None = None
            cancelled = False
            timed_out = False
            try:
                remaining: float | None = None
                if deadline is not None:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0.02:
                        timed_out = True
                        raise asyncio.TimeoutError()
                coro = attempt_fn(client, attempt, telemetry)
                if remaining is not None:
                    result = await asyncio.wait_for(coro, timeout=max(0.05, remaining))
                else:
                    result = await coro
            except asyncio.CancelledError:
                cancelled = True
                raise
            except asyncio.TimeoutError:
                timed_out = True
                if req.timeout is not None:
                    err = ProviderError(
                        f"Generation exceeded the allowed time ({req.timeout:.1f}s)",
                        category="timeout",
                        retryable=True,
                    )
                else:
                    err = ProviderError(
                        "Provider call timed out",
                        category="timeout",
                        retryable=True,
                    )
            except ProviderError as exc:
                err = exc
            except Exception as exc:  # noqa: BLE001 - mapped to structured error
                err = wrap_transport_error(exc)
            finally:
                pool_end = _connection_pool_size(client)
                await self._close_client(client)

            elapsed_ms = round((time.perf_counter() - attempt_t0) * 1000.0, 1)
            chunks = int(telemetry.get("chunks") or 0)
            if result is not None:
                chunks = max(chunks, int(getattr(result, "chunks", 0) or 0))
            base_record: dict[str, Any] = {
                "provider": self.kind or self.config.provider,
                "model": req.model or self.config.model,
                "endpoint": self._endpoint_label(),
                "request_id": req.request_id,
                "attempt": attempt,
                "http_status": telemetry.get("http_status"),
                "error_code": None,
                "error_message": None,
                "elapsed_ms": elapsed_ms,
                "latency_ms": round(getattr(result, "latency_ms", 0.0), 1) if result is not None else None,
                "ttft_ms": getattr(result, "ttft_ms", None) if result is not None else None,
                "streamed": bool(getattr(result, "streamed", False)) if result is not None else False,
                "stream_chunks_received": chunks,
                "streaming_interrupted": bool(err is not None and chunks > 0),
                "retry_delay_ms": 0,
                "outcome": "success",
                "connection_pool_size_at_start": pool_start,
                "connection_pool_size_at_end": pool_end,
                "isolation_client_id": isolation_id,
                "timestamp": time.time(),
            }

            if cancelled:
                rec = {
                    **base_record,
                    "outcome": "failed",
                    "error_code": "cancelled",
                    "error_message": "Provider call cancelled",
                }
                self._emit_call_record(rec)
                raise asyncio.CancelledError()

            if err is None and result is not None:
                self._emit_call_record(base_record)
                return result

            assert err is not None
            last_err = err
            err.attempts = attempt
            if telemetry.get("http_status") is None and err.http_status is not None:
                telemetry["http_status"] = err.http_status
            rec_err = {
                **base_record,
                "http_status": telemetry.get("http_status"),
                "error_code": err.code or err.category,
                "error_message": err.message,
                "error_category": err.category,
                "status_code": err.status_code,
            }
            remaining_after: float | None = None
            if deadline is not None:
                remaining_after = deadline - time.monotonic()
            should_retry = (
                not timed_out
                and is_transient_error(err)
                and attempt < max_attempts
                and (remaining_after is None or remaining_after > 0.05)
            )
            if timed_out:
                should_retry = False
                # A deadline cut-off is terminal for this logical call: the
                # controller turns it into a timeout skip, never a stuck state.
            if should_retry:
                delay = err.retry_after
                if delay is None:
                    delay = backoff[min(attempt - 1, len(backoff) - 1)]
                delay = max(0.0, float(delay))
                if remaining_after is not None and delay >= remaining_after - 0.05:
                    # Not enough move budget left to wait and retry cleanly.
                    deadline_err = ProviderError(
                        f"Move-time deadline reached before retry (needed {delay:.1f}s, {remaining_after:.2f}s remaining)",
                        category="timeout",
                        retryable=True,
                        status_code=err.status_code,
                        http_status=err.http_status,
                        code=err.code,
                        detail=err.detail,
                    )
                    deadline_err.attempts = attempt
                    rec = {**rec_err, "outcome": "failed", "error_code": deadline_err.code or deadline_err.category, "error_message": deadline_err.message}
                    self._emit_call_record(rec)
                    raise deadline_err
                rec = {**rec_err, "outcome": "retried", "retry_delay_ms": int(round(delay * 1000.0))}
                self._emit_call_record(rec)
                self._emit_provider_retry(
                    req,
                    {
                        "provider": self.kind or self.config.provider,
                        "model": req.model or self.config.model,
                        "attempt": attempt,
                        "next_attempt": attempt + 1,
                        "retry_delay_ms": int(round(delay * 1000.0)),
                        "error_code": err.code or err.category,
                        "error_message": err.message,
                        "error_category": err.category,
                        "status_code": err.status_code,
                        "isolation_client_id": isolation_id,
                        "request_id": req.request_id,
                    },
                )
                if delay > 0:
                    await asyncio.sleep(delay)
                continue

            self._emit_call_record({**rec_err, "outcome": "failed"})
            raise err

        # Defensive: loop always returns or raises.
        if last_err is not None:
            raise last_err
        raise ProviderError("Provider call failed", category="provider_error", retryable=False)

    # ---------------------------------------------------- connection health
    async def _run_inference_probe(
        self,
        *,
        model: str | None = None,
        stream: bool = True,
        timeout: float = 30.0,
    ) -> dict[str, Any]:
        """Optional real small inference call to verify inference separately from
        connection/auth reachability.  Never fabricates success."""
        target_model = (model or self.config.model or "").strip()
        if not target_model:
            try:
                models = await self.list_models()
                if models:
                    target_model = models[0].id
            except ProviderError as exc:
                return {
                    "tested": True,
                    "ok": False,
                    "streaming": None,
                    "latency_ms": None,
                    "ttft_ms": None,
                    "error": exc.message,
                    "error_category": exc.category,
                }
        probe_timeout = max(1.0, float(timeout))
        req = GenerationRequest(
            request_id=f"conn-probe-{uuid.uuid4().hex[:8]}",
            model=target_model,
            system_prompt="You are a connectivity probe. Reply with the single word OK.",
            user_prompt="Reply with OK.",
            reasoning_effort="auto",
            max_tokens=16,
            timeout=probe_timeout,
            stream=bool(stream),
            extra={"no_stream": not stream, "connection_probe": True},
        )
        t0 = time.perf_counter()
        try:
            res = await self.generate(req)
            elapsed = round((time.perf_counter() - t0) * 1000.0, 1)
            return {
                "tested": True,
                "ok": True,
                "model": target_model,
                "stream_requested": bool(stream),
                "streaming": bool(getattr(res, "streamed", False)),
                "latency_ms": elapsed,
                "provider_latency_ms": getattr(res, "latency_ms", None),
                "ttft_ms": getattr(res, "ttft_ms", None),
                "finish_reason": getattr(res, "finish_reason", None),
                "response_preview": (getattr(res, "text", "") or "")[:80],
                "error": None,
                "error_category": None,
            }
        except asyncio.CancelledError:
            raise
        except ProviderError as exc:
            elapsed = round((time.perf_counter() - t0) * 1000.0, 1)
            return {
                "tested": True,
                "ok": False,
                "model": target_model,
                "stream_requested": bool(stream),
                "streaming": False,
                "latency_ms": elapsed,
                "ttft_ms": None,
                "error": exc.message,
                "error_category": exc.category,
                "status_code": exc.status_code,
                "error_code": exc.code,
            }
        except Exception as exc:  # noqa: BLE001
            return {
                "tested": True,
                "ok": False,
                "model": target_model,
                "stream_requested": bool(stream),
                "streaming": False,
                "latency_ms": round((time.perf_counter() - t0) * 1000.0, 1),
                "ttft_ms": None,
                "error": f"{type(exc).__name__}: {exc}",
                "error_category": "provider_error",
            }

    def _finish_connection_result(
        self,
        *,
        checks: list[dict[str, Any]],
        connection_ok: bool,
        unavailable: bool,
        inference: dict[str, Any] | None = None,
    ) -> tuple[list[str], dict[str, Any], dict[str, Any]]:
        if inference and inference.get("tested"):
            inf_ok = bool(inference.get("ok"))
            for c in checks:
                if c["name"] == "Inference verified":
                    c["status"] = "verified" if inf_ok else "failed"
                    if not inf_ok and inference.get("error"):
                        c["detail"] = str(inference.get("error"))[:300]
                elif c["name"] == "Streaming verified":
                    if inf_ok and inference.get("streaming"):
                        c["status"] = "verified"
                    elif inf_ok and inference.get("stream_requested"):
                        c["status"] = "failed"
                        c["detail"] = "Streaming was requested but the response arrived non-streamed."
                    else:
                        c["status"] = "not_tested"
        statuses = statuses_from_checks(checks, unavailable=unavailable)
        connection_health = {
            "ok": connection_ok,
            "unavailable": unavailable,
            "status": "Provider unavailable" if unavailable else ("verified" if connection_ok else "failed"),
            "checks": [c for c in checks[:3]],
        }
        inference_health = inference or {
            "tested": False,
            "ok": None,
            "streaming": None,
            "note": "Inference not tested (connection test checks reachability/auth/model only).",
        }
        return statuses, connection_health, inference_health

    # ----------------------------------------------------------- interface
    @abc.abstractmethod
    async def list_models(self) -> list[ModelInfo]:
        """Discover available models from the provider."""

    @abc.abstractmethod
    async def detect_capabilities(self, model: str) -> ReasoningCapabilities:
        """Detect supported reasoning effort controls for a model."""

    @abc.abstractmethod
    async def test_connection(
        self,
        *,
        verify_inference: bool = False,
        inference_stream: bool = True,
        inference_timeout: float = 30.0,
    ) -> ConnectionResult:
        """Perform a real connection test (reachability + auth + model listing)."""

    @abc.abstractmethod
    async def generate(self, req: GenerationRequest) -> GenerationResult:
        """Run one inference request and return the raw text result."""
