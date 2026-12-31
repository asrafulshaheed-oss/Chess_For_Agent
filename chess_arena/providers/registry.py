"""Provider registry and configuration resolution."""
from __future__ import annotations

import math
from typing import Any
from urllib.parse import urlsplit

from ..config import (
    DEFAULT_BASE_URLS,
    ENV_KEY_NAMES,
    PROVIDER_KINDS,
    PROVIDER_LABELS,
    ConfigError,
    env_api_key,
    provider_base_url,
)
from ..reasoning import normalize_level
from .base import BaseProvider, ProviderConfig
from .colab import ColabProvider
from .lmstudio import LMStudioProvider
from .ollama import OllamaProvider
from .openai_compat import OpenAICompatProvider


def provider_defaults() -> dict[str, Any]:
    """Describe provider kinds for the setup UI (never includes secret values)."""
    out: list[dict[str, Any]] = []
    for kind in PROVIDER_KINDS:
        env_name = ENV_KEY_NAMES.get(kind, "")
        out.append(
            {
                "kind": kind,
                "label": PROVIDER_LABELS[kind],
                "default_base_url": DEFAULT_BASE_URLS[kind],
                "requires_url": kind in ("colab", "custom"),
                "url_optional": kind in ("ollama", "lmstudio"),
                "api_key_env": env_name,
                "has_env_key": bool(env_api_key(kind)),
                "supports_api_key": kind in ("openrouter", "tokenharbor", "custom", "colab", "ollama", "lmstudio"),
            }
        )
    return {"providers": out, "defaults": dict(DEFAULT_BASE_URLS)}


def _validate_url(url: str, provider: str) -> str:
    if not url:
        if provider in ("colab", "custom"):
            raise ConfigError(f"A base URL is required for provider {provider!r}.")
        return ""
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        raise ConfigError(f"Invalid base URL {url!r}: must be an http:// or https:// URL.")
    return url.rstrip("/")


def resolve_provider_config(data: dict[str, Any], *, allow_env_key: bool = True) -> ProviderConfig:
    """Validate a provider configuration dict and resolve defaults/secrets."""
    if not isinstance(data, dict):
        raise ConfigError("provider configuration must be an object")
    provider = str(data.get("provider") or "").strip().lower()
    if provider not in PROVIDER_KINDS:
        raise ConfigError(f"Unknown provider kind {provider!r}. Supported: {', '.join(PROVIDER_KINDS)}")
    base_url = provider_base_url(provider, data.get("base_url") if isinstance(data.get("base_url"), str) else "")
    base_url = _validate_url(base_url, provider)

    api_key = data.get("api_key")
    if not isinstance(api_key, str):
        api_key = ""
    api_key = api_key.strip()
    if not api_key and allow_env_key:
        api_key = env_api_key(provider)

    model = data.get("model")
    model = model.strip() if isinstance(model, str) else ""

    effort_raw = data.get("reasoning_effort", "auto")
    if effort_raw is None or str(effort_raw).strip() == "":
        effort = "auto"
    else:
        s = str(effort_raw).strip().lower()
        effort = "auto" if s == "auto" else (normalize_level(s) or s)
        if effort != "auto" and normalize_level(s) is None:
            raise ConfigError(f"Invalid reasoning effort {effort_raw!r}")

    temperature = data.get("temperature")
    if temperature is not None and temperature != "":
        try:
            temperature = float(temperature)
        except (TypeError, ValueError):
            raise ConfigError("temperature must be a number between 0 and 2")
        if not (0.0 <= temperature <= 2.0):
            raise ConfigError("temperature must be between 0 and 2")
    else:
        temperature = None

    max_tokens = data.get("max_tokens")
    if max_tokens is not None and max_tokens != "":
        try:
            max_tokens = int(max_tokens)
        except (TypeError, ValueError):
            raise ConfigError("max_tokens must be a positive integer")
        if max_tokens <= 0 or max_tokens > 1_000_000:
            raise ConfigError("max_tokens must be between 1 and 1,000,000")
    else:
        max_tokens = None

    manual_levels = data.get("manual_reasoning_levels")
    if isinstance(manual_levels, str):
        manual_levels = [p.strip() for p in manual_levels.replace(";", ",").split(",") if p.strip()]
    elif isinstance(manual_levels, (list, tuple)):
        manual_levels = [str(p).strip() for p in manual_levels if str(p).strip()]
    else:
        manual_levels = None
    if manual_levels:
        cleaned: list[str] = []
        for lv in manual_levels:
            n = normalize_level(lv)
            if n and n != "auto" and n not in cleaned:
                cleaned.append(n)
        manual_levels = cleaned or None
    manual_param = data.get("manual_reasoning_parameter")
    if manual_param not in (None, "", "reasoning_effort", "reasoning", "llama_cpp"):
        raise ConfigError("manual_reasoning_parameter must be reasoning_effort, reasoning or llama_cpp")
    if manual_param == "":
        manual_param = None

    def _timeout_field(name: str, default: float) -> float:
        raw = data.get(name)
        if raw is None or raw == "":
            return default
        if isinstance(raw, bool) or not isinstance(raw, (int, float)):
            try:
                raw = float(raw)
            except (TypeError, ValueError):
                raise ConfigError(f"{name} must be a positive number of seconds")
        v = float(raw)
        if not math.isfinite(v) or v <= 0:
            raise ConfigError(f"{name} must be a positive finite number of seconds")
        if v > 3600:
            raise ConfigError(f"{name} must be at most 3600 seconds")
        return v

    from .base import (
        DEFAULT_CONNECT_TIMEOUT,
        DEFAULT_FIRST_TOKEN_TIMEOUT,
        DEFAULT_HEADER_TIMEOUT,
        DEFAULT_IDLE_TIMEOUT,
    )

    connect_timeout = _timeout_field("connect_timeout", DEFAULT_CONNECT_TIMEOUT)
    header_timeout = _timeout_field("header_timeout", DEFAULT_HEADER_TIMEOUT)
    first_token_timeout = _timeout_field("first_token_timeout", DEFAULT_FIRST_TOKEN_TIMEOUT)
    idle_timeout = _timeout_field("idle_timeout", DEFAULT_IDLE_TIMEOUT)

    stream_raw = data.get("stream", True)
    if isinstance(stream_raw, str):
        stream = stream_raw.strip().lower() not in ("0", "false", "no", "off", "")
    else:
        stream = bool(stream_raw)

    extra_headers: dict[str, str] = {}
    raw_headers = data.get("extra_headers")
    if isinstance(raw_headers, dict):
        for k, v in raw_headers.items():
            if isinstance(k, str) and isinstance(v, str) and k.strip():
                extra_headers[k.strip()] = v.strip()

    return ProviderConfig(
        provider=provider,
        base_url=base_url,
        api_key=api_key,
        model=model,
        reasoning_effort=effort,
        temperature=temperature,
        max_tokens=max_tokens,
        manual_reasoning_levels=manual_levels,
        manual_reasoning_parameter=manual_param,
        connect_timeout=connect_timeout,
        header_timeout=header_timeout,
        first_token_timeout=first_token_timeout,
        idle_timeout=idle_timeout,
        stream=stream,
        extra_headers=extra_headers,
    )


def create_provider(config: ProviderConfig) -> BaseProvider:
    """Instantiate the adapter for a resolved provider configuration."""
    kind = config.provider
    if kind == "ollama":
        return OllamaProvider(config)
    if kind == "lmstudio":
        return LMStudioProvider(config)
    if kind == "colab":
        return ColabProvider(config)
    if kind in ("openrouter", "tokenharbor", "custom"):
        return OpenAICompatProvider(config)
    raise ConfigError(f"Unsupported provider kind: {kind!r}")
