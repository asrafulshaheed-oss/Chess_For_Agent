"""Ollama native adapter (local inference server).

Uses ``/api/tags`` for discovery, ``/api/show`` for capability detection
(``thinking`` capability and chat template tiers) and ``/api/chat`` with
NDJSON streaming for generation.  Reasoning effort maps to Ollama's ``think``
parameter (false / "low" / "medium" / "high").  Uses per-call isolated HTTP
clients and whole-request transient retries (bugs22 Part A).
"""
from __future__ import annotations

import asyncio
import json
import time
from typing import Any
from urllib.parse import urlsplit

from ..reasoning import (
    ReasoningCapabilities,
    manual_capabilities,
    normalize_level,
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
from .colab import levels_from_template, off_in_template

_OLLAMA_LEVELS = ["low", "medium", "high"]


class OllamaProvider(BaseProvider):
    kind = "ollama"

    def __init__(self, config: ProviderConfig) -> None:
        super().__init__(config)
        self._caps_cache: dict[str, ReasoningCapabilities] = {}
        self._show_cache: dict[str, dict[str, Any]] = {}

    @property
    def root_url(self) -> str:
        url = (self.config.base_url or "http://localhost:11434").strip().rstrip("/")
        if not url:
            url = "http://localhost:11434"
        parts = urlsplit(url)
        if parts.path.endswith("/v1"):
            url = url[: -len("/v1")]
        elif parts.path in ("", "/"):
            pass
        return url.rstrip("/")

    def _headers(self) -> dict[str, str]:
        h = {"Accept": "application/json"}
        if self.config.api_key:
            h["Authorization"] = f"Bearer {self.config.api_key}"
        return h

    # ---------------------------------------------------------------- models
    async def list_models(self) -> list[ModelInfo]:
        url = f"{self.root_url}/api/tags"
        client = self._make_isolated_client()
        try:
            resp = await asyncio.wait_for(
                client.get(url, headers=self._headers()),
                timeout=self.config.header_timeout,
            )
        except asyncio.TimeoutError:
            raise ProviderError(f"Timed out waiting for Ollama at {self.root_url}", category="timeout", retryable=True)
        except Exception as exc:  # noqa: BLE001
            raise wrap_transport_error(exc)
        finally:
            await self._close_client(client)
        if resp.status_code >= 400:
            raise error_from_status(resp.status_code, resp.text[:2000], resp.headers)
        try:
            data = resp.json()
        except (ValueError, json.JSONDecodeError):
            raise ProviderError("Ollama returned non-JSON from /api/tags", category="bad_response", retryable=False)
        err = api_error_from_body(data, http_status=resp.status_code, headers=resp.headers)
        if err is not None:
            raise err
        raw_models = data.get("models") if isinstance(data, dict) else None
        if not isinstance(raw_models, list):
            raise ProviderError("Unexpected /api/tags response from Ollama", category="bad_response", retryable=False)
        models: list[ModelInfo] = []
        for raw in raw_models:
            if not isinstance(raw, dict):
                continue
            name = raw.get("name") or raw.get("model")
            if not isinstance(name, str) or not name:
                continue
            ctx = None
            details = raw.get("details") if isinstance(raw.get("details"), dict) else {}
            for key in ("context_length", "num_ctx"):
                v = details.get(key)
                if isinstance(v, (int, float)) and v > 0:
                    ctx = int(v)
            models.append(ModelInfo(id=name, name=name, context_window=ctx, raw=raw))
        return models

    async def _show(self, model: str) -> dict[str, Any]:
        if model in self._show_cache:
            return self._show_cache[model]
        url = f"{self.root_url}/api/show"
        client = self._make_isolated_client()
        try:
            resp = await asyncio.wait_for(
                client.post(url, json={"model": model}, headers=self._headers()),
                timeout=self.config.header_timeout,
            )
        except asyncio.TimeoutError:
            raise ProviderError(f"Timed out waiting for Ollama /api/show for {model}", category="timeout", retryable=True)
        except Exception as exc:  # noqa: BLE001
            raise wrap_transport_error(exc)
        finally:
            await self._close_client(client)
        if resp.status_code >= 400:
            raise error_from_status(resp.status_code, resp.text[:2000], resp.headers)
        try:
            data = resp.json()
        except (ValueError, json.JSONDecodeError):
            raise ProviderError("Ollama returned non-JSON from /api/show", category="bad_response", retryable=False)
        err = api_error_from_body(data, http_status=resp.status_code, headers=resp.headers)
        if err is not None:
            raise err
        if not isinstance(data, dict):
            data = {}
        self._show_cache[model] = data
        return data

    async def detect_capabilities(self, model: str) -> ReasoningCapabilities:
        cache_key = f"{self.root_url}|{model}|{self.config.manual_reasoning_levels}"
        if cache_key in self._caps_cache:
            return self._caps_cache[cache_key]
        caps: ReasoningCapabilities | None = None
        try:
            info = await self._show(model)
            caps_list = info.get("capabilities")
            has_thinking = isinstance(caps_list, list) and any(str(c).lower() == "thinking" for c in caps_list)
            template = info.get("template") if isinstance(info.get("template"), str) else ""
            scanned = levels_from_template(template) if template else []
            levels: list[str] = []
            if has_thinking or scanned:
                base_levels = [lv for lv in scanned if lv in _OLLAMA_LEVELS] or list(_OLLAMA_LEVELS)
                levels = ["off"] + base_levels
                caps = ReasoningCapabilities(
                    supported=True,
                    levels=levels,
                    default="medium" if "medium" in base_levels else base_levels[-1],
                    source="ollama-capabilities",
                    parameter="think",
                    note=(
                        "Detected from Ollama /api/show (thinking capability / chat template). "
                        "'off' maps to think=false; low/medium/high map to think=<level>."
                    ),
                    detected=True,
                    can_disable=True,
                )
            else:
                caps = ReasoningCapabilities(
                    supported=False,
                    levels=[],
                    default=None,
                    source="ollama-capabilities",
                    parameter=None,
                    note="Ollama /api/show reports no 'thinking' capability for this model.",
                    detected=True,
                )
        except ProviderError as exc:
            caps = unknown_capabilities(f"Could not inspect Ollama model: {exc.message}")
        if (caps is None or not caps.supported) and self.config.manual_reasoning_levels:
            manual = manual_capabilities(
                [lv for lv in (self.config.manual_reasoning_levels or []) if lv in _OLLAMA_LEVELS or lv == "off"],
                "think",
            )
            if manual.supported:
                manual.parameter = "think"
                caps = manual
        if caps is None:
            caps = unknown_capabilities()
        self._caps_cache[cache_key] = caps
        return caps

    # --------------------------------------------------------------- generate
    async def generate(self, req: GenerationRequest) -> GenerationResult:
        t0 = time.perf_counter()
        model = req.model or self.config.model
        if not model:
            raise ProviderError("No Ollama model selected.", category="config", retryable=False)
        caps = await self.detect_capabilities(model)
        try:
            choice = validate_effort_choice(req.reasoning_effort, caps)
        except ValueError as exc:
            raise ProviderError(str(exc), category="bad_request", retryable=False)
        payload: dict[str, Any] = {
            "model": model,
            "messages": [
                {"role": "system", "content": req.system_prompt},
                {"role": "user", "content": req.user_prompt},
            ],
            "stream": bool(self.config.stream if req.stream is None else req.stream)
            and not req.extra.get("no_stream"),
        }
        if choice != "auto":
            if choice == "off":
                payload["think"] = False
            elif choice in _OLLAMA_LEVELS:
                payload["think"] = choice
            else:
                raise ProviderError(
                    f"Ollama does not support think={choice!r}; choose low/medium/high/off.",
                    category="bad_request",
                    retryable=False,
                )
        options: dict[str, Any] = {}
        if req.temperature is not None:
            options["temperature"] = float(req.temperature)
        if req.max_tokens is not None:
            options["num_predict"] = int(req.max_tokens)
        if options:
            payload["options"] = options

        async def attempt(
            client: Any, attempt_no: int, telemetry: dict[str, Any]
        ) -> GenerationResult:
            return await self._generate_attempt(client, req, payload, t0, telemetry)

        return await self._run_with_transient_retries(req, attempt, t0=t0)

    async def _generate_attempt(
        self,
        client: Any,
        req: GenerationRequest,
        payload: dict[str, Any],
        t0: float,
        telemetry: dict[str, Any],
    ) -> GenerationResult:
        url = f"{self.root_url}/api/chat"
        headers = {"Content-Type": "application/json", **self._headers()}
        if not payload.get("stream"):
            return await self._generate_nonstream(client, url, payload, headers, t0, req, telemetry)
        request = client.build_request("POST", url, json=payload, headers=headers)
        try:
            resp = await asyncio.wait_for(client.send(request, stream=True), timeout=self.config.header_timeout)
        except asyncio.TimeoutError:
            raise ProviderError("Timed out waiting for Ollama response headers", category="timeout", retryable=True)
        except Exception as exc:  # noqa: BLE001
            raise wrap_transport_error(exc)

        loop = time.monotonic
        started = loop()
        got_progress = False
        last_progress = started
        last_activity = started
        ttft_ms: float | None = None
        parts: list[str] = []
        reasoning_parts: list[str] = []
        finish_reason: str | None = None
        prompt_tokens: int | None = None
        completion_tokens: int | None = None
        model_name: str | None = None
        chunks = 0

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
                body = (await resp.aread())[:2000].decode("utf-8", errors="replace")
                raise error_from_status(resp.status_code, body, resp.headers)
            lines = resp.aiter_lines()
            early_stop = False
            while not early_stop:
                now = loop()
                if not got_progress:
                    remaining_wait = self.config.first_token_timeout - (now - last_activity)
                else:
                    remaining_wait = self.config.idle_timeout - (now - last_activity)
                if remaining_wait <= 0:
                    raise ProviderError(
                        "Ollama stopped producing output (watchdog timeout)"
                        if got_progress
                        else f"No Ollama output received within {self.config.first_token_timeout:.0f}s",
                        category="timeout",
                        retryable=True,
                    )
                try:
                    line = await asyncio.wait_for(anext(lines), timeout=remaining_wait)
                except StopAsyncIteration:
                    break
                except asyncio.TimeoutError:
                    raise ProviderError("Ollama stalled before watchdog timeout", category="timeout", retryable=True)
                stripped = (line or "").strip()
                if not stripped:
                    continue
                last_activity = loop()
                try:
                    obj = json.loads(stripped)
                except (ValueError, json.JSONDecodeError):
                    continue
                if not isinstance(obj, dict):
                    continue
                telemetry["chunks"] = int(telemetry.get("chunks") or 0) + 1
                if obj.get("error"):
                    err_obj = dict(obj)
                    err = api_error_from_body(
                        err_obj,
                        http_status=resp.status_code,
                        headers=resp.headers,
                        default_retryable=True,
                    )
                    if err is not None:
                        raise err
                    raise ProviderError(str(obj["error"]), category="provider_error", retryable=True)
                if isinstance(obj.get("model"), str):
                    model_name = obj["model"]
                msg = obj.get("message") if isinstance(obj.get("message"), dict) else {}
                content = msg.get("content")
                thinking = msg.get("thinking")
                if isinstance(thinking, str) and thinking:
                    reasoning_parts.append(thinking)
                    note_progress(False)
                    req.emit_stream("reasoning", thinking)
                if isinstance(content, str) and content:
                    parts.append(content)
                    chunks += 1
                    note_progress(True)
                    if req.emit_stream("content", content):
                        finish_reason = finish_reason or "early_move"
                        early_stop = True
                        break
                if obj.get("done"):
                    finish_reason = obj.get("done_reason") if isinstance(obj.get("done_reason"), str) else "stop"
                    if finish_reason == "error":
                        raise ProviderError(
                            "Ollama ended the stream with done_reason='error'",
                            category="stream_error",
                            retryable=True,
                            status_code=resp.status_code,
                        )
                    prompt_tokens = _int_or_none(obj.get("prompt_eval_count"))
                    completion_tokens = _int_or_none(obj.get("eval_count"))
                    break
        except asyncio.CancelledError:
            raise
        except ProviderError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise wrap_transport_error(exc)
        finally:
            try:
                await resp.aclose()
            except Exception:  # noqa: BLE001
                pass

        text = "".join(parts)
        latency = (time.perf_counter() - t0) * 1000.0
        if not text.strip():
            raise ProviderError(
                f"Ollama returned an empty response (done_reason={finish_reason!r})",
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
            reasoning_text="".join(reasoning_parts),
            streamed=True,
        )

    async def _generate_nonstream(
        self,
        client: Any,
        url: str,
        payload: dict[str, Any],
        headers: dict[str, str],
        t0: float,
        req: GenerationRequest,
        telemetry: dict[str, Any],
    ) -> GenerationResult:
        payload = {**payload, "stream": False}
        timeout = req.timeout
        if timeout is None:
            timeout = self.config.first_token_timeout + self.config.idle_timeout
        try:
            resp = await asyncio.wait_for(
                client.post(url, json=payload, headers=headers),
                timeout=max(0.05, float(timeout)),
            )
        except asyncio.TimeoutError:
            raise ProviderError("Timed out waiting for Ollama response", category="timeout", retryable=True)
        except Exception as exc:  # noqa: BLE001
            raise wrap_transport_error(exc)
        telemetry["http_status"] = resp.status_code
        if resp.status_code >= 400:
            raise error_from_status(resp.status_code, resp.text[:2000], resp.headers)
        try:
            data = resp.json()
        except (ValueError, json.JSONDecodeError):
            raise ProviderError("Ollama returned a non-JSON response", category="bad_response", retryable=False)
        err = api_error_from_body(data, http_status=resp.status_code, headers=resp.headers)
        if err is not None:
            raise err
        if isinstance(data, dict) and data.get("error"):
            raise ProviderError(str(data["error"]), category="provider_error", retryable=True)
        msg = data.get("message") if isinstance(data, dict) and isinstance(data.get("message"), dict) else {}
        text = msg.get("content") if isinstance(msg.get("content"), str) else ""
        reasoning_text = msg.get("thinking") if isinstance(msg.get("thinking"), str) else ""
        if not text.strip():
            raise ProviderError("Ollama returned an empty response", category="empty_response", retryable=True)
        if reasoning_text:
            req.emit_stream("reasoning", reasoning_text, nonstream=True)
        req.emit_stream("content", text, nonstream=True)
        latency = (time.perf_counter() - t0) * 1000.0
        return GenerationResult(
            text=text,
            finish_reason=data.get("done_reason") if isinstance(data.get("done_reason"), str) else "stop",
            prompt_tokens=_int_or_none(data.get("prompt_eval_count")),
            completion_tokens=_int_or_none(data.get("eval_count")),
            latency_ms=latency,
            ttft_ms=latency,
            model=data.get("model") if isinstance(data.get("model"), str) else None,
            reasoning_text=reasoning_text,
            streamed=False,
        )

    # ------------------------------------------------------------- connection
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
            "provider": "ollama",
            "base_url": self.root_url,
            "idle_connection_eviction_seconds": 30.0,
        }
        try:
            models = await self.list_models()
            latency = (time.perf_counter() - t0) * 1000.0
            verified.extend(["endpoint reachable", "model list retrieved"])
            model_found: bool | None = None
            if self.config.model:
                ids = [m.id for m in models]
                model_found = self.config.model in ids or f"{self.config.model}:latest" in ids
                if not model_found:
                    checks = make_connection_checks(
                        endpoint="verified",
                        auth="verified",
                        model="failed",
                        details={
                            "endpoint": self.root_url,
                            "auth": "No API key required" if not self.config.api_key else "Bearer key accepted",
                            "model": f"{self.config.model!r} not installed ({len(models)} available)",
                        },
                    )
                    statuses, conn_health, inf_health = self._finish_connection_result(
                        checks=checks, connection_ok=False, unavailable=False
                    )
                    return ConnectionResult(
                        ok=False,
                        message=(
                            f"Ollama reachable at {self.root_url}, but model {self.config.model!r} is not installed "
                            f"({len(models)} model(s) available)."
                        ),
                        latency_ms=latency,
                        models=models,
                        model_found=False,
                        verified_layers=verified,
                        details={**details, "checks": checks, "statuses": statuses, "connection_health": conn_health, "inference_health": inf_health},
                        connection_ok=True,
                        statuses=statuses,
                        checks=checks,
                        connection_health=conn_health,
                        inference_health=inf_health,
                    )
                verified.append("selected model present")
            caps = await self.detect_capabilities(self.config.model) if self.config.model else None
            msg = (
                f"Ollama connected at {self.root_url}: {len(models)} model(s) available"
                + (f", model {self.config.model!r} found." if self.config.model else ".")
                + " Connection verified (reachability/auth/model list); inference not tested."
            )
            checks = make_connection_checks(
                endpoint="verified",
                auth="verified",
                model="verified",
                details={
                    "endpoint": self.root_url,
                    "auth": "No API key required" if not self.config.api_key else "Bearer key accepted",
                    "model": self.config.model or f"{len(models)} available",
                },
            )
            inference: dict[str, Any] | None = None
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
                    overall_ok = False
                    verified.append("inference failed")
                    msg = (
                        f"Ollama connection verified at {self.root_url}, but the real inference test failed: "
                        f"{inference.get('error') or 'unknown error'}"
                    )
            statuses, conn_health, inf_health = self._finish_connection_result(
                checks=checks, connection_ok=True, unavailable=False, inference=inference
            )
            details.update({
                "checks": checks,
                "statuses": statuses,
                "connection_health": conn_health,
                "inference_health": inf_health,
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
                connection_ok=True,
                statuses=statuses,
                checks=checks,
                connection_health=conn_health,
                inference_health=inf_health,
            )
        except ProviderError as exc:
            latency = (time.perf_counter() - t0) * 1000.0
            endpoint_status = "failed" if exc.category in ("connection", "config") else "verified"
            if exc.category not in ("connection", "config"):
                verified.append("endpoint reachable")
            checks = make_connection_checks(
                endpoint=endpoint_status,
                auth="failed" if exc.category == "auth" else ("not_tested" if endpoint_status == "failed" else "verified"),
                model="failed" if exc.category in ("not_found", "bad_request") else "not_tested",
                details={"endpoint": self.root_url, "endpoint_error": exc.message},
            )
            unavailable = endpoint_status == "failed" or exc.category == "auth"
            statuses, conn_health, inf_health = self._finish_connection_result(
                checks=checks, connection_ok=False, unavailable=unavailable
            )
            return ConnectionResult(
                ok=False,
                message=exc.message,
                latency_ms=latency,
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


def _int_or_none(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value)
    return None
