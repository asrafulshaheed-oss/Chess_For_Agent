"""OpenAI-compatible chat-completions adapter.

Used for Token Harbor, OpenRouter and custom OpenAI-compatible endpoints
(including LM Studio and llama-server via subclassing).  Supports streaming
SSE, cancellation, layered watchdogs, capability detection from model
metadata, honest reasoning-effort mapping, per-call isolated HTTP clients and
whole-request transient retries (bugs22 Part A).
"""
from __future__ import annotations

import asyncio
import json
import time
from typing import Any

import httpx

from ..config import redact_secrets
from ..reasoning import (
    ReasoningCapabilities,
    manual_capabilities,
    normalize_level,
    parse_provider_reasoning_block,
    parse_supported_parameters,
    unknown_capabilities,
    validate_effort_choice,
)
from .base import (
    BaseProvider,
    ConnectionResult,
    GenerationRequest,
    GenerationResult,
    ModelInfo,
    ProviderConfig,
    ProviderError,
    api_error_from_body,
    error_from_status,
    make_connection_checks,
    wrap_transport_error,
)


class OpenAICompatProvider(BaseProvider):
    """Generic OpenAI-compatible provider."""

    kind = "custom"

    def __init__(self, config: ProviderConfig) -> None:
        super().__init__(config)
        self.kind = config.provider or "custom"
        self._models_cache: list[dict[str, Any]] | None = None
        self._models_cache_at: float = 0.0
        self._caps_cache: dict[str, ReasoningCapabilities] = {}

    # ------------------------------------------------------------------ URLs
    @property
    def base_url(self) -> str:
        url = (self.config.base_url or "").strip().rstrip("/")
        if not url:
            return ""
        # If the user gave just a host (no path), use the standard /v1 prefix.
        from urllib.parse import urlsplit

        parts = urlsplit(url)
        if parts.path in ("", "/"):
            url = url + "/v1"
        return url

    @property
    def root_url(self) -> str:
        base = self.base_url
        if base.endswith("/v1"):
            return base[: -len("/v1")]
        return base

    def _auth_headers(self) -> dict[str, str]:
        headers: dict[str, str] = {}
        if self.config.api_key:
            headers["Authorization"] = f"Bearer {self.config.api_key}"
        if self.kind == "openrouter":
            headers.setdefault("HTTP-Referer", "http://localhost")
            headers.setdefault("X-Title", "Chess Arena")
        return headers

    # ---------------------------------------------------------------- models
    def _parse_model_entry(self, raw: Any) -> ModelInfo | None:
        if not isinstance(raw, dict):
            if isinstance(raw, str):
                return ModelInfo(id=raw, name=raw)
            return None
        mid = raw.get("id") or raw.get("model") or raw.get("name")
        if not isinstance(mid, str) or not mid.strip():
            return None
        mid = mid.strip()
        name = raw.get("label") or raw.get("display_name") or raw.get("name") or mid
        if not isinstance(name, str):
            name = mid
        ctx = None
        for key in ("context_length", "context_window", "max_context_length", "max_model_len"):
            v = raw.get(key)
            if isinstance(v, (int, float)) and v > 0:
                ctx = int(v)
                break
        if ctx is None:
            meta = raw.get("meta")
            if isinstance(meta, dict) and isinstance(meta.get("n_ctx"), (int, float)):
                ctx = int(meta["n_ctx"])
        params = raw.get("supported_parameters")
        if isinstance(params, list):
            params = [str(p) for p in params]
        else:
            params = None
        return ModelInfo(id=mid, name=str(name), context_window=ctx, supported_parameters=params, raw=raw)

    async def _fetch_models_raw(self) -> list[dict[str, Any]]:
        if not self.base_url:
            raise ProviderError("Base URL is not configured for this provider.", category="config", retryable=False)
        url = f"{self.base_url}/models"
        client = self._make_isolated_client()
        try:
            resp = await asyncio.wait_for(
                client.get(url, headers=self._auth_headers()),
                timeout=self.config.header_timeout,
            )
        except asyncio.TimeoutError:
            raise ProviderError(
                f"Timed out after {self.config.header_timeout:.0f}s waiting for {url}",
                category="timeout",
                retryable=True,
            )
        except Exception as exc:  # noqa: BLE001 - mapped to structured error
            raise wrap_transport_error(exc)
        finally:
            await self._close_client(client)
        if resp.status_code >= 400:
            raise error_from_status(resp.status_code, resp.text[:2000], resp.headers)
        try:
            payload = resp.json()
        except (ValueError, json.JSONDecodeError):
            raise ProviderError(
                f"Provider returned non-JSON from {url}: {redact_secrets(resp.text[:200])}",
                category="bad_response",
                retryable=False,
            )
        err = api_error_from_body(payload, http_status=resp.status_code, headers=resp.headers)
        if err is not None:
            raise err
        data: Any
        if isinstance(payload, dict):
            data = payload.get("data")
            if data is None:
                data = payload.get("models")
            if data is None and ("id" in payload or "model" in payload):
                data = [payload]
        else:
            data = payload
        if not isinstance(data, list):
            raise ProviderError("Unexpected model list format from provider", category="bad_response", retryable=False)
        raw_models = [m for m in data if isinstance(m, dict)]
        self._models_cache = raw_models
        self._models_cache_at = time.monotonic()
        return raw_models

    async def list_models(self) -> list[ModelInfo]:
        raw_models = await self._fetch_models_raw()
        models: list[ModelInfo] = []
        for raw in raw_models:
            info = self._parse_model_entry(raw)
            if info:
                models.append(info)
        return models

    def _find_raw_model(self, model: str) -> dict[str, Any] | None:
        if not self._models_cache:
            return None
        for raw in self._models_cache:
            mid = raw.get("id") or raw.get("model") or raw.get("name")
            if mid == model:
                return raw
        return None

    # -------------------------------------------------------------- reasoning
    async def detect_capabilities(self, model: str) -> ReasoningCapabilities:
        cache_key = f"{self.base_url}|{model}|{self.config.manual_reasoning_parameter}|{self.config.manual_reasoning_levels}"
        if cache_key in self._caps_cache:
            return self._caps_cache[cache_key]
        caps: ReasoningCapabilities | None = None
        raw_meta: dict[str, Any] | None = None
        try:
            if self._models_cache is None or self._find_raw_model(model) is None:
                await self._fetch_models_raw()
            raw_meta = self._find_raw_model(model)
        except ProviderError as exc:
            caps = unknown_capabilities(f"Could not fetch model metadata: {exc.message}")
        if caps is None:
            if raw_meta is None:
                caps = unknown_capabilities(f"Model {model!r} was not found in the provider's model list.")
            else:
                caps = self._caps_from_metadata(raw_meta, model)
        # Manual override only applies when auto-detection did not find support.
        if (caps is None or not caps.supported) and self.config.manual_reasoning_levels:
            manual = manual_capabilities(
                self.config.manual_reasoning_levels,
                self.config.manual_reasoning_parameter or "reasoning_effort",
            )
            if manual.supported:
                caps = manual
        if caps is None:
            caps = unknown_capabilities()
        self._caps_cache[cache_key] = caps
        return caps

    def _caps_from_metadata(self, meta: dict[str, Any], model: str) -> ReasoningCapabilities:
        # Token-Harbor-style explicit reasoning block.
        caps = parse_provider_reasoning_block(meta)
        if caps is not None:
            return caps
        params = meta.get("supported_parameters")
        if isinstance(params, list):
            parsed = parse_supported_parameters(params, provider=self.kind)
            if parsed is not None:
                return parsed
        # OpenRouter / generic heuristics: only if metadata advertises something.
        if isinstance(meta.get("reasoning"), bool):
            return ReasoningCapabilities(
                supported=bool(meta.get("reasoning")),
                levels=["low", "medium", "high"] if meta.get("reasoning") else [],
                source="provider-metadata",
                parameter="reasoning" if meta.get("reasoning") else None,
                note="Provider metadata indicates reasoning support but not effort levels.",
            )
        return unknown_capabilities(
            f"No reasoning-effort metadata is exposed for {model!r}; only Auto is available."
        )

    def _reasoning_payload(self, effort: str, caps: ReasoningCapabilities) -> dict[str, Any]:
        if effort in ("auto", "", None):
            return {}
        level = normalize_level(effort)
        if level is None:
            raise ProviderError(f"Invalid reasoning effort {effort!r}", category="bad_request", retryable=False)
        if not caps.supported or level not in (caps.levels or []):
            raise ProviderError(
                f"Reasoning effort {effort!r} is not supported by this model; refusing to send it.",
                category="bad_request",
                retryable=False,
            )
        parameter = caps.parameter or "reasoning_effort"
        if parameter == "reasoning":
            return {"reasoning": {"effort": level}}
        return {"reasoning_effort": level}

    # --------------------------------------------------------------- generate
    async def generate(self, req: GenerationRequest) -> GenerationResult:
        t0 = time.perf_counter()
        try:
            caps = await self.detect_capabilities(req.model)
        except ProviderError:
            caps = unknown_capabilities()
        # Validate effort choice before doing network work.
        try:
            choice = validate_effort_choice(req.reasoning_effort, caps)
        except ValueError as exc:
            raise ProviderError(str(exc), category="bad_request", retryable=False)
        reasoning_fields = self._reasoning_payload(choice, caps)

        stream_enabled = self.config.stream if req.stream is None else bool(req.stream)
        stream = bool(stream_enabled) and not req.extra.get("no_stream")

        async def attempt(
            client: httpx.AsyncClient, attempt_no: int, telemetry: dict[str, Any]
        ) -> GenerationResult:
            return await self._generate_inner(client, req, reasoning_fields, stream, t0, telemetry)

        return await self._run_with_transient_retries(req, attempt, t0=t0)

    def _build_payload(
        self,
        req: GenerationRequest,
        reasoning_fields: dict[str, Any],
        stream: bool,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "model": req.model,
            "messages": [
                {"role": "system", "content": req.system_prompt},
                {"role": "user", "content": req.user_prompt},
            ],
            "stream": stream,
        }
        # Respect the provider's advertised supported_parameters.
        meta = self._find_raw_model(req.model) or {}
        params = meta.get("supported_parameters")
        allowed: set[str] | None = set(str(p) for p in params) if isinstance(params, list) else None

        def allowed_param(name: str) -> bool:
            return allowed is None or name in allowed

        if req.temperature is not None and allowed_param("temperature"):
            payload["temperature"] = float(req.temperature)
        if req.max_tokens is not None:
            if allowed_param("max_tokens"):
                payload["max_tokens"] = int(req.max_tokens)
            elif allowed_param("max_completion_tokens"):
                payload["max_completion_tokens"] = int(req.max_tokens)
        payload.update(reasoning_fields)
        return payload

    async def _generate_inner(
        self,
        client: httpx.AsyncClient,
        req: GenerationRequest,
        reasoning_fields: dict[str, Any],
        stream: bool,
        t0: float,
        telemetry: dict[str, Any],
    ) -> GenerationResult:
        if not self.base_url:
            raise ProviderError("Base URL is not configured for this provider.", category="config", retryable=False)
        url = f"{self.base_url}/chat/completions"
        payload = self._build_payload(req, reasoning_fields, stream)
        headers = {"Content-Type": "application/json", **self._auth_headers()}
        if stream:
            try:
                return await self._generate_stream(client, url, payload, headers, req, t0, telemetry)
            except ProviderError as exc:
                # Some OpenAI-compatible servers reject stream=true; retry once
                # as a normal completion only for that explicit rejection.
                if (
                    exc.category == "bad_request"
                    and "stream" in exc.message.lower()
                    and not req.extra.get("no_stream")
                ):
                    payload["stream"] = False
                    return await self._generate_nonstream(client, url, payload, headers, req, t0, telemetry)
                raise
        return await self._generate_nonstream(client, url, payload, headers, req, t0, telemetry)

    async def _generate_nonstream(
        self,
        client: httpx.AsyncClient,
        url: str,
        payload: dict[str, Any],
        headers: dict[str, str],
        req: GenerationRequest,
        t0: float,
        telemetry: dict[str, Any],
    ) -> GenerationResult:
        timeout = req.timeout
        if timeout is None:
            timeout = self.config.first_token_timeout + self.config.idle_timeout
        try:
            resp = await asyncio.wait_for(
                client.post(url, json=payload, headers=headers),
                timeout=max(0.05, float(timeout)),
            )
        except asyncio.TimeoutError:
            raise ProviderError("Timed out waiting for the model response", category="timeout", retryable=True)
        except Exception as exc:  # noqa: BLE001
            raise wrap_transport_error(exc)
        telemetry["http_status"] = resp.status_code
        if resp.status_code >= 400:
            raise error_from_status(resp.status_code, resp.text[:2000], resp.headers)
        try:
            data = resp.json()
        except (ValueError, json.JSONDecodeError):
            raise ProviderError(
                "Provider returned a non-JSON completion response",
                category="bad_response",
                retryable=False,
            )
        err = api_error_from_body(data, http_status=resp.status_code, headers=resp.headers, default_retryable=True)
        if err is not None:
            raise err
        choices = data.get("choices") if isinstance(data, dict) else None
        if not isinstance(choices, list) or not choices:
            raise ProviderError(
                "Provider response contained no choices in response",
                category="empty_response",
                retryable=True,
            )
        choice = choices[0] if isinstance(choices[0], dict) else {}
        finish = choice.get("finish_reason")
        if finish == "error":
            raise ProviderError(
                "Provider ended the completion with finish_reason='error'",
                category="stream_error",
                retryable=True,
                status_code=resp.status_code,
            )
        message = choice.get("message") if isinstance(choice.get("message"), dict) else {}
        text = _content_to_text(message.get("content"))
        reasoning_text = _content_to_text(
            message.get("reasoning_content") or message.get("reasoning") or message.get("thinking")
        )
        if reasoning_text:
            req.emit_stream("reasoning", reasoning_text, nonstream=True)
        if text:
            req.emit_stream("content", text, nonstream=True)
        usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
        latency = (time.perf_counter() - t0) * 1000.0
        if not text:
            raise ProviderError(
                f"Model returned an empty response (finish_reason={finish!r})",
                category="empty_response",
                retryable=True,
            )
        return GenerationResult(
            text=text,
            finish_reason=finish if isinstance(finish, str) else None,
            prompt_tokens=_int_or_none(usage.get("prompt_tokens")),
            completion_tokens=_int_or_none(usage.get("completion_tokens")),
            latency_ms=latency,
            ttft_ms=latency,
            model=data.get("model") if isinstance(data.get("model"), str) else None,
            raw_usage=usage or None,
            reasoning_text=reasoning_text,
            streamed=False,
        )

    async def _generate_stream(
        self,
        client: httpx.AsyncClient,
        url: str,
        payload: dict[str, Any],
        headers: dict[str, str],
        req: GenerationRequest,
        t0: float,
        telemetry: dict[str, Any],
    ) -> GenerationResult:
        request = client.build_request("POST", url, json=payload, headers=headers)
        try:
            resp = await asyncio.wait_for(client.send(request, stream=True), timeout=self.config.header_timeout)
        except asyncio.TimeoutError:
            raise ProviderError(
                f"Timed out waiting for response headers after {self.config.header_timeout:.0f}s",
                category="timeout",
                retryable=True,
            )
        except Exception as exc:  # noqa: BLE001
            raise wrap_transport_error(exc)

        loop = time.monotonic
        started = loop()
        got_progress = False
        last_progress = started
        last_activity = started
        ttft_ms: float | None = None
        content_parts: list[str] = []
        reasoning_parts: list[str] = []
        finish_reason: str | None = None
        prompt_tokens: int | None = None
        completion_tokens: int | None = None
        model_name: str | None = None
        chunks = 0
        raw_usage: dict[str, Any] | None = None
        raw_json_parts: list[str] = []

        def note_progress(is_content: bool) -> None:
            nonlocal got_progress, last_progress, last_activity, ttft_ms
            if not got_progress:
                got_progress = True
                ttft_ms = (time.perf_counter() - t0) * 1000.0
            last_progress = loop()
            last_activity = last_progress

        try:
            telemetry["http_status"] = resp.status_code
            if resp.status_code >= 400:
                body_bytes = await resp.aread()
                body = body_bytes[:2000].decode("utf-8", errors="replace")
                raise error_from_status(resp.status_code, body, resp.headers)
            lines = resp.aiter_lines()
            saw_sse = False
            early_stop = False
            while not early_stop:
                now = loop()
                # Keep-alive comment lines count as liveness by refreshing
                # ``last_activity``; the watchdog only fires after real silence.
                if not got_progress:
                    remaining_wait = self.config.first_token_timeout - (now - last_activity)
                else:
                    remaining_wait = self.config.idle_timeout - (now - last_activity)
                if remaining_wait <= 0:
                    raise ProviderError(
                        "Model stopped producing output (watchdog timeout)"
                        if got_progress
                        else f"No model output received within {self.config.first_token_timeout:.0f}s",
                        category="timeout",
                        retryable=True,
                    )
                try:
                    line = await asyncio.wait_for(anext(lines), timeout=remaining_wait)
                except StopAsyncIteration:
                    break
                except asyncio.TimeoutError:
                    raise ProviderError(
                        "Model stalled: no progress before watchdog timeout",
                        category="timeout",
                        retryable=True,
                    )
                if line is None:
                    continue
                stripped = line.strip()
                if not stripped:
                    continue
                # Any real line (including `: OPENROUTER PROCESSING` keepalives)
                # proves the connection is alive.
                last_activity = loop()
                if stripped.startswith("data:"):
                    saw_sse = True
                    data_str = stripped[5:].strip()
                    if data_str == "[DONE]":
                        break
                    if not data_str:
                        continue
                    try:
                        obj = json.loads(data_str)
                    except (ValueError, json.JSONDecodeError):
                        # Malformed SSE event — ignore it, keep reading.
                        continue
                    if not isinstance(obj, dict):
                        continue
                    telemetry["chunks"] = int(telemetry.get("chunks") or 0) + 1
                    # 200-with-error-body delivered as an SSE chunk is a
                    # retryable API error, never a successful completion.
                    err = api_error_from_body(
                        obj,
                        http_status=resp.status_code,
                        headers=resp.headers,
                        default_retryable=True,
                    )
                    if err is not None:
                        raise err
                    if isinstance(obj.get("model"), str):
                        model_name = obj["model"]
                    usage = obj.get("usage")
                    if isinstance(usage, dict):
                        raw_usage = usage
                        prompt_tokens = _int_or_none(usage.get("prompt_tokens")) or prompt_tokens
                        completion_tokens = _int_or_none(usage.get("completion_tokens")) or completion_tokens
                    choices = obj.get("choices")
                    if not isinstance(choices, list) or not choices:
                        continue
                    choice = choices[0] if isinstance(choices[0], dict) else {}
                    fr = choice.get("finish_reason")
                    if fr == "error":
                        raise ProviderError(
                            "Provider stream ended with finish_reason='error'",
                            category="stream_error",
                            retryable=True,
                            status_code=resp.status_code,
                        )
                    delta = choice.get("delta")
                    if not isinstance(delta, dict):
                        delta = choice.get("message") if isinstance(choice.get("message"), dict) else {}
                    content_piece = _content_to_text(delta.get("content"))
                    reasoning_piece = (
                        delta.get("reasoning_content")
                        or delta.get("reasoning")
                        or delta.get("thinking")
                    )
                    if isinstance(reasoning_piece, str) and reasoning_piece:
                        # Provider-exposed reasoning progress counts as liveness
                        # and is forwarded as real observed output (never invented).
                        reasoning_parts.append(reasoning_piece)
                        note_progress(False)
                        req.emit_stream("reasoning", reasoning_piece)
                    if content_piece:
                        content_parts.append(content_piece)
                        chunks += 1
                        note_progress(True)
                        if req.emit_stream("content", content_piece):
                            early_stop = True
                            break
                    if isinstance(fr, str) and fr:
                        finish_reason = fr
                        note_progress(False)
                elif stripped.startswith(":") or stripped.startswith("event:") or stripped.startswith("id:"):
                    # SSE comment/keepalive — already refreshed last_activity.
                    continue
                elif stripped.startswith("{"):
                    raw_json_parts.append(line)
                    saw_sse = False
                else:
                    continue
            if not saw_sse and raw_json_parts and not content_parts:
                # Server ignored stream=true and returned one JSON document.
                try:
                    data = json.loads("\n".join(raw_json_parts))
                except (ValueError, json.JSONDecodeError):
                    raise ProviderError("Malformed JSON completion response", category="bad_response", retryable=False)
                err = api_error_from_body(
                    data,
                    http_status=resp.status_code,
                    headers=resp.headers,
                    default_retryable=True,
                )
                if err is not None:
                    raise err
                choices = data.get("choices") if isinstance(data, dict) else None
                if not isinstance(choices, list) or not choices:
                    raise ProviderError(
                        "Provider response contained no choices in response",
                        category="empty_response",
                        retryable=True,
                    )
                if isinstance(choices, list) and choices and isinstance(choices[0], dict):
                    if choices[0].get("finish_reason") == "error":
                        raise ProviderError(
                            "Provider ended the completion with finish_reason='error'",
                            category="stream_error",
                            retryable=True,
                            status_code=resp.status_code,
                        )
                    message = choices[0].get("message") if isinstance(choices[0].get("message"), dict) else {}
                    text = _content_to_text(message.get("content"))
                    reasoning_text = _content_to_text(
                        message.get("reasoning_content") or message.get("reasoning") or message.get("thinking")
                    )
                    if not text:
                        raise ProviderError("Model returned an empty response", category="empty_response", retryable=True)
                    if reasoning_text:
                        req.emit_stream("reasoning", reasoning_text, nonstream=True)
                    req.emit_stream("content", text, nonstream=True)
                    latency = (time.perf_counter() - t0) * 1000.0
                    usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
                    return GenerationResult(
                        text=text,
                        finish_reason=choices[0].get("finish_reason"),
                        prompt_tokens=_int_or_none(usage.get("prompt_tokens")),
                        completion_tokens=_int_or_none(usage.get("completion_tokens")),
                        latency_ms=latency,
                        ttft_ms=latency,
                        model=data.get("model") if isinstance(data.get("model"), str) else None,
                        raw_usage=usage or None,
                        reasoning_text=reasoning_text,
                        streamed=False,
                    )
        except asyncio.CancelledError:
            raise
        except ProviderError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise wrap_transport_error(exc)
        finally:
            try:
                await resp.aclose()
            except Exception:  # noqa: BLE001 - best-effort close
                pass

        text = "".join(content_parts)
        latency = (time.perf_counter() - t0) * 1000.0
        if finish_reason == "error":
            raise ProviderError(
                "Provider stream ended with finish_reason='error'",
                category="stream_error",
                retryable=True,
            )
        if not text.strip():
            raise ProviderError(
                f"Model returned an empty response (finish_reason={finish_reason!r})",
                category="empty_response",
                retryable=True,
            )
        return GenerationResult(
            text=text,
            finish_reason=finish_reason,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            latency_ms=latency,
            ttft_ms=ttft_ms,
            model=model_name,
            chunks=chunks,
            raw_usage=raw_usage,
            reasoning_text="".join(reasoning_parts),
            streamed=True,
        )

    # ----------------------------------------------------------- connection
    async def test_connection(
        self,
        *,
        verify_inference: bool = False,
        inference_stream: bool = True,
        inference_timeout: float = 30.0,
    ) -> ConnectionResult:
        t0 = time.perf_counter()
        verified: list[str] = []
        details: dict[str, Any] = {
            "provider": self.kind,
            "base_url": self.base_url or "(not configured)",
            "idle_connection_eviction_seconds": 30.0,
        }
        if not self.base_url:
            checks = make_connection_checks(endpoint="failed", details={"endpoint": "Base URL is not configured"})
            statuses, conn_health, inf_health = self._finish_connection_result(
                checks=checks, connection_ok=False, unavailable=True
            )
            return ConnectionResult(
                ok=False,
                message="Base URL is required for this provider.",
                verified_layers=[],
                details=details,
                connection_ok=False,
                statuses=statuses,
                checks=checks,
                connection_health=conn_health,
                inference_health=inf_health,
            )
        try:
            models = await self.list_models()
            latency = (time.perf_counter() - t0) * 1000.0
            verified.append("endpoint reachable")
            verified.append("model list retrieved")
            auth_status = "verified" if self.config.api_key else "verified"
            auth_detail = "Bearer API key accepted" if self.config.api_key else "No API key required or sent"
            if self.config.api_key:
                verified.append("authentication header sent")
            # Extra auth verification for OpenRouter (has a /key endpoint).
            if self.kind == "openrouter" and self.config.api_key:
                ok_key, key_msg = await self._verify_openrouter_key()
                if not ok_key:
                    checks = make_connection_checks(
                        endpoint="verified",
                        auth="failed",
                        model="not_tested",
                        details={"auth": key_msg, "endpoint": self.base_url},
                    )
                    statuses, conn_health, inf_health = self._finish_connection_result(
                        checks=checks, connection_ok=False, unavailable=True
                    )
                    return ConnectionResult(
                        ok=False,
                        message=key_msg,
                        latency_ms=latency,
                        models=models,
                        verified_layers=verified,
                        details={**details, "error_category": "auth"},
                        connection_ok=False,
                        statuses=statuses,
                        checks=checks,
                        connection_health=conn_health,
                        inference_health=inf_health,
                    )
                verified.append("API key verified")
                details["openrouter_key_verified"] = True
            model_ids = [m.id for m in models]
            model_found: bool | None = None
            if self.config.model:
                model_found = self.config.model in model_ids
                if model_found:
                    verified.append("selected model present")
                else:
                    checks = make_connection_checks(
                        endpoint="verified",
                        auth=auth_status,
                        model="failed",
                        details={
                            "endpoint": self.base_url,
                            "auth": auth_detail,
                            "model": f"{self.config.model!r} not in model list ({len(models)} available)",
                        },
                    )
                    statuses, conn_health, inf_health = self._finish_connection_result(
                        checks=checks, connection_ok=False, unavailable=False
                    )
                    return ConnectionResult(
                        ok=False,
                        message=(
                            f"Connected to {self.base_url}, but model {self.config.model!r} is not in the "
                            f"provider's model list ({len(models)} models available)."
                        ),
                        latency_ms=latency,
                        models=models,
                        model_found=False,
                        verified_layers=verified,
                        details=details,
                        connection_ok=True,
                        statuses=statuses,
                        checks=checks,
                        connection_health=conn_health,
                        inference_health=inf_health,
                    )
            caps = await self.detect_capabilities(self.config.model) if self.config.model else None
            msg = f"Connected to {self.base_url}: {len(models)} model(s) available"
            if self.config.model:
                msg += f", selected model {self.config.model!r} found"
            msg += ". Connection verified (reachability/auth/model list); inference not tested."
            if not self.config.api_key and self.kind in ("tokenharbor", "openrouter"):
                msg += " No API key configured — inference will likely fail."
                auth_status = "failed" if not self.config.api_key else auth_status
                auth_detail = "No API key configured for this hosted provider"
            checks = make_connection_checks(
                endpoint="verified",
                auth=auth_status,
                model="verified",
                details={"endpoint": self.base_url, "auth": auth_detail, "model": self.config.model or f"{len(models)} available"},
            )
            inference: dict[str, Any] | None = None
            connection_ok = True
            overall_ok = True
            if verify_inference:
                inference = await self._run_inference_probe(
                    model=self.config.model or (models[0].id if models else ""),
                    stream=inference_stream,
                    timeout=inference_timeout,
                )
                if inference.get("ok"):
                    verified.append("inference verified")
                    if inference.get("streaming"):
                        verified.append("streaming verified")
                else:
                    verified.append("inference failed")
                    overall_ok = False
                    msg = (
                        f"Connection verified to {self.base_url}, but the real inference test failed: "
                        f"{inference.get('error') or 'unknown error'}"
                    )
                    details["inference_error"] = inference.get("error")
            statuses, conn_health, inf_health = self._finish_connection_result(
                checks=checks,
                connection_ok=connection_ok,
                unavailable=False,
                inference=inference,
            )
            details.update({
                "connection_health": conn_health,
                "inference_health": inf_health,
                "checks": checks,
                "statuses": statuses,
            })
            return ConnectionResult(
                ok=overall_ok,
                message=msg,
                latency_ms=latency,
                models=models,
                capabilities=caps,
                model_found=model_found,
                verified_layers=verified,
                details=details,
                connection_ok=connection_ok,
                statuses=statuses,
                checks=checks,
                connection_health=conn_health,
                inference_health=inf_health,
            )
        except ProviderError as exc:
            latency = (time.perf_counter() - t0) * 1000.0
            endpoint_status = "failed" if exc.category in ("connection", "config", "timeout") and not self._models_cache else "verified"
            if exc.category not in ("connection", "config"):
                verified.append("endpoint reachable")
                endpoint_status = "verified"
            auth_status = "failed" if exc.category == "auth" else ("not_tested" if endpoint_status == "failed" else "verified")
            model_status = "failed" if exc.category in ("not_found", "bad_request") else ("not_tested" if endpoint_status == "failed" else "verified")
            checks = make_connection_checks(
                endpoint=endpoint_status,
                auth=auth_status,
                model=model_status,
                details={
                    "endpoint": self.base_url,
                    "auth": exc.message if auth_status == "failed" else "",
                    "model": exc.message if model_status == "failed" else "",
                },
            )
            unavailable = endpoint_status == "failed" or exc.category == "auth"
            if exc.category not in ("connection", "config", "auth") and exc.retryable:
                unavailable = False
            statuses, conn_health, inf_health = self._finish_connection_result(
                checks=checks,
                connection_ok=False,
                unavailable=unavailable,
            )
            return ConnectionResult(
                ok=False,
                message=exc.message,
                latency_ms=latency,
                models=[],
                verified_layers=verified,
                details={
                    **details,
                    "error_category": exc.category,
                    "status_code": exc.status_code,
                    "checks": checks,
                    "statuses": statuses,
                    "connection_health": conn_health,
                    "inference_health": inf_health,
                },
                connection_ok=False,
                statuses=statuses,
                checks=checks,
                connection_health=conn_health,
                inference_health=inf_health,
            )

    async def _verify_openrouter_key(self) -> tuple[bool, str]:
        url = f"{self.base_url}/key"
        client = self._make_isolated_client()
        try:
            resp = await asyncio.wait_for(
                client.get(url, headers=self._auth_headers()),
                timeout=self.config.header_timeout,
            )
        except Exception as exc:  # noqa: BLE001
            err = wrap_transport_error(exc)
            return False, f"Could not verify OpenRouter API key: {err.message}"
        finally:
            await self._close_client(client)
        if resp.status_code == 200:
            return True, ""
        err = error_from_status(resp.status_code, resp.text[:1000], resp.headers)
        return False, f"OpenRouter API key rejected: {err.message}"


def _content_to_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict):
                txt = item.get("text")
                if isinstance(txt, str):
                    parts.append(txt)
        return "".join(parts)
    return ""


def _int_or_none(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value)
    return None
