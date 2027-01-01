"""LM Studio local provider adapter.

LM Studio exposes an OpenAI-compatible API at ``/v1`` plus a native
``/api/v0/models`` listing with model state and context length.  Reasoning
support is only advertised where metadata or a clearly documented model family
provides it; anything else is reported as not detected.
"""
from __future__ import annotations

import asyncio
import time
from typing import Any
from urllib.parse import urlsplit

from ..reasoning import (
    ReasoningCapabilities,
    manual_capabilities,
    unknown_capabilities,
)
from .base import (
    ConnectionResult,
    ModelInfo,
    ProviderConfig,
    ProviderError,
    error_from_status,
    make_connection_checks,
    wrap_transport_error,
)
from .openai_compat import OpenAICompatProvider


class LMStudioProvider(OpenAICompatProvider):
    kind = "lmstudio"

    def __init__(self, config: ProviderConfig) -> None:
        super().__init__(config)
        self._native_models: dict[str, dict[str, Any]] | None = None

    @property
    def native_root(self) -> str:
        base = self.base_url
        if base.endswith("/v1"):
            return base[: -len("/v1")]
        parts = urlsplit(base)
        if parts.path in ("", "/"):
            return base
        return base

    async def _fetch_native_models(self) -> dict[str, dict[str, Any]]:
        if self._native_models is not None:
            return self._native_models
        out: dict[str, dict[str, Any]] = {}
        url = f"{self.native_root}/api/v0/models"
        client = self._make_isolated_client()
        try:
            resp = await asyncio.wait_for(
                client.get(url, headers=self._auth_headers()),
                timeout=min(self.config.header_timeout, 10.0),
            )
            if resp.status_code < 400:
                data = resp.json()
                items = data.get("data") if isinstance(data, dict) else None
                if isinstance(items, list):
                    for item in items:
                        if isinstance(item, dict) and isinstance(item.get("id"), str):
                            out[item["id"]] = item
        except Exception:  # noqa: BLE001 - native endpoint is optional enrichment
            out = {}
        finally:
            await self._close_client(client)
        self._native_models = out
        return out

    async def list_models(self) -> list[ModelInfo]:
        models = await super().list_models()
        native = await self._fetch_native_models()
        for m in models:
            nm = native.get(m.id)
            if not nm:
                continue
            ctx = nm.get("max_context_length") or nm.get("loaded_context_length")
            if isinstance(ctx, (int, float)) and ctx > 0 and m.context_window is None:
                m.context_window = int(ctx)
            m.raw = {**m.raw, "_native": nm}
        return models

    async def detect_capabilities(self, model: str) -> ReasoningCapabilities:
        cache_key = f"lmstudio|{self.base_url}|{model}|{self.config.manual_reasoning_levels}"
        if cache_key in self._caps_cache:
            return self._caps_cache[cache_key]
        caps: ReasoningCapabilities | None = None
        try:
            if self._models_cache is None or self._find_raw_model(model) is None:
                await self._fetch_models_raw()
            raw_meta = self._find_raw_model(model)
        except ProviderError as exc:
            raw_meta = None
            caps = unknown_capabilities(f"Could not fetch LM Studio model metadata: {exc.message}")
        native = await self._fetch_native_models()
        nm = native.get(model) or {}
        if caps is None and raw_meta is not None:
            merged = {**raw_meta, **({"reasoning": nm.get("reasoning")} if isinstance(nm.get("reasoning"), dict) else {})}
            caps = self._caps_from_metadata(merged, model)
            if caps.supported:
                caps.source = "lmstudio-metadata"
                caps.note = "Detected from LM Studio model metadata."
            elif isinstance(nm.get("capabilities"), list) and any(
                str(c).lower() in ("reasoning", "thinking") for c in nm["capabilities"]
            ):
                caps = ReasoningCapabilities(
                    supported=True,
                    levels=["low", "medium", "high"],
                    default=None,
                    source="lmstudio-metadata",
                    parameter="reasoning_effort",
                    note="LM Studio metadata lists reasoning capability; effort levels are not enumerated.",
                    detected=True,
                )
        if caps is None:
            caps = unknown_capabilities()
        if not caps.supported and "gpt-oss" in model.lower():
            caps = ReasoningCapabilities(
                supported=True,
                levels=["low", "medium", "high"],
                default=None,
                source="model-family-heuristic",
                parameter="reasoning_effort",
                note=(
                    "Inferred from the gpt-oss model family name; LM Studio did not confirm effort levels "
                    "in its metadata. Treat as a heuristic, not a detection."
                ),
                detected=False,
            )
        if not caps.supported and self.config.manual_reasoning_levels:
            manual = manual_capabilities(
                self.config.manual_reasoning_levels,
                self.config.manual_reasoning_parameter or "reasoning_effort",
            )
            if manual.supported:
                caps = manual
        self._caps_cache[cache_key] = caps
        return caps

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
            "provider": "lmstudio",
            "base_url": self.base_url or "(not configured)",
            "idle_connection_eviction_seconds": 30.0,
        }
        if not self.base_url:
            checks = make_connection_checks(
                endpoint="failed", details={"endpoint": "Base URL is required for LM Studio."}
            )
            statuses, conn_health, inf_health = self._finish_connection_result(
                checks=checks, connection_ok=False, unavailable=True
            )
            return ConnectionResult(
                ok=False,
                message="Base URL is required for LM Studio.",
                details={**details, "checks": checks, "statuses": statuses},
                connection_ok=False,
                statuses=statuses,
                checks=checks,
                connection_health=conn_health,
                inference_health=inf_health,
            )
        try:
            models = await self.list_models()
            latency = (time.perf_counter() - t0) * 1000.0
            verified.extend(["endpoint reachable", "model list retrieved"])
            native = await self._fetch_native_models()
            if native:
                verified.append("LM Studio native /api/v0/models read")
            model_found: bool | None = None
            if self.config.model:
                ids = [m.id for m in models]
                model_found = self.config.model in ids
                if not model_found:
                    checks = make_connection_checks(
                        endpoint="verified",
                        auth="verified",
                        model="failed",
                        details={
                            "endpoint": self.base_url,
                            "auth": "No API key required" if not self.config.api_key else "Bearer key accepted",
                            "model": f"{self.config.model!r} not listed ({len(models)} available)",
                        },
                    )
                    statuses, conn_health, inf_health = self._finish_connection_result(
                        checks=checks, connection_ok=False, unavailable=False
                    )
                    return ConnectionResult(
                        ok=False,
                        message=(
                            f"LM Studio reachable at {self.base_url}, but model {self.config.model!r} is not listed "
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
                nm = native.get(self.config.model)
                if nm and isinstance(nm.get("state"), str):
                    details["model_state"] = nm["state"]
                    if nm["state"] != "loaded":
                        details["warning"] = (
                            f"Model state is {nm['state']!r}; LM Studio may load it on first request or fail."
                        )
            caps = await self.detect_capabilities(self.config.model) if self.config.model else None
            msg = (
                f"LM Studio connected at {self.base_url}: {len(models)} model(s) available"
                + (f", model {self.config.model!r} listed." if self.config.model else ".")
                + " Connection verified (reachability/auth/model list); inference not tested."
            )
            checks = make_connection_checks(
                endpoint="verified",
                auth="verified",
                model="verified",
                details={
                    "endpoint": self.base_url,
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
                        f"LM Studio connection verified at {self.base_url}, but the real inference test failed: "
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
                details={"endpoint": self.base_url, "endpoint_error": exc.message},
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
