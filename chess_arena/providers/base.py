"""Provider interface and shared types."""
from __future__ import annotations

import abc
import email.utils
import json
import time
from dataclasses import dataclass, field
from typing import Any, Callable

import httpx

from ..config import (
    DEFAULT_CONNECT_TIMEOUT,
    DEFAULT_FIRST_TOKEN_TIMEOUT,
    DEFAULT_HEADER_TIMEOUT,
    DEFAULT_IDLE_TIMEOUT,
    redact_secrets,
)
from ..reasoning import ReasoningCapabilities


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
    ) -> None:
        super().__init__(message)
        self.message = redact_secrets(message)
        self.category = category
        self.retryable = retryable
        self.status_code = status_code
        self.retry_after = retry_after
        self.detail = redact_secrets(detail) if detail else None

    def to_dict(self) -> dict[str, Any]:
        return {
            "category": self.category,
            "message": self.message,
            "retryable": self.retryable,
            "status_code": self.status_code,
            "retry_after": self.retry_after,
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

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "message": self.message,
            "latency_ms": self.latency_ms,
            "models": [m.to_dict() for m in self.models],
            "capabilities": self.capabilities.to_dict() if self.capabilities else None,
            "model_found": self.model_found,
            "verified_layers": list(self.verified_layers),
            "details": self.details,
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


def error_from_status(status: int, body: str, headers: Any = None) -> ProviderError:
    """Map an HTTP error status to a structured, redacted ProviderError."""
    msg = extract_error_message(body)
    snippet = f" {msg}" if msg else ""
    retry_after = parse_retry_after(headers.get("retry-after") if headers else None)
    if status in (401, 403):
        return ProviderError(
            f"Authentication failed (HTTP {status}).{snippet}",
            category="auth",
            retryable=False,
            status_code=status,
            detail=body[:600],
        )
    if status == 404:
        return ProviderError(
            f"Endpoint or model not found (HTTP 404).{snippet}",
            category="not_found",
            retryable=False,
            status_code=status,
            detail=body[:600],
        )
    if status == 429:
        return ProviderError(
            f"Rate limited by provider (HTTP 429).{snippet}",
            category="rate_limit",
            retryable=True,
            status_code=status,
            retry_after=retry_after,
            detail=body[:600],
        )
    if status in (408, 504):
        return ProviderError(
            f"Provider timed out (HTTP {status}).{snippet}",
            category="timeout",
            retryable=True,
            status_code=status,
            detail=body[:600],
        )
    if status == 400 or status == 422:
        return ProviderError(
            f"Provider rejected the request (HTTP {status}).{snippet}",
            category="bad_request",
            retryable=False,
            status_code=status,
            detail=body[:600],
        )
    if status >= 500:
        return ProviderError(
            f"Provider server error (HTTP {status}).{snippet}",
            category="server",
            retryable=True,
            status_code=status,
            retry_after=retry_after,
            detail=body[:600],
        )
    return ProviderError(
        f"Provider returned HTTP {status}.{snippet}",
        category="http_error",
        retryable=status >= 500,
        status_code=status,
        detail=body[:600],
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


class BaseProvider(abc.ABC):
    """Abstract base class for all AI provider adapters."""

    kind: str = "base"

    def __init__(self, config: ProviderConfig) -> None:
        self.config = config
        self._client: httpx.AsyncClient | None = None

    def set_reasoning_effort(self, level: str) -> None:
        """Update the adapter's reasoning-effort setting for subsequent calls."""
        self.config.reasoning_effort = str(level or "auto")

    # -------------------------------------------------------------- client
    def _get_client(self) -> httpx.AsyncClient:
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
            self._client = httpx.AsyncClient(
                timeout=timeout,
                headers=headers,
                follow_redirects=True,
                limits=httpx.Limits(max_connections=8, max_keepalive_connections=4),
            )
        return self._client

    async def close(self) -> None:
        if self._client is not None and not self._client.is_closed:
            await self._client.aclose()
        self._client = None

    async def __aenter__(self) -> "BaseProvider":
        return self

    async def __aexit__(self, *exc: Any) -> None:
        await self.close()

    # ----------------------------------------------------------- interface
    @abc.abstractmethod
    async def list_models(self) -> list[ModelInfo]:
        """Discover available models from the provider."""

    @abc.abstractmethod
    async def detect_capabilities(self, model: str) -> ReasoningCapabilities:
        """Detect supported reasoning effort controls for a model."""

    @abc.abstractmethod
    async def test_connection(self) -> ConnectionResult:
        """Perform a real connection test (reachability + auth + model listing)."""

    @abc.abstractmethod
    async def generate(self, req: GenerationRequest) -> GenerationResult:
        """Run one inference request and return the raw text result."""
