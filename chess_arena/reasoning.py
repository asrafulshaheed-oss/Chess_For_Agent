"""Reasoning-effort capability detection and normalisation.

Providers expose different controls: Token Harbor publishes a ``reasoning``
metadata block with explicit effort lists, llama.cpp exposes chat-template
capabilities in ``/props``, Ollama advertises a ``thinking`` capability, and
OpenRouter only reports parameter support.  This module never invents a level
that a provider did not advertise; when nothing can be discovered the honest
answer is "not detected" plus an optional manual override.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

KNOWN_EFFORTS = ["minimal", "low", "medium", "high", "xhigh", "max"]
ALL_LEVELS = ["off"] + KNOWN_EFFORTS

_ALIASES = {
    "auto": "auto",
    "": "auto",
    "none": "off",
    "off": "off",
    "disabled": "off",
    "disable": "off",
    "false": "off",
    "no": "off",
    "min": "minimal",
    "minimal": "minimal",
    "lo": "low",
    "low": "low",
    "med": "medium",
    "medium": "medium",
    "hi": "high",
    "high": "high",
    "x-high": "xhigh",
    "extra-high": "xhigh",
    "extra high": "xhigh",
    "extra_high": "xhigh",
    "extrahigh": "xhigh",
    "xhigh": "xhigh",
    "max": "max",
    "maximum": "max",
}

_LEVEL_TOKEN_RE = re.compile(r"^[a-z][a-z0-9_-]{0,19}$")


def normalize_level(value: Any) -> str | None:
    """Canonicalise an effort level name; returns None for invalid values."""
    if not isinstance(value, str):
        return None
    s = value.strip().lower()
    if s in _ALIASES:
        return _ALIASES[s]
    if _LEVEL_TOKEN_RE.match(s):
        return s
    return None


def sort_levels(levels: list[str]) -> list[str]:
    order = {name: i for i, name in enumerate(ALL_LEVELS)}

    def key(level: str) -> tuple[int, str]:
        return (order.get(level, len(ALL_LEVELS)), level)

    seen: set[str] = set()
    out: list[str] = []
    for lv in levels:
        if lv not in seen:
            seen.add(lv)
            out.append(lv)
    return sorted(out, key=key)


@dataclass
class ReasoningCapabilities:
    supported: bool = False
    levels: list[str] | None = None
    default: str | None = None
    source: str = "unknown"  # provider-metadata | llama-props | ollama-capabilities | manual | unknown
    parameter: str | None = None  # reasoning_effort | reasoning | think | llama_cpp
    note: str | None = None
    detected: bool = True  # False when manually configured / unknown
    can_disable: bool = False

    def __post_init__(self) -> None:
        self.levels = sort_levels([lv for lv in (self.levels or []) if lv])
        if self.default and self.default not in self.levels:
            self.default = self.default if self.default in ALL_LEVELS else None
        if self.levels and self.default is None:
            # Sensible default only when the provider didn't tell us: strongest
            # advertised level is a safe display default, not an assertion.
            self.default = self.levels[-1]

    def to_dict(self) -> dict[str, Any]:
        return {
            "supported": self.supported,
            "levels": list(self.levels or []),
            "default": self.default,
            "source": self.source,
            "parameter": self.parameter,
            "note": self.note,
            "detected": self.detected,
            "can_disable": self.can_disable,
        }


def unknown_capabilities(note: str = "Reasoning effort could not be detected for this model.") -> ReasoningCapabilities:
    return ReasoningCapabilities(
        supported=False,
        levels=[],
        default=None,
        source="unknown",
        parameter=None,
        note=note,
        detected=False,
    )


def validate_effort_choice(selected: Any, caps: ReasoningCapabilities) -> str:
    """Validate a user's effort choice against detected capabilities.

    Returns the canonical choice ("auto" or a supported level) or raises
    ``ValueError`` — an unsupported effort is never silently sent.
    """
    if selected is None:
        return "auto"
    s = str(selected).strip().lower()
    if s in ("", "auto"):
        return "auto"
    level = normalize_level(s)
    if level is None:
        raise ValueError(f"invalid reasoning effort {selected!r}")
    if level == "auto":
        return "auto"
    if not caps.supported or level not in (caps.levels or []):
        allowed = ", ".join(["auto"] + list(caps.levels or []))
        raise ValueError(f"reasoning effort {selected!r} is not supported by this model (allowed: {allowed})")
    return level


def parse_provider_reasoning_block(meta: dict[str, Any]) -> ReasoningCapabilities | None:
    """Parse a Token-Harbor-style ``reasoning`` metadata block."""
    r = meta.get("reasoning")
    if not isinstance(r, dict):
        return None
    raw_levels = r.get("supported_efforts") or r.get("efforts") or []
    levels: list[str] = []
    if isinstance(raw_levels, list):
        for item in raw_levels:
            lv = normalize_level(item)
            if lv and lv != "auto" and lv not in levels:
                levels.append(lv)
    default = normalize_level(r.get("default_effort"))
    if default == "auto":
        default = None
    if default is not None and default not in levels:
        default = None
    enabled = r.get("enabled", True) is not False
    can_disable = bool(r.get("can_disable"))
    if levels and enabled:
        note = None
        if can_disable and "off" not in levels:
            note = (
                "Provider reports reasoning can be disabled, but does not list an 'off' "
                "effort value; 'off' is not exposed to avoid sending unsupported values."
            )
        return ReasoningCapabilities(
            supported=True,
            levels=levels,
            default=default,
            source="provider-metadata",
            parameter="reasoning_effort",
            note=note,
            detected=True,
            can_disable=can_disable,
        )
    if not enabled or not levels:
        return ReasoningCapabilities(
            supported=False,
            levels=[],
            default=None,
            source="provider-metadata",
            parameter=None,
            note="Provider metadata reports no selectable reasoning effort for this model.",
            detected=True,
        )
    return None


def parse_supported_parameters(
    params: list[str] | None,
    *,
    provider: str = "openai",
) -> ReasoningCapabilities | None:
    """Infer reasoning support from an OpenAI-style supported_parameters list."""
    if not params:
        return None
    plist = {str(p) for p in params}
    if "reasoning" in plist or "include_reasoning" in plist:
        return ReasoningCapabilities(
            supported=True,
            levels=["low", "medium", "high"],
            default=None,
            source="provider-metadata",
            parameter="reasoning",
            note=(
                "Provider metadata lists the unified reasoning parameter but does not "
                "enumerate effort levels; low/medium/high are offered as documented values."
            ),
            detected=True,
        )
    if "reasoning_effort" in plist:
        return ReasoningCapabilities(
            supported=True,
            levels=["low", "medium", "high"],
            default=None,
            source="provider-metadata",
            parameter="reasoning_effort",
            note=(
                "Provider metadata lists reasoning_effort support but does not enumerate "
                "levels; low/medium/high are offered as standard values."
            ),
            detected=True,
        )
    if "reasoning_effort" not in plist and not any("reason" in p for p in plist):
        return ReasoningCapabilities(
            supported=False,
            levels=[],
            default=None,
            source="provider-metadata",
            parameter=None,
            note=f"{provider} model metadata does not advertise reasoning controls.",
            detected=True,
        )
    return None


def manual_capabilities(levels: Any, parameter: str | None = "reasoning_effort") -> ReasoningCapabilities:
    """Build capabilities from an explicit user override (honestly labelled)."""
    if isinstance(levels, str):
        raw = [p for p in levels.replace(";", ",").split(",")]
    elif isinstance(levels, (list, tuple)):
        raw = list(levels)
    else:
        raw = []
    cleaned: list[str] = []
    for item in raw:
        lv = normalize_level(item)
        if lv and lv != "auto" and lv not in cleaned:
            cleaned.append(lv)
    if not cleaned:
        return unknown_capabilities("Manual reasoning override is empty or invalid.")
    if parameter not in ("reasoning_effort", "reasoning", "llama_cpp"):
        parameter = "reasoning_effort"
    return ReasoningCapabilities(
        supported=True,
        levels=cleaned,
        default=None,
        source="manual",
        parameter=parameter,
        note="Manually configured by the user; this was NOT auto-detected from provider metadata.",
        detected=False,
    )
