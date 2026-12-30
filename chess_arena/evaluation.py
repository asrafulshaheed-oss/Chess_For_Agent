"""Match statistics for model evaluation."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class PlayerStats:
    """Per-player evaluation metrics (only real, observed values)."""

    side: str
    model: str = ""
    provider: str = ""
    reasoning_effort: str = "auto"
    accepted_moves: int = 0
    illegal_attempts: int = 0
    parsing_failures: int = 0
    retries: int = 0
    provider_errors: int = 0
    timeouts: int = 0
    total_thinking_ms: float = 0.0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    captures: int = 0
    # Internal accumulators for averages.
    _response_count: int = 0
    _response_ms_total: float = 0.0

    def record_success(self, latency_ms: float, prompt_tokens: int | None, completion_tokens: int | None) -> None:
        self.accepted_moves += 1
        self.total_thinking_ms += max(0.0, latency_ms)
        self._response_count += 1
        self._response_ms_total += max(0.0, latency_ms)
        if prompt_tokens:
            self.prompt_tokens += prompt_tokens
        if completion_tokens:
            self.completion_tokens += completion_tokens

    def record_invalid(self, kind: str) -> None:
        if kind == "illegal":
            self.illegal_attempts += 1
        else:
            self.parsing_failures += 1

    def record_retry(self) -> None:
        self.retries += 1

    def record_provider_error(self) -> None:
        self.provider_errors += 1

    def record_timeout(self) -> None:
        self.timeouts += 1

    @property
    def avg_response_ms(self) -> float | None:
        if self._response_count == 0:
            return None
        return self._response_ms_total / self._response_count

    def to_dict(self) -> dict[str, Any]:
        return {
            "side": self.side,
            "model": self.model,
            "provider": self.provider,
            "reasoning_effort": self.reasoning_effort,
            "accepted_moves": self.accepted_moves,
            "illegal_attempts": self.illegal_attempts,
            "parsing_failures": self.parsing_failures,
            "retries": self.retries,
            "provider_errors": self.provider_errors,
            "timeouts": self.timeouts,
            "total_thinking_ms": round(self.total_thinking_ms, 1),
            "avg_response_ms": None if self.avg_response_ms is None else round(self.avg_response_ms, 1),
            "prompt_tokens": self.prompt_tokens,
            "completion_tokens": self.completion_tokens,
            "captures": self.captures,
        }


@dataclass
class MatchStats:
    white: PlayerStats = field(default_factory=lambda: PlayerStats(side="white"))
    black: PlayerStats = field(default_factory=lambda: PlayerStats(side="black"))
    started_at: float | None = None
    ended_at: float | None = None
    duration_s: float | None = None
    result: dict[str, Any] | None = None

    def for_side(self, side: str) -> PlayerStats:
        return self.white if side == "white" else self.black

    def to_dict(self) -> dict[str, Any]:
        return {
            "white": self.white.to_dict(),
            "black": self.black.to_dict(),
            "started_at": self.started_at,
            "ended_at": self.ended_at,
            "duration_s": self.duration_s,
            "result": self.result,
        }
