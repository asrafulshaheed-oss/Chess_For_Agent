"""Configuration, paths, environment loading and secret redaction.

Secrets are read from the environment (or an optional local ``.env`` file) and
are never written to logs, audit events, or API responses.
"""
from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any

PACKAGE_DIR = Path(__file__).resolve().parent
WORK_DIR = PACKAGE_DIR.parent
REPO_ROOT = WORK_DIR.parent
WEB_DIR = WORK_DIR / "web"

LOGS_DIR = Path(os.environ.get("CHESS_ARENA_LOGS_DIR", str(REPO_ROOT / "logs")))
PROGRESS_DIR = Path(os.environ.get("CHESS_ARENA_PROGRESS_DIR", str(REPO_ROOT / "progress")))

# Default endpoints for the built-in provider kinds.
DEFAULT_BASE_URLS: dict[str, str] = {
    "ollama": "http://localhost:11434",
    "lmstudio": "http://localhost:1234/v1",
    "openrouter": "https://openrouter.ai/api/v1",
    "tokenharbor": "https://tokenharbor.ai/v1",
    "colab": "",
    "custom": "",
}

PROVIDER_KINDS = ("ollama", "lmstudio", "openrouter", "tokenharbor", "colab", "custom")

PROVIDER_LABELS: dict[str, str] = {
    "ollama": "Ollama (local)",
    "lmstudio": "LM Studio (local)",
    "openrouter": "OpenRouter (API)",
    "tokenharbor": "Token Harbor (API)",
    "colab": "Google Colab / llama-server URL",
    "custom": "Custom OpenAI-compatible endpoint",
}

# Environment variable that holds an API key for a provider kind.
ENV_KEY_NAMES: dict[str, str] = {
    "openrouter": "OPENROUTER_API_KEY",
    "tokenharbor": "TOKENHARBOR_API_KEY",
    "custom": "CUSTOM_API_KEY",
    "colab": "COLAB_AGENT_API_KEY",
    "ollama": "OLLAMA_API_KEY",
    "lmstudio": "LMSTUDIO_API_KEY",
}

# Tunable network watchdogs (seconds). These are NOT chess move deadlines;
# they only detect a stalled transport in unlimited-time mode.
DEFAULT_CONNECT_TIMEOUT = float(os.environ.get("CHESS_ARENA_CONNECT_TIMEOUT", "10"))
DEFAULT_HEADER_TIMEOUT = float(os.environ.get("CHESS_ARENA_HEADER_TIMEOUT", "120"))
DEFAULT_FIRST_TOKEN_TIMEOUT = float(os.environ.get("CHESS_ARENA_FIRST_TOKEN_TIMEOUT", "600"))
DEFAULT_IDLE_TIMEOUT = float(os.environ.get("CHESS_ARENA_IDLE_TIMEOUT", "300"))
DEFAULT_STALL_WARN_SECONDS = float(os.environ.get("CHESS_ARENA_STALL_WARN", "300"))
DEFAULT_TICK_SECONDS = float(os.environ.get("CHESS_ARENA_TICK", "0.25"))

# Maximum accepted model response size (characters) — untrusted input guard.
MAX_MODEL_RESPONSE_CHARS = 200_000
MAX_COMMENT_CHARS = 600


class ConfigError(ValueError):
    """Raised for invalid application configuration."""


def load_dotenv(path: Path | str | None = None) -> None:
    """Load a simple KEY=VALUE .env file without overwriting existing env vars."""
    dotenv = Path(path) if path else WORK_DIR / ".env"
    if not dotenv.is_file():
        return
    try:
        lines = dotenv.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return
    for raw in lines:
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


def env_api_key(provider: str) -> str:
    """Return the environment-provided API key for a provider kind (or '')."""
    name = ENV_KEY_NAMES.get(provider, "")
    return os.environ.get(name, "") if name else ""


def provider_base_url(provider: str, base_url: str | None) -> str:
    """Resolve the effective base URL for a provider kind."""
    url = (base_url or "").strip()
    if not url:
        url = DEFAULT_BASE_URLS.get(provider, "")
    return url.rstrip("/")


_SECRET_PATTERNS: list[tuple[re.Pattern[str], bool]] = [
    # (pattern, has_prefix_group)
    (re.compile(r"(?i)(authorization\s*:\s*bearer\s+)[^\s\"',;]+"), True),
    (re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._\-]{12,}"), True),
    (re.compile(r"\bsk-[A-Za-z0-9_\-]{8,}\b"), False),
    (re.compile(r"\bthk_[A-Za-z0-9_\-]{8,}\b"), False),
    (re.compile(r"\bor-[A-Za-z0-9_\-]{8,}\b"), False),
    (re.compile(r"(?i)(api[_-]?key[\"']?\s*[:=]\s*[\"']?)[^\s\"',;}]+"), True),
]


def redact_secrets(text: Any) -> str:
    """Redact anything that looks like an API key or auth token from text."""
    if text is None:
        return ""
    out = str(text)
    for pat, has_prefix in _SECRET_PATTERNS:
        if has_prefix:
            out = pat.sub(lambda m: m.group(1) + "[REDACTED]", out)
        else:
            out = pat.sub("[REDACTED]", out)
    return out


_TOKEN_COUNT_KEYS = {
    "max_tokens",
    "max_completion_tokens",
    "prompt_tokens",
    "completion_tokens",
    "total_tokens",
    "tokens",
    "token_count",
    "token_budget",
}


def _is_secret_key(key: str) -> bool:
    kl = key.lower()
    if kl in _TOKEN_COUNT_KEYS:
        return False
    return any(s in kl for s in ("api_key", "apikey", "token", "secret", "authorization", "password"))


def redact_obj(value: Any) -> Any:
    """Recursively redact secrets in nested JSON-like structures."""
    if isinstance(value, str):
        return redact_secrets(value)
    if isinstance(value, dict):
        result: dict[str, Any] = {}
        for k, v in value.items():
            kl = str(k).lower()
            is_flag = kl.startswith(("has_", "supports_")) or kl.endswith(("_env", "_available", "_present"))
            is_secret = _is_secret_key(kl)
            if isinstance(v, bool) or is_flag:
                result[k] = redact_obj(v)
            elif is_secret:
                result[k] = "[REDACTED]"
            else:
                result[k] = redact_obj(v)
        return result
    if isinstance(value, (list, tuple)):
        return [redact_obj(v) for v in value]
    return value


def safe_public_config(config: dict[str, Any]) -> dict[str, Any]:
    """Return a copy of a provider/player config with secrets removed."""
    out = dict(config)
    for key in list(out.keys()):
        if _is_secret_key(key):
            out.pop(key, None)
    if out.get("api_key"):
        out["api_key"] = "[REDACTED]"
    out.pop("api_key", None)
    return out
