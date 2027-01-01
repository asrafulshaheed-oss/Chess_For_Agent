"""Google Colab / remote GPU adapter for Colab-Crush style llama-server tunnels.

Protocol (verified against the Colab-Crush reference implementation):
- The Colab notebook runs ``llama-server`` (llama.cpp) on a T4 GPU and exposes
  it through a Cloudflare quick tunnel URL (no API key by default).
- ``GET {root}/props`` reports model alias, context size, chat template and
  ``chat_template_caps.reasoning_effort_levels`` / ``reasoning_effort_rejected``
  / ``supports_reasoning_effort``.
- ``GET {root}/v1/models`` lists the served model id.
- ``POST {root}/v1/chat/completions`` is OpenAI-compatible; reasoning effort is
  sent as ``reasoning_effort`` (and ``chat_template_kwargs.enable_thinking =
  false`` for the "off" tier when the template supports it).
"""
from __future__ import annotations

import asyncio
import json
import re
import time
from typing import Any
from urllib.parse import urlsplit

from ..reasoning import (
    KNOWN_EFFORTS,
    ReasoningCapabilities,
    manual_capabilities,
    normalize_level,
    sort_levels,
    unknown_capabilities,
)
from .base import (
    ConnectionResult,
    GenerationRequest,
    ModelInfo,
    ProviderError,
    api_error_from_body,
    error_from_status,
    make_connection_checks,
    wrap_transport_error,
)
from .openai_compat import OpenAICompatProvider


def _string_list(value: Any) -> list[str]:
    out: list[str] = []
    if isinstance(value, str):
        for part in value.split(","):
            p = part.strip().lower()
            if p:
                out.append(p)
    elif isinstance(value, (list, tuple)):
        for item in value:
            if isinstance(item, str):
                p = item.strip().lower()
                if p:
                    out.append(p)
            elif isinstance(item, dict):
                for key in ("value", "level", "name", "id"):
                    v = item.get(key)
                    if isinstance(v, str) and v.strip():
                        out.append(v.strip().lower())
                        break
    return out


def _first_int(m: dict[str, Any], keys: tuple[str, ...]) -> int:
    for k in keys:
        v = m.get(k)
        if isinstance(v, bool):
            continue
        if isinstance(v, (int, float)) and v > 0:
            return int(v)
        if isinstance(v, str):
            try:
                n = int(float(v))
                if n > 0:
                    return n
            except ValueError:
                pass
    return 0


def _first_str(m: dict[str, Any], keys: tuple[str, ...]) -> str:
    for k in keys:
        v = m.get(k)
        if isinstance(v, str) and v.strip():
            return v.strip()
    return ""


def levels_from_template(template: str) -> list[str]:
    """Scan a Jinja chat template for quoted effort tiers near reasoning_effort."""
    lower = template.lower()
    found: set[str] = set()
    start = 0
    while True:
        at = lower.find("reasoning_effort", start)
        if at < 0:
            break
        window = lower[max(0, at - 240) : min(len(lower), at + 240)]
        for level in KNOWN_EFFORTS:
            if f"'{level}'" in window or f'"{level}"' in window:
                found.add(level)
        start = at + len("reasoning_effort")
    return [lv for lv in KNOWN_EFFORTS if lv in found]


def off_in_template(template: str) -> bool:
    lower = template.lower()
    start = 0
    while True:
        at = lower.find("reasoning_effort", start)
        if at < 0:
            break
        window = lower[max(0, at - 300) : min(len(lower), at + 300)]
        if any(token in window for token in ("'off'", '"off"', "none", "enable_thinking")):
            return True
        start = at + len("reasoning_effort")
    return False


def decode_llama_props(props: dict[str, Any] | None, models_body: dict[str, Any] | None = None) -> dict[str, Any]:
    """Decode llama-server /props (+ optional /v1/models) into normalized facts."""
    props = props if isinstance(props, dict) else {}
    out: dict[str, Any] = {
        "model_id": "",
        "model_name": "",
        "model_path": "",
        "context_window": 0,
        "max_output": 0,
        "slots": 0,
        "effort_levels": [],
        "rejected_efforts": [],
        "thinking_off": False,
        "sources": [],
    }
    if props:
        out["sources"].append("props")
        out["context_window"] = _first_int(
            props, ("n_ctx", "n_ctx_train", "context_length", "max_context_length", "context_window")
        )
        gen = props.get("default_generation_settings")
        if isinstance(gen, dict):
            if not out["context_window"]:
                out["context_window"] = _first_int(gen, ("n_ctx", "n_ctx_train"))
            out["max_output"] = _first_int(gen, ("n_predict", "max_tokens"))
        if not out["max_output"]:
            out["max_output"] = _first_int(props, ("n_predict", "max_tokens", "default_max_tokens"))
        out["slots"] = _first_int(props, ("total_slots", "n_slots", "parallel", "slots"))
        out["model_path"] = _first_str(props, ("model_path",))
        out["model_name"] = _first_str(props, ("model_alias", "model", "model_name", "alias"))
        out["model_id"] = _first_str(props, ("model_id", "id"))

        caps = props.get("chat_template_caps") if isinstance(props.get("chat_template_caps"), dict) else {}
        rejected: list[str] = []
        levels: list[str] = []
        for src in (caps, props):
            rejected.extend(_string_list(src.get("reasoning_effort_rejected")))
        for src in (caps, props):
            found = _string_list(src.get("reasoning_effort_levels"))
            if found:
                levels = found
                out["sources"].append("props.reasoning_effort_levels")
                break
        if not levels:
            for key in ("effort_levels", "reasoning_levels", "thinking_levels", "efforts", "reasoning_efforts"):
                for src in (caps, props):
                    found = _string_list(src.get(key))
                    if found:
                        levels = found
                        out["sources"].append(f"props.{key}")
                        break
                if levels:
                    break
        for src in (caps, props):
            if src.get("supports_reasoning_effort") is False:
                levels = []
                out["sources"].append("props.supports_reasoning_effort=false")
                break
        template = props.get("chat_template") if isinstance(props.get("chat_template"), str) else ""
        lower = template.lower()
        thinking_off = False
        if template:
            if "enable_thinking" in lower:
                thinking_off = True
                out["sources"].append("chat_template.enable_thinking")
            if "reasoning_effort" in lower:
                if not levels:
                    levels = levels_from_template(template)
                    if levels:
                        out["sources"].append("chat_template (scanned)")
                if off_in_template(template):
                    thinking_off = True
        # Normalize + apply rejected tiers.
        norm_rejected: list[str] = []
        for r in rejected:
            nr = normalize_level(r)
            if nr:
                norm_rejected.append(nr)
        norm_levels: list[str] = []
        for lv in levels:
            n = normalize_level(lv)
            if n and n != "auto" and n not in norm_levels and n not in norm_rejected:
                norm_levels.append(n)
        if "off" in norm_rejected:
            thinking_off = False
        if not norm_levels and thinking_off:
            norm_levels = ["low", "medium", "high"]
            out["sources"].append("default tiers")
        out["effort_levels"] = sort_levels(norm_levels)
        out["rejected_efforts"] = norm_rejected
        out["thinking_off"] = thinking_off

    if isinstance(models_body, dict):
        data = models_body.get("data")
        if not isinstance(data, list) or not data:
            data = models_body.get("models") if isinstance(models_body.get("models"), list) else []
        if data and isinstance(data[0], dict):
            first = data[0]
            mid = _first_str(first, ("id", "name", "model"))
            if mid and not out["model_id"]:
                out["model_id"] = mid
                out["sources"].append("v1/models")
            if not out["model_name"]:
                out["model_name"] = _first_str(first, ("name",))
            meta = first.get("meta") if isinstance(first.get("meta"), dict) else {}
            if meta:
                if not out["context_window"]:
                    out["context_window"] = _first_int(meta, ("n_ctx", "n_ctx_train"))
        elif not out["model_id"] and isinstance(models_body.get("id"), str):
            out["model_id"] = models_body["id"]
    if not out["model_name"]:
        out["model_name"] = out["model_id"] or out["model_path"]
    if not out["model_id"]:
        out["model_id"] = out["model_name"]
    return out


class ColabProvider(OpenAICompatProvider):
    """Adapter for Colab-Crush / llama-server tunnels."""

    kind = "colab"

    def __init__(self, config) -> None:
        super().__init__(config)
        self._props_cache: dict[str, Any] | None = None
        self._props_cache_at: float = 0.0

    @property
    def root_url(self) -> str:
        url = (self.config.base_url or "").strip().rstrip("/")
        if not url:
            return ""
        parts = urlsplit(url)
        if parts.path.endswith("/v1"):
            url = url[: -len("/v1")]
        return url.rstrip("/")

    @property
    def base_url(self) -> str:
        root = self.root_url
        return f"{root}/v1" if root else ""

    async def fetch_props(self, *, use_cache: bool = False) -> dict[str, Any]:
        if not self.root_url:
            raise ProviderError("Colab tunnel URL is not configured.", category="config", retryable=False)
        if use_cache and self._props_cache is not None and time.monotonic() - self._props_cache_at < 30:
            return self._props_cache
        url = f"{self.root_url}/props"
        client = self._make_isolated_client()
        try:
            resp = await asyncio.wait_for(
                client.get(url, headers=self._auth_headers()),
                timeout=self.config.header_timeout,
            )
        except asyncio.TimeoutError:
            raise ProviderError(
                f"Timed out after {self.config.header_timeout:.0f}s waiting for Colab tunnel /props",
                category="timeout",
                retryable=True,
            )
        except Exception as exc:  # noqa: BLE001
            raise wrap_transport_error(exc)
        finally:
            await self._close_client(client)
        if resp.status_code >= 400:
            raise error_from_status(resp.status_code, resp.text[:2000], resp.headers)
        try:
            data = resp.json()
        except (ValueError, json.JSONDecodeError):
            raise ProviderError(
                "Colab tunnel answered /props with non-JSON (tunnel error page?)",
                category="bad_response",
                retryable=False,
            )
        if not isinstance(data, dict):
            raise ProviderError("Unexpected /props payload from llama-server", category="bad_response", retryable=False)
        self._props_cache = data
        self._props_cache_at = time.monotonic()
        return data

    async def _fetch_models_body(self) -> dict[str, Any] | None:
        if not self.base_url:
            return None
        url = f"{self.base_url}/models"
        client = self._make_isolated_client()
        try:
            resp = await asyncio.wait_for(
                client.get(url, headers=self._auth_headers()),
                timeout=self.config.header_timeout,
            )
        except Exception:  # noqa: BLE001
            return None
        finally:
            await self._close_client(client)
        if resp.status_code >= 400:
            return None
        try:
            data = resp.json()
        except (ValueError, json.JSONDecodeError):
            return None
        return data if isinstance(data, dict) else {"data": data} if isinstance(data, list) else None

    async def _probe(self) -> tuple[dict[str, Any] | None, dict[str, Any] | None, ProviderError | None]:
        """Fetch /props and /v1/models in parallel; return decoded facts + error."""
        props_err: ProviderError | None = None
        props: dict[str, Any] | None = None
        try:
            props = await self.fetch_props()
        except ProviderError as exc:
            props_err = exc
        models_body = await self._fetch_models_body()
        if props is None and models_body is None:
            if props_err is not None:
                return None, None, props_err
            return None, None, ProviderError(
                "Colab tunnel did not answer /props or /v1/models", category="connection", retryable=True
            )
        return props, models_body, None

    async def list_models(self) -> list[ModelInfo]:
        props, models_body, err = await self._probe()
        models: list[ModelInfo] = []
        if models_body:
            data = models_body.get("data") or models_body.get("models") or []
            if isinstance(data, list):
                for raw in data:
                    info = self._parse_model_entry(raw)
                    if info:
                        models.append(info)
        facts = decode_llama_props(props, models_body)
        if not models and facts.get("model_name"):
            models.append(
                ModelInfo(
                    id=facts["model_name"],
                    name=facts.get("model_name"),
                    context_window=facts.get("context_window") or None,
                )
            )
        if not models:
            if err is not None:
                raise err
            raise ProviderError("No model reported by Colab tunnel", category="not_found", retryable=False)
        # Enrich context window from /props.
        for m in models:
            if m.context_window is None and facts.get("context_window"):
                m.context_window = facts["context_window"]
        return models

    async def detect_capabilities(self, model: str) -> ReasoningCapabilities:
        cache_key = f"colab|{self.root_url}|{model}|{self.config.manual_reasoning_levels}"
        if cache_key in self._caps_cache:
            return self._caps_cache[cache_key]
        caps: ReasoningCapabilities | None = None
        try:
            props, models_body, err = await self._probe()
            if props is None and models_body is None:
                raise err or ProviderError("Colab tunnel unreachable", category="connection", retryable=True)
            facts = decode_llama_props(props, models_body)
            levels = list(facts["effort_levels"])
            if facts["thinking_off"] and "off" not in levels:
                levels = ["off"] + levels
            if levels:
                default = None
                # Strongest tier is the Colab-Crush default; "off" is never default.
                non_off = [lv for lv in sort_levels(levels) if lv != "off"]
                if non_off:
                    default = non_off[-1]
                note = "Detected from llama-server /props (chat template capabilities)."
                if props is None:
                    note = "Model list answered but /props was unavailable; reasoning support limited."
                caps = ReasoningCapabilities(
                    supported=True,
                    levels=sort_levels(levels),
                    default=default,
                    source="llama-props",
                    parameter="llama_cpp",
                    note=note,
                    detected=True,
                    can_disable=bool(facts["thinking_off"]),
                )
            else:
                caps = ReasoningCapabilities(
                    supported=False,
                    levels=[],
                    default=None,
                    source="llama-props",
                    parameter=None,
                    note=(
                        "llama-server /props did not report any reasoning_effort tiers for this model's chat template."
                    ),
                    detected=bool(props),
                )
        except ProviderError as exc:
            caps = unknown_capabilities(f"Could not read llama-server /props: {exc.message}")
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

    def _reasoning_payload(self, effort: str, caps: ReasoningCapabilities) -> dict[str, Any]:
        if effort in ("auto", "", None):
            return {}
        level = normalize_level(effort)
        if level is None:
            raise ProviderError(f"Invalid reasoning effort {effort!r}", category="bad_request", retryable=False)
        if not caps.supported or level not in (caps.levels or []):
            raise ProviderError(
                f"Reasoning effort {effort!r} is not supported by this Colab model; refusing to send it.",
                category="bad_request",
                retryable=False,
            )
        if level == "off":
            # llama.cpp honours chat_template_kwargs for thinking toggles.
            return {"chat_template_kwargs": {"enable_thinking": False}}
        parameter = caps.parameter or "llama_cpp"
        if parameter == "reasoning":
            return {"reasoning": {"effort": level}}
        if parameter == "reasoning_effort":
            return {"reasoning_effort": level}
        return {"reasoning_effort": level}

    async def generate(self, req: GenerationRequest) -> GenerationResult:
        # If no model was selected, use the tunnel's reported model.
        if not req.model:
            try:
                facts = decode_llama_props(await self.fetch_props(use_cache=True))
                req.model = facts.get("model_name") or facts.get("model_id") or ""
            except ProviderError:
                pass
        return await super().generate(req)

    async def test_connection(
        self,
        *,
        verify_inference: bool = False,
        inference_stream: bool = True,
        inference_timeout: float = 30.0,
    ) -> ConnectionResult:
        t0 = time.perf_counter()
        details: dict[str, Any] = {
            "provider": "colab",
            "base_url": self.root_url or "(not configured)",
            "idle_connection_eviction_seconds": 30.0,
        }
        if not self.root_url:
            checks = make_connection_checks(
                endpoint="failed", details={"endpoint": "Paste the Colab / Cloudflare tunnel URL first."}
            )
            statuses, conn_health, inf_health = self._finish_connection_result(
                checks=checks, connection_ok=False, unavailable=True
            )
            return ConnectionResult(
                ok=False,
                message="Paste the Colab / Cloudflare tunnel URL first.",
                verified_layers=[],
                details={**details, "checks": checks, "statuses": statuses},
                connection_ok=False,
                statuses=statuses,
                checks=checks,
                connection_health=conn_health,
                inference_health=inf_health,
            )
        verified: list[str] = []
        try:
            props, models_body, err = await self._probe()
            if props is None and models_body is None:
                assert err is not None
                raise err
            latency = (time.perf_counter() - t0) * 1000.0
            verified.append("tunnel reachable")
            if props is not None:
                verified.append("llama-server /props read")
            if models_body is not None:
                verified.append("/v1/models retrieved")
            facts = decode_llama_props(props, models_body)
            models: list[ModelInfo] = []
            if models_body:
                data = models_body.get("data") or models_body.get("models") or []
                if isinstance(data, list):
                    for raw in data:
                        info = self._parse_model_entry(raw)
                        if info:
                            models.append(info)
            detected_name = facts.get("model_name") or facts.get("model_id")
            if not models and detected_name:
                models = [ModelInfo(id=detected_name, name=detected_name, context_window=facts.get("context_window") or None)]
            model_found: bool | None = None
            if self.config.model:
                ids = {m.id for m in models}
                model_found = self.config.model in ids or self.config.model == detected_name
                if not model_found:
                    checks = make_connection_checks(
                        endpoint="verified",
                        auth="verified",
                        model="failed",
                        details={
                            "endpoint": self.root_url,
                            "auth": "Tunnel reachable (API key optional)",
                            "model": f"{self.config.model!r} not served (detected: {detected_name or 'unknown'})",
                        },
                    )
                    statuses, conn_health, inf_health = self._finish_connection_result(
                        checks=checks, connection_ok=False, unavailable=False
                    )
                    return ConnectionResult(
                        ok=False,
                        message=(
                            f"Tunnel answered, but model {self.config.model!r} is not served "
                            f"(detected: {detected_name or 'unknown'})."
                        ),
                        latency_ms=latency,
                        models=models,
                        model_found=False,
                        verified_layers=verified,
                        details={
                            **details,
                            "detected_model": detected_name,
                            "props_sources": facts.get("sources"),
                            "checks": checks,
                            "statuses": statuses,
                            "connection_health": conn_health,
                            "inference_health": inf_health,
                        },
                        connection_ok=True,
                        statuses=statuses,
                        checks=checks,
                        connection_health=conn_health,
                        inference_health=inf_health,
                    )
                verified.append("selected model present")
            target_model = self.config.model or detected_name or ""
            caps = await self.detect_capabilities(target_model)
            details["detected_model"] = detected_name
            details["context_window"] = facts.get("context_window")
            details["props_sources"] = facts.get("sources")
            msg = f"Colab tunnel connected: model {detected_name or self.config.model or 'unknown'}"
            if props is None:
                msg += " (no /props metadata — reasoning detection limited)"
            msg += ". Connection verified (reachability/auth/model list); inference not tested."
            checks = make_connection_checks(
                endpoint="verified",
                auth="verified",
                model="verified",
                details={
                    "endpoint": self.root_url,
                    "auth": "Tunnel reachable (API key optional)" if not self.config.api_key else "Bearer key supplied",
                    "model": target_model or f"{len(models)} available",
                },
            )
            inference: dict[str, Any] | None = None
            overall_ok = True
            if verify_inference:
                inference = await self._run_inference_probe(
                    model=target_model, stream=inference_stream, timeout=inference_timeout
                )
                if inference.get("ok"):
                    verified.append("inference verified")
                    if inference.get("streaming"):
                        verified.append("streaming verified")
                else:
                    overall_ok = False
                    verified.append("inference failed")
                    msg = (
                        f"Colab tunnel connection verified, but the real inference test failed: "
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
                verified.append("tunnel reachable")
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
