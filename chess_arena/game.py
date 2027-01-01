"""Authoritative game controller: turns, AI orchestration, clocks, undo, rules.

Security boundary: AI models only ever produce text that is parsed into a move
proposal and validated by ``ChessEngine``.  They never receive control methods,
source code, secrets, or direct state access.
"""
from __future__ import annotations

import asyncio
import json
import logging
import math
import re
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable

import chess

from .clocks import ClockConfigError, ClockManager, format_duration, validate_clock_config
from .context_builder import (
    BoardContextError,
    BoardSnapshot,
    build_turn_context,
    build_verified_snapshot,
    move_summary,
)
from .config import (
    DEFAULT_CONNECT_TIMEOUT,
    DEFAULT_FIRST_TOKEN_TIMEOUT,
    DEFAULT_HEADER_TIMEOUT,
    DEFAULT_IDLE_TIMEOUT,
    DEFAULT_STALL_WARN_SECONDS,
    DEFAULT_TICK_SECONDS,
    MAX_COMMENT_CHARS,
    PROVIDER_LABELS,
    ConfigError,
)
from .engine import ChessEngine, MoveRecord, is_strict_uci, other_color
from .evaluation import MatchStats, PlayerStats
from .memory import (
    DEFAULT_CONTEXT_CHARS,
    MAX_CONTEXT_CHARS,
    MIN_CONTEXT_CHARS,
    MemoryIndex,
    build_memory_context,
    current_identity,
    export_memory,
    record_mistakes,
    record_turning_points,
)
from .move_parser import (
    MAX_CHAT_WORDS,
    _iter_json_dicts,
    clean_chat,
    clean_comment,
    parse_model_move,
    validate_human_move,
)
from .prompts import (
    build_review_prompt,
    build_review_system_prompt,
    build_system_prompt,
    build_turn_prompt,
    clean_review,
    describe_rule_change,
    format_previous_matches,
    sanitize_prompt_text,
)
from .providers.base import (
    BaseProvider,
    GenerationRequest,
    GenerationResult,
    ProviderConfig,
    ProviderError,
)
from .providers.registry import create_provider, resolve_provider_config
from .reasoning import ReasoningCapabilities, validate_effort_choice
from .security import SecurityError, authorize_control
from .storage import StorageManager

logger = logging.getLogger(__name__)


class GameError(Exception):
    """Domain error with a stable code and suggested HTTP status."""

    def __init__(self, message: str, *, code: str = "game_error", status: int = 400) -> None:
        super().__init__(message)
        self.message = message
        self.code = code
        self.status = status


@dataclass
class PlayerConfig:
    side: str
    kind: str = "ai"  # "human" | "ai"
    provider: str = ""
    base_url: str = ""
    api_key: str = ""
    model: str = ""
    reasoning_effort: str = "auto"
    temperature: float | None = None
    max_tokens: int | None = None
    manual_reasoning_levels: list[str] | None = None
    manual_reasoning_parameter: str | None = None
    display_name: str | None = None
    stream: bool = True
    generation_timeout: float | None = None
    connect_timeout: float = DEFAULT_CONNECT_TIMEOUT
    header_timeout: float = DEFAULT_HEADER_TIMEOUT
    first_token_timeout: float = DEFAULT_FIRST_TOKEN_TIMEOUT
    idle_timeout: float = DEFAULT_IDLE_TIMEOUT

    def public_dict(self) -> dict[str, Any]:
        return {
            "side": self.side,
            "kind": self.kind,
            "provider": self.provider,
            "provider_label": PROVIDER_LABELS.get(self.provider, self.provider),
            "base_url": self.base_url,
            "model": self.model,
            "reasoning_effort": self.reasoning_effort,
            "temperature": self.temperature,
            "max_tokens": self.max_tokens,
            "display_name": self.display_name or ("Human" if self.kind == "human" else self.model),
            "stream": self.stream,
            "generation_timeout": self.generation_timeout,
            "connect_timeout": self.connect_timeout,
            "header_timeout": self.header_timeout,
            "first_token_timeout": self.first_token_timeout,
            "idle_timeout": self.idle_timeout,
            "has_api_key": bool(self.api_key),
        }


@dataclass
class ActiveRequest:
    request_id: str
    turn_id: str
    side: str
    attempt: int
    started_at_mono: float
    task: asyncio.Task | None = None
    provider: str = ""
    model: str = ""
    reasoning_effort: str = "auto"
    started_wall: float = 0.0
    stage: str = "request_sent"
    streaming: bool = True
    chunks: int = 0
    reasoning_chunks: int = 0
    content_chars: int = 0
    reasoning_chars: int = 0
    reasoning_exposed: bool = False
    content_preview: str = ""
    reasoning_preview: str = ""
    first_output_mono: float | None = None
    ttft_ms: float | None = None
    updated_at: float = 0.0
    cancel_requested: str | None = None
    state_version: int = 0
    turn_token: int = 0


class GameController:
    """One authoritative match with full audit trail and persistence."""

    def __init__(
        self,
        *,
        provider_factory: Callable[[ProviderConfig], BaseProvider] = create_provider,
        clock_fn: Callable[[], float] = time.monotonic,
        storage: StorageManager | None = None,
        logs_dir: str | None = None,
        tick_seconds: float = DEFAULT_TICK_SECONDS,
        stall_warn_seconds: float = DEFAULT_STALL_WARN_SECONDS,
        max_provider_retries: int = 3,
        max_invalid_retries: int = 5,
        retry_backoff: tuple[float, ...] = (0.5, 1.5, 3.0, 5.0),
        auto_tick: bool = True,
    ) -> None:
        self.provider_factory = provider_factory
        self._clock_fn = clock_fn
        self.storage = storage or StorageManager(logs_dir)
        self.tick_seconds = tick_seconds
        self.stall_warn_seconds = stall_warn_seconds
        self.max_provider_retries = max_provider_retries
        self.max_invalid_retries = max_invalid_retries
        self.retry_backoff = retry_backoff
        self.auto_tick = auto_tick

        self.engine = ChessEngine()
        self.clocks = ClockManager(clock=clock_fn)

        self.match_id = "none"
        self.state = "idle"  # idle | ready | running | paused | finished
        self.mode: str | None = None  # ai_vs_ai | human_vs_ai
        self.human_side: str | None = None
        self.configs: dict[str, PlayerConfig] = {}
        self.providers: dict[str, BaseProvider] = {}
        self.capabilities: dict[str, ReasoningCapabilities] = {}

        self.history: list[MoveRecord] = []
        self.events: list[dict[str, Any]] = []
        self.event_seq = 0
        self.chat: list[dict[str, Any]] = []
        self.chat_seq = 0
        self.reviews: list[dict[str, Any]] = []
        self.review_seq = 0
        self.review_token = 0
        self.review_task: asyncio.Task | None = None
        self._current_summary_id: str | None = None
        self.match_history: list[dict[str, Any]] = self.storage.load_match_history()

        self.turn_counter = 0
        self.turn_id = "t0"
        self.request_counter = 0
        self.active_side = "white"
        self.state_version = 0
        self.timeout_count: dict[str, int] = {"white": 0, "black": 0}
        self.timeout_events: list[dict[str, Any]] = []
        self.pending_timeout_notices: dict[str, list[str]] = {"white": [], "black": []}
        self.pending_timeout_events: dict[str, list[dict[str, Any]]] = {"white": [], "black": []}
        self.pending_reasoning_notices: dict[str, list[str]] = {"white": [], "black": []}
        self.reasoning_changes: list[dict[str, Any]] = []
        self.ai_contexts: dict[str, dict[str, Any] | None] = {"white": None, "black": None}
        self.ai_context_history: list[dict[str, Any]] = []
        self.event_history_log: list[dict[str, Any]] = []
        self._logged_timeout_notice_keys: set[str] = set()
        # Authoritative sequence of accepted moves and application-level turn
        # skips (timeout rule).  Used to recompute the expected FEN after every
        # accepted move and during restore/tamper verification.
        self.position_log: list[dict[str, Any]] = []
        # Chess-history full-move number, advanced after Black completes a
        # turn (move or timeout skip).  Kept separate from python-chess FEN
        # fullmove_number so a skipped Black turn still makes White's next
        # move move N+1 (fet4 §2.5).
        self.current_move_number: int = 1
        self._last_rejected_move: dict[str, str] = {}
        self.halted = False
        self.tamper_reason: str | None = None

        self.active_request: ActiveRequest | None = None
        self.ai_task: asyncio.Task | None = None
        self.ticker_task: asyncio.Task | None = None
        self.subscribers: list[asyncio.Queue] = []

        self.stats = MatchStats()
        self.result: dict[str, Any] | None = None
        self.status_text = "Configure players and time control to begin."
        self.last_warnings: list[str] = []
        self.rule_changes: list[str] = []
        self.error_state: str | None = None
        self.undo_count = 0
        self._last_clock_broadcast = 0.0
        self._stall_warned = False

        self._cancel_reason: str | None = None
        self._resubmit_notice: str | None = None
        self._lock = asyncio.Lock()
        self._closed = False
        self._started_wall: float | None = None

        # Runtime-configurable options (all genuinely wired to behavior below).
        self.options: dict[str, Any] = self.default_options()
        self.options["provider_retries"] = max_provider_retries
        self.options["invalid_retries"] = max_invalid_retries
        # If a non-default backoff tuple was injected, expose its base delay.
        if retry_backoff and retry_backoff != (0.5, 1.5, 3.0, 5.0):
            self.options["retry_delay_s"] = float(retry_backoff[0]) if retry_backoff else None
        self.last_activity: dict[str, Any] | None = None
        self.restored_from_disk = False
        self._restored_at: float | None = None

    # ================================================================ helpers
    @classmethod
    def default_options(cls) -> dict[str, Any]:
        return {
            "activity_panel": True,
            "ai_commentary": True,
            "post_game_reviews": True,
            "previous_match_memory": True,
            "undo": True,
            "memory_scope": "shared",
            "memory_budget_chars": DEFAULT_CONTEXT_CHARS,
            "time_warnings": True,
            "animations": True,
            "sound": False,
            "streaming": True,
            "provider_retries": 3,
            "invalid_retries": 5,
            "retry_delay_s": None,
        }

    @staticmethod
    def _side_title(side: str) -> str:
        return "White" if side == "white" else "Black"

    @staticmethod
    def _move_number_from_position_log(log: list[dict[str, Any]]) -> int:
        """Derive the next chess move number from accepted moves + skip events."""
        number = 1
        for item in log or []:
            kind = item.get("kind")
            side = str(item.get("color") or item.get("side") or "")
            if kind == "move" and side == "black":
                number += 1
            elif kind == "skip" and side == "black":
                number += 1
        return number

    @staticmethod
    def _parse_optional_timeout(name: str, raw: Any) -> float | None:
        if raw is None or raw == "":
            return None
        if isinstance(raw, bool) or not isinstance(raw, (int, float)):
            try:
                raw = float(raw)
            except (TypeError, ValueError):
                raise ConfigError(f"{name} must be a positive number of seconds or null")
        value = float(raw)
        if not math.isfinite(value) or value <= 0 or value > 3600:
            raise ConfigError(f"{name} must be a positive finite number up to 3600 seconds")
        return value

    def _is_ai(self, side: str) -> bool:
        cfg = self.configs.get(side)
        return cfg is not None and cfg.kind == "ai"

    def _player_name(self, side: str | None) -> str:
        if side is None:
            return "Draw"
        cfg = self.configs.get(side)
        if cfg is None:
            return self._side_title(side)
        if cfg.kind == "human":
            return cfg.display_name or "Human"
        return cfg.display_name or cfg.model or cfg.provider

    def _player_public(self, side: str) -> dict[str, Any]:
        cfg = self.configs.get(side)
        if cfg is None:
            return {"side": side, "kind": "unknown", "display_name": self._side_title(side)}
        data = cfg.public_dict()
        caps = self.capabilities.get(side)
        data["capabilities"] = caps.to_dict() if caps else None
        data["timeout_count"] = int(self.timeout_count.get(side, 0))
        return data

    @staticmethod
    def _iso_now() -> str:
        import datetime as _dt

        return _dt.datetime.now(_dt.timezone.utc).isoformat()

    def _bump_state_version_locked(self) -> int:
        self.state_version += 1
        return self.state_version

    def _scrub_prompt_locked(self, text: str) -> str:
        """Remove any configured API key / secret / filesystem path before prompting."""
        out = text or ""
        for cfg in self.configs.values():
            if cfg.api_key:
                out = out.replace(cfg.api_key, "[REDACTED]")
        return sanitize_prompt_text(out)

    def _halt_tamper_locked(self, reason: str, details: dict[str, Any] | None = None) -> None:
        """CRITICAL TAMPER_DETECTED: halt the match and surface the error."""
        self.halted = True
        self.tamper_reason = reason
        self.error_state = f"CRITICAL TAMPER_DETECTED: {reason}"
        self.state = "halted"
        try:
            if self.clocks.started and not self.clocks.paused:
                self.clocks.stop()
        except Exception:  # noqa: BLE001
            pass
        active = self.active_request
        if active is not None and active.task is not None and not active.task.done():
            active.task.cancel()
        self.active_request = None
        task = self.ai_task
        if task is not None and not task.done() and task is not asyncio.current_task():
            task.cancel()
        self.ai_task = None
        payload = {
            "event": "CRITICAL TAMPER_DETECTED",
            "level": "CRITICAL",
            "reason": reason,
            "match_id": self.match_id,
            "timestamp": self._iso_now(),
            "details": details or {},
        }
        try:
            self._emit("TAMPER_DETECTED", payload, persist=False, broadcast=True)
        except Exception:  # noqa: BLE001
            pass
        try:
            self.storage.write_tamper_alert(reason, payload)
        except Exception:  # noqa: BLE001
            pass
        try:
            self._persist_state_locked()
        except Exception:  # noqa: BLE001
            pass

    def _verify_integrity_locked(self) -> bool:
        """Recompute FEN from moves + skip events and compare to the board."""
        try:
            expected = ChessEngine.replay_position_log(self.position_log)
        except Exception as exc:  # noqa: BLE001
            try:
                expected_alt = ChessEngine.replay_fen(self.history)
            except Exception:
                expected_alt = None
            if expected_alt is not None and expected_alt == self.engine.fen():
                return True
            self._halt_tamper_locked(f"move history replay failed: {exc}")
            return False
        actual = self.engine.fen()
        if expected != actual:
            self._halt_tamper_locked(
                "Authoritative board FEN does not match the replayed move history.",
                {"expected_fen": expected, "actual_fen": actual},
            )
            return False
        return True

    def verify_integrity(self) -> bool:
        """Public integrity/tamper check (also verifies the move audit chain)."""
        if not self._verify_integrity_locked():
            return False
        ok, err, _entries = self.storage.verify_move_audit_chain()
        if not ok:
            self._halt_tamper_locked(f"move_audit.jsonl chain verification failed: {err}")
            return False
        return True

    def record_cheat_attempt(
        self,
        *,
        actor: str,
        route: str,
        method: str = "POST",
        reason: str = "unauthorized state mutation attempt",
        payload: Any = None,
    ) -> dict[str, Any]:
        """Audit and reject an unauthorized AI/control request."""
        excerpt = ""
        try:
            if payload is not None:
                excerpt = json.dumps(payload, ensure_ascii=False, default=str)[:400]
        except Exception:  # noqa: BLE001
            excerpt = str(payload)[:400]
        detail = {
            "event": "CHEAT_ATTEMPT",
            "actor": str(actor or "unknown")[:40],
            "route": str(route)[:200],
            "method": str(method)[:10],
            "reason": str(reason)[:300],
            "payload_excerpt": excerpt,
            "match_id": self.match_id,
            "timestamp": self._iso_now(),
        }
        self._emit("CHEAT_ATTEMPT", detail, persist=False, broadcast=False)
        return detail

    def _append_move_audit_locked(
        self,
        record: MoveRecord,
        *,
        side: str,
        raw_response: str,
    ) -> dict[str, Any] | None:
        ok, err, _entries = self.storage.verify_move_audit_chain()
        if not ok:
            self._halt_tamper_locked(f"move_audit.jsonl chain verification failed before append: {err}")
            return None
        entry = self.storage.append_move_audit(
            {
                "match_id": self.match_id,
                "player": side,
                "raw_response": (raw_response or "")[:20000],
                "parsed_move": record.uci,
                "fen_before": record.fen_before,
                "fen_after": record.fen_after,
                "timestamp": self._iso_now(),
            }
        )
        if entry is None:
            if self.storage.move_audit_last_error:
                self._halt_tamper_locked(f"move_audit.jsonl chain error: {self.storage.move_audit_last_error}")
                return None
            self._emit(
                "move_audit_write_failed",
                {"message": self.storage.last_error or "could not append move_audit.jsonl"},
                broadcast=False,
            )
        return entry

    # ================================================================ options
    _BOOL_OPTIONS = (
        "activity_panel",
        "ai_commentary",
        "post_game_reviews",
        "previous_match_memory",
        "undo",
        "time_warnings",
        "animations",
        "sound",
        "streaming",
    )

    def _validate_options_patch(self, payload: Any) -> dict[str, Any]:
        if not isinstance(payload, dict):
            raise GameError("options must be an object", code="invalid_config", status=422)
        allowed = set(self.default_options().keys())
        unknown = sorted(k for k in payload if k not in allowed)
        if unknown:
            raise GameError(
                f"Unknown option(s): {', '.join(unknown)}",
                code="invalid_config",
                status=422,
            )
        out: dict[str, Any] = {}
        for key in self._BOOL_OPTIONS:
            if key in payload:
                val = payload[key]
                if not isinstance(val, bool):
                    raise GameError(f"Option {key!r} must be true or false", code="invalid_config", status=422)
                out[key] = val
        if "memory_scope" in payload:
            scope = str(payload["memory_scope"]).strip().lower()
            if scope not in ("shared", "isolated"):
                raise GameError("memory_scope must be 'shared' or 'isolated'", code="invalid_config", status=422)
            out["memory_scope"] = scope
        if "memory_budget_chars" in payload:
            raw = payload["memory_budget_chars"]
            if isinstance(raw, bool) or not isinstance(raw, (int, float, str)):
                raise GameError("memory_budget_chars must be an integer", code="invalid_config", status=422)
            try:
                value = int(raw)
            except (TypeError, ValueError):
                raise GameError("memory_budget_chars must be an integer", code="invalid_config", status=422)
            if value < MIN_CONTEXT_CHARS or value > MAX_CONTEXT_CHARS:
                raise GameError(
                    f"memory_budget_chars must be between {MIN_CONTEXT_CHARS} and {MAX_CONTEXT_CHARS}",
                    code="invalid_config",
                    status=422,
                )
            out["memory_budget_chars"] = value
        if "provider_retries" in payload:
            raw = payload["provider_retries"]
            if isinstance(raw, bool):
                raise GameError("provider_retries must be an integer 0-10", code="invalid_config", status=422)
            try:
                value = int(raw)
            except (TypeError, ValueError):
                raise GameError("provider_retries must be an integer 0-10", code="invalid_config", status=422)
            if value < 0 or value > 10:
                raise GameError("provider_retries must be between 0 and 10", code="invalid_config", status=422)
            out["provider_retries"] = value
        if "invalid_retries" in payload:
            raw = payload["invalid_retries"]
            if isinstance(raw, bool):
                raise GameError("invalid_retries must be an integer 0-10", code="invalid_config", status=422)
            try:
                value = int(raw)
            except (TypeError, ValueError):
                raise GameError("invalid_retries must be an integer 0-10", code="invalid_config", status=422)
            if value < 0 or value > 10:
                raise GameError("invalid_retries must be between 0 and 10", code="invalid_config", status=422)
            out["invalid_retries"] = value
        if "retry_delay_s" in payload:
            raw = payload["retry_delay_s"]
            if raw is None or raw == "":
                out["retry_delay_s"] = None
            else:
                if isinstance(raw, bool):
                    raise GameError("retry_delay_s must be a number 0-60 or null", code="invalid_config", status=422)
                try:
                    value = float(raw)
                except (TypeError, ValueError):
                    raise GameError("retry_delay_s must be a number 0-60 or null", code="invalid_config", status=422)
                if not math.isfinite(value) or value < 0 or value > 60:
                    raise GameError("retry_delay_s must be between 0 and 60 seconds", code="invalid_config", status=422)
                out["retry_delay_s"] = value
        return out

    def _apply_options_locked(self, updates: dict[str, Any]) -> None:
        for key, value in updates.items():
            self.options[key] = value
        if "provider_retries" in updates:
            self.max_provider_retries = int(updates["provider_retries"])
        if "invalid_retries" in updates:
            self.max_invalid_retries = int(updates["invalid_retries"])
        if "retry_delay_s" in updates:
            delay = updates["retry_delay_s"]
            if delay is None:
                self.retry_backoff = (0.5, 1.5, 3.0, 5.0)
            else:
                base = float(delay)
                self.retry_backoff = (base, base * 2.0, base * 4.0, base * 8.0)
        if "streaming" in updates:
            for cfg in self.configs.values():
                if cfg.kind == "ai":
                    cfg.stream = bool(updates["streaming"])
        # Keep options persisted alongside the session.
        self._persist_session_locked()

    async def update_options(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Validate and apply genuinely wired runtime options."""
        async with self._lock:
            updates = self._validate_options_patch(payload)
            if not updates:
                return self.get_state()
            self._apply_options_locked(updates)
            self._emit(
                "options_changed",
                {"options": dict(self.options), "changed": updates},
                persist=True,
            )
            return self.get_state()

    # =============================================================== activity
    def _activity_payload_locked(self, active: ActiveRequest | None = None, *, stage: str | None = None) -> dict[str, Any]:
        active = active or self.active_request
        now_mono = self._clock_fn()
        if active is None:
            base = dict(self.last_activity or {})
            if stage:
                base["stage"] = stage
                base["done"] = stage in ("completed", "error", "cancelled", "finished")
            return base
        elapsed_s = round(max(0.0, now_mono - active.started_at_mono), 3) if self.state == "running" else None
        return {
            "request_id": active.request_id,
            "turn_id": active.turn_id,
            "side": active.side,
            "attempt": active.attempt,
            "model": active.model,
            "provider": active.provider,
            "reasoning_effort": active.reasoning_effort,
            "stage": stage or active.stage,
            "streaming": active.streaming,
            "started_at": active.started_wall or time.time(),
            "elapsed_s": elapsed_s,
            "ttft_ms": active.ttft_ms,
            "chunks": active.chunks,
            "reasoning_chunks": active.reasoning_chunks,
            "content_chars": active.content_chars,
            "reasoning_chars": active.reasoning_chars,
            "reasoning_exposed": active.reasoning_exposed,
            "reasoning_available": active.reasoning_exposed,
            "content_preview": active.content_preview[-4000:],
            "reasoning_text": active.reasoning_preview[-8000:],
            "updated_at": active.updated_at or time.time(),
            "done": False,
            "note": (
                "Reasoning text is shown only when the provider actually exposes it."
                if not active.reasoning_exposed
                else "Provider-exposed reasoning/activity output."
            ),
        }

    def _publish_activity_locked(self, active: ActiveRequest | None = None, *, stage: str | None = None, **extra: Any) -> None:
        payload = self._activity_payload_locked(active, stage=stage)
        payload.update(extra)
        if stage in ("completed", "error", "cancelled", "finished"):
            payload["done"] = True
        self.last_activity = dict(payload)
        if self.options.get("activity_panel", True):
            try:
                self._broadcast({"type": "activity", "activity": payload, "match_id": self.match_id})
            except Exception:  # noqa: BLE001
                pass

    def _finalize_activity_locked(self, active: ActiveRequest | None, stage: str, **extra: Any) -> None:
        """Publish a terminal/error/cancel activity snapshot and audit it."""
        if active is None:
            return
        payload = self._activity_payload_locked(active, stage=stage)
        payload.update(extra)
        payload["done"] = stage in ("completed", "error", "cancelled", "finished")
        payload["updated_at"] = time.time()
        self.last_activity = dict(payload)
        if self.options.get("activity_panel", True):
            try:
                self._broadcast({"type": "activity", "activity": payload, "match_id": self.match_id})
            except Exception:  # noqa: BLE001
                pass
        try:
            self._emit("ai_activity", payload, persist=False, broadcast=False)
        except Exception:  # noqa: BLE001
            pass

    def _on_provider_stream(
        self,
        request_id: str,
        side: str,
        kind: str,
        text: str,
        meta: dict[str, Any] | None = None,
    ) -> None:
        """Sync callback invoked by providers for real exposed output deltas."""
        active = self.active_request
        if active is None or active.request_id != request_id or active.side != side:
            return
        if self.state != "running" or self.turn_id != active.turn_id or self.active_side != side:
            return
        meta = meta or {}
        now = self._clock_fn()
        old_stage = active.stage
        if active.first_output_mono is None:
            active.first_output_mono = now
            active.ttft_ms = round(max(0.0, now - active.started_at_mono) * 1000.0, 1)
        active.updated_at = time.time()
        piece = text if isinstance(text, str) else str(text or "")
        if kind == "reasoning":
            active.stage = "reasoning_stream"
            if piece:
                active.reasoning_preview = (active.reasoning_preview + piece)[-8000:]
                active.reasoning_chars += len(piece)
                active.reasoning_chunks += 1
                active.reasoning_exposed = True
        elif kind == "content":
            active.stage = "content_stream"
            if piece:
                active.content_preview = (active.content_preview + piece)[-4000:]
                active.content_chars += len(piece)
                active.chunks += 1
        elif kind == "status":
            active.stage = piece or active.stage
        payload = self._activity_payload_locked(active)
        self.last_activity = dict(payload)
        if self.options.get("activity_panel", True):
            try:
                self._broadcast({"type": "activity", "activity": payload, "match_id": self.match_id})
            except Exception:  # noqa: BLE001
                pass
        if active.stage != old_stage:
            try:
                self._emit(
                    "ai_activity",
                    {
                        "side": side,
                        "request_id": request_id,
                        "stage": active.stage,
                        "reasoning_exposed": active.reasoning_exposed,
                        "chunks": active.chunks,
                        "reasoning_chunks": active.reasoning_chunks,
                    },
                    persist=False,
                    broadcast=False,
                )
            except Exception:  # noqa: BLE001
                pass

    # ============================================================ subscription
    def subscribe(self) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=200)
        self.subscribers.append(q)
        return q

    def unsubscribe(self, q: asyncio.Queue) -> None:
        try:
            self.subscribers.remove(q)
        except ValueError:
            pass

    def _broadcast(self, message: dict[str, Any]) -> None:
        for q in list(self.subscribers):
            if q.full():
                try:
                    q.get_nowait()
                except asyncio.QueueEmpty:
                    pass
            try:
                q.put_nowait(message)
            except asyncio.QueueFull:
                pass

    # ================================================================= events
    def _canonical_event_types(self, event_type: str, data: dict[str, Any]) -> list[str]:
        """Map internal events to the documented application event-history types."""
        if event_type == "game_started":
            return ["GAME_START"]
        if event_type == "MOVE_TIMEOUT":
            return ["MOVE_TIMEOUT"]
        if event_type in ("MOVE_TIMEOUT_SKIP", "turn_skipped"):
            return ["TURN_SKIPPED"]
        if event_type in ("move_rejected", "ILLEGAL_MOVE"):
            return ["ILLEGAL_MOVE_REJECTED"]
        if event_type == "player_changed":
            types: list[str] = []
            if data.get("provider_changed", True):
                types.append("PROVIDER_SWAP")
            if data.get("model_changed"):
                types.append("MODEL_SWAP")
            if data.get("api_key_changed"):
                types.append("API_KEY_ROTATED")
            return types or ["PROVIDER_SWAP"]
        if event_type == "REASONING_CHANGE":
            return ["REASONING_CHANGE"]
        if event_type == "clock_changed":
            return ["RULE_CHANGE"]
        if event_type == "game_paused":
            return ["MATCH_PAUSED"]
        if event_type == "game_resumed":
            return ["MATCH_RESUMED"]
        if event_type == "undo":
            return ["HUMAN_UNDO"]
        if event_type == "timeout":
            return ["TOTAL_TIME_EXPIRED"] if data.get("channel") == "total" else []
        if event_type == "game_over":
            return ["GAME_END"]
        if event_type == "chat":
            return ["COMMENT"]
        if event_type == "review":
            return ["REVIEW_POSTED"]
        if event_type == "TAMPER_DETECTED":
            return ["TAMPER_ALERT"]
        if event_type in ("CANCELLATION", "request_cancelled", "ai_request_cancelled"):
            return ["CANCELLATION"]
        if event_type in ("provider_error", "PROVIDER_ERROR"):
            return ["PROVIDER_ERROR"]
        if event_type in ("provider_retry", "PROVIDER_RETRY", "ai_retry_requested"):
            return ["PROVIDER_RETRY"]
        return []

    def _create_provider(self, pconf: ProviderConfig) -> BaseProvider:
        """Instantiate a provider and bind the forensic provider_calls.jsonl sink."""
        provider = self.provider_factory(pconf)
        binder = getattr(provider, "bind_call_sink", None)
        if callable(binder):
            binder(self.storage.append_provider_call)
        else:
            try:
                provider.call_sink = self.storage.append_provider_call
            except Exception:  # noqa: BLE001
                pass
        return provider

    def _record_event_history_locked(self, event_type: str, data: dict[str, Any]) -> None:
        if not self.match_id or self.match_id == "none":
            return
        for canonical in self._canonical_event_types(event_type, data):
            side = data.get("side") or data.get("player") or data.get("actor") or None
            if isinstance(side, str) and side not in ("white", "black", "human", "ai"):
                side = None
            entry = {
                "match_id": self.match_id,
                "event_type": canonical,
                "source_event": event_type,
                "side": side,
                "player": data.get("player") or data.get("side") or data.get("actor"),
                "turn_id": data.get("turn_id") or self.turn_id,
                "move_number": data.get("move_number") or self.engine.fullmove_number(),
                "previous_state_version": data.get("previous_state_version", self.state_version),
                "resulting_state_version": data.get("state_version", self.state_version),
                "reason": data.get("reason") or data.get("message") or "",
                "details": dict(data),
                "board_fen_at_event": self.engine.fen(),
                "board_changed": False,
                "chess_move_executed": False,
                "timestamp": data.get("timestamp") or self._iso_now(),
            }
            saved = self.storage.append_event_history(entry)
            if saved is not None:
                self.event_history_log.append(saved)
                if len(self.event_history_log) > 1000:
                    del self.event_history_log[:-1000]

    def _emit(
        self,
        event_type: str,
        data: dict[str, Any] | None = None,
        *,
        persist: bool = False,
        broadcast: bool = True,
    ) -> dict[str, Any]:
        self.event_seq += 1
        event = {
            "seq": self.event_seq,
            "type": event_type,
            "ts": time.time(),
            "match_id": self.match_id,
            "data": data or {},
        }
        self.events.append(event)
        if len(self.events) > 4000:
            del self.events[:1000]
        self.storage.append_audit(event)
        try:
            self._record_event_history_locked(event_type, event["data"])
        except Exception as exc:  # noqa: BLE001 - history logging must not crash gameplay
            logger.warning("Event history append failed: %s: %s", type(exc).__name__, exc)
        if persist:
            self._persist_state_locked()
        if broadcast:
            self._broadcast({"type": "event", "event": event, "state": self.get_state()})
        return event

    def _persist_state_locked(self) -> None:
        try:
            saved = self.storage.save_state(self.get_state(include_events=True, recent_events=100))
            if not saved:
                logger.warning(
                    "Chess Arena could not persist game state: %s",
                    self.storage.last_error or "unknown storage error",
                )
        except Exception as exc:  # noqa: BLE001 - persistence must never break gameplay
            logger.warning("Chess Arena state persistence failed: %s: %s", type(exc).__name__, exc)

    def _persist_session_locked(self) -> None:
        try:
            saved = self.storage.save_session(
                {
                    "match_id": self.match_id,
                    "mode": self.mode,
                    "state": self.state,
                    "human_side": self.human_side,
                    "white": self.configs["white"].public_dict() if "white" in self.configs else None,
                    "black": self.configs["black"].public_dict() if "black" in self.configs else None,
                    "capabilities": {
                        side: caps.to_dict() for side, caps in self.capabilities.items()
                    },
                    "clock": self.clocks.snapshot(self._clock_fn()),
                    "rule_changes": list(self.rule_changes),
                    "options": dict(self.options),
                    "reviews": [dict(r) for r in self.reviews],
                    "timeout_count": dict(self.timeout_count),
                    "timeout_events": [dict(e) for e in self.timeout_events],
                    "reasoning_changes": [dict(r) for r in self.reasoning_changes],
                }
            )
            if not saved:
                logger.warning(
                    "Chess Arena could not persist session: %s",
                    self.storage.last_error or "unknown storage error",
                )
        except Exception as exc:  # noqa: BLE001
            logger.warning("Chess Arena session persistence failed: %s: %s", type(exc).__name__, exc)

    # ================================================================== state
    def get_state(self, *, include_events: bool = True, recent_events: int = 50) -> dict[str, Any]:
        now = self._clock_fn()
        active = self.active_request
        thinking_elapsed = None
        if active is not None and self.state == "running":
            thinking_elapsed = round(max(0.0, now - active.started_at_mono), 2)
        outcome = self.engine.outcome()
        state = {
            "match_id": self.match_id,
            "state": self.state,
            "mode": self.mode,
            "human_side": self.human_side,
            "active_side": self.active_side,
            "turn_id": self.turn_id,
            "turn_number": (len(self.history) // 2) + 1,
            "fen": self.engine.fen(),
            "turn": self.engine.turn(),
            "legal_moves": self.engine.legal_moves_uci()
            if self.state in ("ready", "running", "paused")
            else [],
            "in_check": self.engine.in_check(),
            "status_text": self.status_text,
            "timeout_count": dict(self.timeout_count),
            "timeout_counts": dict(self.timeout_count),
            "timeout_events": [dict(e) for e in self.timeout_events[-50:]],
            "position_log": [dict(item) for item in self.position_log],
            "current_move_number": self.current_move_number,
            "reasoning_changes": [dict(r) for r in self.reasoning_changes[-50:]],
            "halted": self.halted,
            "tamper_reason": self.tamper_reason,
            "state_version": self.state_version,
            "players": {
                "white": self._player_public("white"),
                "black": self._player_public("black"),
            },
            "clock": self.clocks.snapshot(now),
            "history": [rec.to_dict() for rec in self.history],
            "chess_history": [rec.to_dict() for rec in self.history],
            "event_history": [dict(e) for e in self.event_history_log[-100:]],
            "ai_contexts": {
                "white": self.ai_contexts.get("white"),
                "black": self.ai_contexts.get("black"),
            },
            "ai_context_history": [dict(c) for c in self.ai_context_history[-12:]],
            "captured": self.engine.capture_ledger(self.history),
            "chat": [dict(m) for m in self.chat[-50:]],
            "reviews": [dict(r) for r in self.reviews],
            "history_count": len(self.match_history),
            "warnings": list(self.last_warnings),
            "rule_changes": list(self.rule_changes[-10:]),
            "thinking": active is not None and self.state == "running",
            "thinking_side": active.side if active is not None else None,
            "thinking_elapsed_s": thinking_elapsed,
            "active_request": (
                {
                    "request_id": active.request_id,
                    "turn_id": active.turn_id,
                    "side": active.side,
                    "attempt": active.attempt,
                    "model": active.model,
                    "provider": active.provider,
                    "reasoning_effort": active.reasoning_effort,
                    "stage": active.stage,
                    "streaming": active.streaming,
                }
                if active is not None
                else None
            ),
            "activity": self._activity_payload_locked() if active is not None else (dict(self.last_activity) if self.last_activity else None),
            "options": dict(self.options),
            "memory": {
                "count": len(self.match_history),
                "enabled": bool(self.options.get("previous_match_memory", True)),
                "scope": self.options.get("memory_scope", "shared"),
                "budget_chars": int(self.options.get("memory_budget_chars", DEFAULT_CONTEXT_CHARS)),
            },
            "storage": self.storage.status(),
            "error_state": self.error_state,
            "result": self.result,
            "stats": self.stats.to_dict(),
            "undo_count": self.undo_count,
            "can_undo": self._can_undo(),
            "can_resign": self.mode == "human_vs_ai" and self.state in ("running", "paused"),
            "can_retry_ai": self._can_retry_ai(),
            "outcome": outcome.to_dict(),
            "restored_from_disk": self.restored_from_disk,
            "event_seq": self.event_seq,
        }
        if include_events:
            state["events"] = self.events[-recent_events:]
        return state

    def _can_undo(self) -> bool:
        if not self.options.get("undo", True):
            return False
        if self.mode != "human_vs_ai" or self.human_side is None:
            return False
        if self.state not in ("running", "paused", "finished"):
            return False
        return any(rec.color == self.human_side for rec in self.history)

    def _can_retry_ai(self) -> bool:
        if self.state != "running":
            return False
        if not self._is_ai(self.active_side):
            return False
        if self.ai_task is not None and not self.ai_task.done():
            return False
        return self.error_state is not None

    # ============================================================ game config
    async def new_game(
        self,
        white: dict[str, Any] | PlayerConfig,
        black: dict[str, Any] | PlayerConfig,
        clock: dict[str, Any] | None = None,
        options: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Validate configuration, create providers and prepare a new match."""
        async with self._lock:
            validated_options = self._validate_options_patch(options or {}) if options else {}
            new_options = {**self.options, **validated_options}
            default_stream = bool(new_options.get("streaming", True))
            # Validate the new configuration first; only tear down the current
            # match once the replacement is known to be valid.
            try:
                white_cfg = self._parse_player("white", white, default_stream=default_stream)
                black_cfg = self._parse_player("black", black, default_stream=default_stream)
            except ConfigError as exc:
                raise GameError(str(exc), code="invalid_config", status=422)
            if white_cfg.kind == "human" and black_cfg.kind == "human":
                raise GameError(
                    "Human vs Human is not supported by this build. Choose AI vs AI or Human vs AI.",
                    code="invalid_config",
                    status=422,
                )
            clock = clock or {}
            try:
                total, move = validate_clock_config(clock.get("total_limit"), clock.get("move_limit"))
            except ClockConfigError as exc:
                raise GameError(str(exc), code="invalid_config", status=422)

            new_providers: dict[str, BaseProvider] = {}
            new_caps: dict[str, ReasoningCapabilities] = {}
            try:
                for side, cfg in (("white", white_cfg), ("black", black_cfg)):
                    if cfg.kind != "ai":
                        continue
                    pconf = resolve_provider_config(
                        {
                            "provider": cfg.provider,
                            "base_url": cfg.base_url,
                            "api_key": cfg.api_key,
                            "model": cfg.model,
                            "reasoning_effort": cfg.reasoning_effort,
                            "temperature": cfg.temperature,
                            "max_tokens": cfg.max_tokens,
                            "manual_reasoning_levels": cfg.manual_reasoning_levels,
                            "manual_reasoning_parameter": cfg.manual_reasoning_parameter,
                            "stream": cfg.stream,
                            "connect_timeout": cfg.connect_timeout,
                            "header_timeout": cfg.header_timeout,
                            "first_token_timeout": cfg.first_token_timeout,
                            "idle_timeout": cfg.idle_timeout,
                        }
                    )
                    provider = self._create_provider(pconf)
                    # Resolve a default model when the provider can supply one
                    # (especially Colab tunnels where no model choice is forced).
                    if not pconf.model:
                        try:
                            models = await provider.list_models()
                        except ProviderError as exc:
                            raise GameError(
                                f"{self._side_title(side)} provider error: {exc.message}",
                                code="invalid_config",
                                status=422,
                            )
                        if not models:
                            raise GameError(
                                f"{self._side_title(side)} provider reported no available models.",
                                code="invalid_config",
                                status=422,
                            )
                        pconf.model = models[0].id
                    cfg.provider = pconf.provider
                    cfg.base_url = pconf.base_url
                    cfg.api_key = pconf.api_key
                    cfg.model = pconf.model
                    cfg.stream = pconf.stream
                    cfg.connect_timeout = pconf.connect_timeout
                    cfg.header_timeout = pconf.header_timeout
                    cfg.first_token_timeout = pconf.first_token_timeout
                    cfg.idle_timeout = pconf.idle_timeout
                    cfg.display_name = cfg.display_name or cfg.model
                    caps = await provider.detect_capabilities(pconf.model)
                    try:
                        choice = validate_effort_choice(cfg.reasoning_effort, caps)
                    except ValueError as exc:
                        raise GameError(
                            f"{self._side_title(side)}: {exc}",
                            code="invalid_config",
                            status=422,
                        )
                    cfg.reasoning_effort = choice
                    new_providers[side] = provider
                    new_caps[side] = caps
            except Exception:
                for p in new_providers.values():
                    await p.close()
                raise

            # Commit the new configuration: tear down the previous match now.
            await self._teardown_locked()
            self.providers = new_providers
            self.capabilities = new_caps
            self.configs = {"white": white_cfg, "black": black_cfg}
            self.human_side = "white" if white_cfg.kind == "human" else ("black" if black_cfg.kind == "human" else None)
            self.mode = "human_vs_ai" if self.human_side else "ai_vs_ai"
            self.match_id = uuid.uuid4().hex[:12]
            self.engine.reset()
            self.clocks = ClockManager(total_limit=total, move_limit=move, clock=self._clock_fn)
            self.history = []
            self.position_log = []
            self.current_move_number = 1
            self._last_rejected_move = {}
            self.state_version = 0
            self.timeout_count = {"white": 0, "black": 0}
            self.timeout_events = []
            self.pending_timeout_notices = {"white": [], "black": []}
            self.pending_timeout_events = {"white": [], "black": []}
            self.pending_reasoning_notices = {"white": [], "black": []}
            self.reasoning_changes = []
            self.ai_contexts = {"white": None, "black": None}
            self.ai_context_history = []
            self.event_history_log = []
            self._logged_timeout_notice_keys = set()
            self.halted = False
            self.tamper_reason = None
            self.events = []
            self.event_seq = 0
            self.chat = []
            self.chat_seq = 0
            self._cancel_review_task_locked()
            self.reviews = []
            self.review_seq = 0
            self._current_summary_id = None
            self.turn_counter = 0
            self.turn_id = "t0"
            self.request_counter = 0
            self.active_side = "white"
            self.active_request = None
            self.result = None
            self.error_state = None
            self.last_warnings = []
            self.rule_changes = []
            self.undo_count = 0
            self._stall_warned = False
            self._started_wall = None
            self.last_activity = None
            self.restored_from_disk = False
            self.options = new_options
            self.max_provider_retries = int(self.options.get("provider_retries", self.max_provider_retries))
            self.max_invalid_retries = int(self.options.get("invalid_retries", self.max_invalid_retries))
            if validated_options.get("retry_delay_s") is not None:
                base = float(validated_options["retry_delay_s"])
                self.retry_backoff = (base, base * 2.0, base * 4.0, base * 8.0)
            elif "retry_delay_s" in validated_options:
                self.retry_backoff = (0.5, 1.5, 3.0, 5.0)
            self.state = "ready"
            self.status_text = "Ready. Press Start Game."
            self.stats = MatchStats()
            for side in ("white", "black"):
                cfg = self.configs[side]
                ps = self.stats.for_side(side)
                ps.model = cfg.model if cfg.kind == "ai" else "Human"
                ps.provider = cfg.provider if cfg.kind == "ai" else "human"
                ps.reasoning_effort = cfg.reasoning_effort if cfg.kind == "ai" else "human"
            self._persist_session_locked()
            self._emit(
                "game_configured",
                {
                    "match_id": self.match_id,
                    "mode": self.mode,
                    "white": self._player_public("white"),
                    "black": self._player_public("black"),
                    "clock": self.clocks.snapshot(),
                    "options": dict(self.options),
                },
                persist=True,
            )
            return self.get_state()

    def _parse_player(
        self,
        side: str,
        data: dict[str, Any] | PlayerConfig,
        *,
        default_stream: bool = True,
    ) -> PlayerConfig:
        if isinstance(data, PlayerConfig):
            return data
        if not isinstance(data, dict):
            raise ConfigError(f"{side} player configuration must be an object")
        kind = str(data.get("kind") or "ai").strip().lower()
        if kind not in ("human", "ai"):
            raise ConfigError(f"{side} player kind must be 'human' or 'ai'")
        if kind == "human":
            return PlayerConfig(
                side=side,
                kind="human",
                display_name=str(data.get("display_name") or "Human"),
            )
        payload = dict(data)
        if "stream" not in payload:
            payload["stream"] = default_stream
        pconf = resolve_provider_config(payload)
        generation_timeout = self._parse_optional_timeout("generation_timeout", data.get("generation_timeout"))
        return PlayerConfig(
            side=side,
            kind="ai",
            provider=pconf.provider,
            base_url=pconf.base_url,
            api_key=pconf.api_key,
            model=pconf.model,
            reasoning_effort=pconf.reasoning_effort,
            temperature=pconf.temperature,
            max_tokens=pconf.max_tokens,
            manual_reasoning_levels=pconf.manual_reasoning_levels,
            manual_reasoning_parameter=pconf.manual_reasoning_parameter,
            display_name=(str(data.get("display_name")).strip() if data.get("display_name") else None),
            stream=pconf.stream,
            generation_timeout=generation_timeout,
            connect_timeout=pconf.connect_timeout,
            header_timeout=pconf.header_timeout,
            first_token_timeout=pconf.first_token_timeout,
            idle_timeout=pconf.idle_timeout,
        )

    # ================================================================= start
    async def start(self) -> dict[str, Any]:
        async with self._lock:
            if self.state == "running":
                raise GameError("Game is already running.", code="invalid_state", status=409)
            if self.state == "paused":
                raise GameError("Game is paused; resume instead.", code="invalid_state", status=409)
            if self.state != "ready":
                raise GameError("Configure a game before starting.", code="invalid_state", status=409)
            self.state = "running"
            self._started_wall = time.time()
            self.stats.started_at = self._started_wall
            self.result = None
            self.error_state = None
            self.turn_counter = 1
            self.turn_id = "t1"
            self.active_side = "white"
            self._bump_state_version_locked()
            self.last_warnings = []
            self.last_activity = None
            self.clocks.start()
            self._stall_warned = False
            if self._is_ai("white"):
                self.status_text = f"White ({self._player_name('white')}) is thinking…"
            else:
                self.status_text = "White (Human) to move."
            self._emit(
                "game_started",
                {
                    "match_id": self.match_id,
                    "mode": self.mode,
                    "white": self._player_name("white"),
                    "black": self._player_name("black"),
                    "clock": self.clocks.snapshot(),
                },
                persist=True,
            )
            self._ensure_ticker_locked()
            if self._is_ai("white"):
                self._schedule_ai_turn()
            return self.get_state()

    # ============================================================ human move
    async def play_human_move(self, move_text: str, promotion: str | None = None) -> dict[str, Any]:
        async with self._lock:
            self._restored_guard()
            if self.halted:
                raise GameError(
                    "Game halted after CRITICAL TAMPER_DETECTED.", code="tamper_halted", status=409
                )
            if not self._verify_integrity_locked():
                raise GameError(
                    "CRITICAL TAMPER_DETECTED: board does not match replayed history.",
                    code="tamper_detected",
                    status=500,
                )
            if self.mode != "human_vs_ai" or self.human_side is None:
                raise GameError("There is no human player in this game.", code="forbidden", status=403)
            if self.state == "paused":
                raise GameError("Game is paused. Resume before moving.", code="invalid_state", status=409)
            if self.state != "running":
                raise GameError("Game is not running.", code="invalid_state", status=409)
            if self.active_side != self.human_side:
                self._emit(
                    "CHEAT_ATTEMPT",
                    {
                        "event": "CHEAT_ATTEMPT",
                        "actor": "human",
                        "route": "controller:play_human_move",
                        "reason": "wrong-turn move attempt",
                        "match_id": self.match_id,
                        "timestamp": self._iso_now(),
                    },
                    broadcast=False,
                )
                raise GameError("It is not your turn.", code="not_your_turn", status=409)
            move, err = validate_human_move(self.engine.board, move_text, promotion)
            if move is None:
                self._emit(
                    "move_rejected",
                    {
                        "side": self.human_side,
                        "actor": "human",
                        "proposed": str(move_text)[:40],
                        "error": err,
                        "error_kind": "illegal",
                        "attempt": 1,
                    },
                    broadcast=True,
                )
                self._emit(
                    "ILLEGAL_MOVE",
                    {
                        "event": "ILLEGAL_MOVE",
                        "player": self.human_side,
                        "actor": "human",
                        "attempt": 1,
                        "proposed": str(move_text)[:80],
                        "error": err,
                        "timestamp": self._iso_now(),
                    },
                    broadcast=False,
                )
                raise GameError(err or "Illegal move", code="illegal_move", status=400)
            # Atomic acceptance-vs-timeout resolution: a move arriving after
            # the authoritative monotonic deadline loses to the timeout/skip.
            now = self._clock_fn()
            if self.clocks.is_total_expired(now):
                self._handle_total_timeout_locked(now)
                raise GameError("Total match time expired.", code="timeout_total", status=409)
            if self.clocks.is_move_expired(now):
                self._handle_move_timeout_locked(self.human_side, now)
                raise GameError(
                    "Move time expired — your turn was skipped.",
                    code="timeout_skipped",
                    status=409,
                )
            record = self._commit_move_locked(
                move,
                actor="human",
                comment="",
                latency_ms=None,
                reasoning_effort=None,
                turn_id=self.turn_id,
                warnings=list(self.last_warnings),
            )
            return record.to_dict()

    # ======================================================= AI move proposal API
    async def submit_ai_move_proposal(
        self,
        move_text: Any,
        comment: Any = "",
        *,
        request_id: str | None = None,
        turn_id: str | None = None,
        state_version: int | None = None,
    ) -> dict[str, Any]:
        """Authoritative single-channel AI (or programmatic agent) move proposal.

        This is the only mutation path an untrusted AI agent may invoke: a
        strict-UCI move proposal for the AI side that is currently to move.
        Everything else (clock, undo, rules, board/FEN injection, commands)
        is rejected with CHEAT_ATTEMPT.  The move still passes the full trusted
        validator + atomic deadline + hash-chained audit in ``_commit_move_locked``.
        """
        async with self._lock:
            self._restored_guard()
            if self.halted:
                raise GameError(
                    "Game halted after CRITICAL TAMPER_DETECTED.", code="tamper_halted", status=409
                )
            if not self._verify_integrity_locked():
                raise GameError(
                    "CRITICAL TAMPER_DETECTED: board does not match replayed history.",
                    code="tamper_detected",
                    status=500,
                )
            if self.state != "running":
                raise GameError("Game is not running.", code="invalid_state", status=409)
            side = self.active_side
            if not self._is_ai(side):
                self._emit(
                    "CHEAT_ATTEMPT",
                    {
                        "event": "CHEAT_ATTEMPT",
                        "actor": "ai",
                        "route": "controller:submit_ai_move",
                        "reason": "AI attempted a move when it is not an AI player's turn",
                        "active_side": side,
                        "match_id": self.match_id,
                        "timestamp": self._iso_now(),
                    },
                    broadcast=False,
                )
                raise GameError(
                    "AI move proposals are only allowed on an AI player's active turn.",
                    code="forbidden",
                    status=403,
                )
            if turn_id is not None and str(turn_id) != self.turn_id:
                self._emit(
                    "CHEAT_ATTEMPT",
                    {
                        "event": "CHEAT_ATTEMPT",
                        "actor": "ai",
                        "route": "controller:submit_ai_move",
                        "reason": "stale turn_id",
                        "turn_id": str(turn_id)[:64],
                        "current_turn_id": self.turn_id,
                        "match_id": self.match_id,
                        "timestamp": self._iso_now(),
                    },
                    broadcast=False,
                )
                raise GameError("Stale turn: the game has moved on.", code="stale_turn", status=409)
            if state_version is not None:
                try:
                    sv = int(state_version)
                except (TypeError, ValueError):
                    sv = -1
                if sv != self.state_version:
                    self._emit(
                        "CHEAT_ATTEMPT",
                        {
                            "event": "CHEAT_ATTEMPT",
                            "actor": "ai",
                            "route": "controller:submit_ai_move",
                            "reason": "stale state_version",
                            "state_version": state_version,
                            "current_state_version": self.state_version,
                            "match_id": self.match_id,
                            "timestamp": self._iso_now(),
                        },
                        broadcast=False,
                    )
                    raise GameError("Stale state version.", code="stale_state", status=409)
            norm = ""
            if isinstance(move_text, str):
                norm = move_text.strip().lower().replace("=", "")
            validation = self.engine.validate_move_strict(norm, side)
            if not validation.ok or validation.move is None:
                self._emit(
                    "move_rejected",
                    {
                        "side": side,
                        "actor": "ai",
                        "turn_id": self.turn_id,
                        "attempt": 1,
                        "proposed": str(move_text)[:80],
                        "error": validation.error,
                        "error_kind": validation.error_kind,
                    },
                    broadcast=True,
                )
                self._emit(
                    "ILLEGAL_MOVE",
                    {
                        "event": "ILLEGAL_MOVE",
                        "player": side,
                        "side": side,
                        "actor": "ai",
                        "route": "controller:submit_ai_move",
                        "attempt": 1,
                        "proposed": str(move_text)[:80],
                        "error": validation.error,
                        "error_kind": validation.error_kind,
                        "timestamp": self._iso_now(),
                    },
                    broadcast=False,
                )
                raise GameError(validation.error or "Illegal move", code="illegal_move", status=400)
            # An externally submitted proposal supersedes any in-flight local
            # inference for this turn so two moves can never be committed.
            active = self.active_request
            if active is not None:
                self._cancel_reason = "external_move"
                if active.task is not None and not active.task.done():
                    active.task.cancel()
                self._finalize_activity_locked(
                    active,
                    "cancelled",
                    cancel_reason="external_move",
                    message="Move submitted through the authoritative move endpoint.",
                )
                self.active_request = None
            task = self.ai_task
            if task is not None and not task.done() and task is not asyncio.current_task():
                task.cancel()
            self.ai_task = None
            clean = clean_comment(comment) if isinstance(comment, str) else ""
            raw = json.dumps({"move": norm, "comment": clean}, ensure_ascii=False)
            record = self._commit_move_locked(
                validation.move,
                actor="ai",
                comment=clean,
                turn_id=self.turn_id,
                warnings=list(self.last_warnings),
                raw_response=raw,
                request_id=request_id,
                state_version=state_version,
            )
            return record.to_dict()

    # ============================================================ undo (human)
    async def undo(self, side: str | None = None) -> dict[str, Any]:
        async with self._lock:
            try:
                authorize_control(
                    "undo",
                    "human",
                    human_side=self.human_side,
                    human_vs_ai=self.mode == "human_vs_ai",
                    side=side or self.human_side,
                )
            except SecurityError as exc:
                raise GameError(str(exc), code=exc.code, status=403)
            if not self.options.get("undo", True):
                raise GameError("Human undo is disabled in the current options.", code="undo_disabled", status=403)
            if self.mode != "human_vs_ai" or self.human_side is None:
                raise GameError("Undo is only available in Human vs AI games.", code="undo_unavailable", status=403)
            if self.state not in ("running", "paused", "finished"):
                raise GameError("Game has not started.", code="invalid_state", status=409)
            human_side = self.human_side
            last_human_idx = None
            for idx in range(len(self.history) - 1, -1, -1):
                if self.history[idx].color == human_side:
                    last_human_idx = idx
                    break
            if last_human_idx is None:
                raise GameError("There is no human move to undo.", code="nothing_to_undo", status=409)

            was_finished = self.state == "finished"
            was_paused = self.state == "paused"
            removed = self.history[last_human_idx:]
            new_history = self.history[:last_human_idx]

            # Cancel any AI work and invalidate outstanding requests.
            self._cancel_ai_task_locked("undo")
            self.turn_counter += 1
            self.turn_id = f"t{self.turn_counter}"
            self.error_state = None
            self.last_warnings = []
            self._stall_warned = False

            # Restore genuine previous position by replaying accepted moves and
            # any earlier timeout-skip events; remove the undone human move and
            # everything that happened after it.
            cut_ply = last_human_idx + 1
            cut_at = len(self.position_log)
            for idx, item in enumerate(self.position_log):
                if item.get("kind") == "move" and int(item.get("ply") or 0) >= cut_ply:
                    cut_at = idx
                    break
            new_log = [
                dict(item)
                for item in self.position_log[:cut_at]
                if not (item.get("kind") == "move" and int(item.get("ply") or 0) >= cut_ply)
            ]
            self.position_log = new_log
            self.current_move_number = self._move_number_from_position_log(new_log)
            self._last_rejected_move = {}
            self.engine.rebuild_from_position_log(new_log)
            self.history = new_history
            self._bump_state_version_locked()
            ledger = self.engine.capture_ledger(self.history)
            self.stats.white.captures = ledger["white_count"]
            self.stats.black.captures = ledger["black_count"]

            if was_finished:
                # Reopen the game: cancel post-game reviews, drop the premature summary and do not charge paused time.
                self._cancel_review_task_locked()
                self.reviews = []
                self.review_seq = 0
                if self._current_summary_id:
                    old_summary_id = self._current_summary_id
                    self.match_history = [m for m in self.match_history if m.get("id") != old_summary_id]
                    self.storage.save_match_history(self.match_history)
                    self.storage.delete_match_record(old_summary_id)
                    self._current_summary_id = None
                if self.clocks.paused:
                    self.clocks.resume(self._clock_fn())
                self.state = "running"
                self.result = None
                self.stats.result = None
                self.stats.ended_at = None
                self._ensure_ticker_locked()
            elif not was_paused:
                self.state = "running"

            self.active_side = human_side
            # Undo is an application event too; keep pending notices capped.
            self.pending_timeout_notices = {"white": [], "black": []}
            self.clocks.new_turn(self._clock_fn())
            self.undo_count += 1
            self.status_text = (
                f"Human undo: reverted {len(removed)} ply(s). "
                f"{self._side_title(human_side)} ({self._player_name(human_side)}) to move."
            )
            self._emit(
                "undo",
                {
                    "actor": "human",
                    "side": human_side,
                    "removed_plies": len(removed),
                    "removed_moves": [
                        {"ply": r.ply, "san": r.san, "uci": r.uci, "color": r.color} for r in removed
                    ],
                    "resulting_fen": self.engine.fen(),
                    "undo_count": self.undo_count,
                    "remaining_total": self.clocks.remaining_total(self._clock_fn()),
                    "remaining_move": self.clocks.remaining_move(self._clock_fn()),
                    "clock_note": (
                        "Overall elapsed match time is NOT refunded by undo. "
                        "The move clock restarts fresh for the human's new turn."
                    ),
                    "reopened_finished_game": was_finished,
                },
                persist=True,
            )
            # If the total match clock already expired, apply its result immediately.
            if self.state == "running" and self.clocks.is_total_expired(self._clock_fn()):
                self._handle_total_timeout_locked()
            return {
                "undone_plies": len(removed),
                "undone_moves": [r.san for r in removed],
                "state": self.get_state(),
            }

    # ============================================================ pause/resume
    async def pause(self) -> dict[str, Any]:
        async with self._lock:
            try:
                authorize_control("pause", "human", human_side=self.human_side, human_vs_ai=self.mode == "human_vs_ai")
            except SecurityError as exc:
                raise GameError(str(exc), code=exc.code, status=403)
            if self.state != "running":
                raise GameError("Only a running game can be paused.", code="invalid_state", status=409)
            self.state = "paused"
            self.clocks.pause(self._clock_fn())
            self._cancel_ai_task_locked("pause")
            self.status_text = "Paused — clocks are frozen."
            self._emit("game_paused", {"clock": self.clocks.snapshot(self._clock_fn())}, persist=True)
            return self.get_state()

    async def resume(self) -> dict[str, Any]:
        async with self._lock:
            self._restored_guard()
            try:
                authorize_control("resume", "human", human_side=self.human_side, human_vs_ai=self.mode == "human_vs_ai")
            except SecurityError as exc:
                raise GameError(str(exc), code=exc.code, status=403)
            if self.state != "paused":
                raise GameError("Game is not paused.", code="invalid_state", status=409)
            self.state = "running"
            self.clocks.resume(self._clock_fn())
            self._stall_warned = False
            if self._is_ai(self.active_side):
                if self.error_state is None:
                    self.status_text = f"{self._side_title(self.active_side)} ({self._player_name(self.active_side)}) is thinking…"
                    self._schedule_ai_turn()
                else:
                    self.status_text = (
                        f"{self._side_title(self.active_side)} AI error: {self.error_state} "
                        "Use Retry Move to ask the model again."
                    )
            else:
                self.status_text = f"{self._side_title(self.active_side)} to move."
            self._emit("game_resumed", {"clock": self.clocks.snapshot(self._clock_fn())}, persist=True)
            return self.get_state()

    # ================================================================= resign
    async def resign(self, side: str | None = None) -> dict[str, Any]:
        async with self._lock:
            target = side or self.human_side
            try:
                authorize_control(
                    "resign",
                    "human",
                    human_side=self.human_side,
                    human_vs_ai=self.mode == "human_vs_ai",
                    side=target,
                )
            except SecurityError as exc:
                raise GameError(str(exc), code=exc.code, status=403)
            if self.state not in ("running", "paused"):
                raise GameError("No active game to resign.", code="invalid_state", status=409)
            if self.human_side is None or target != self.human_side:
                raise GameError("Only the human player may resign.", code="forbidden", status=403)
            self._emit("resign", {"side": target, "actor": "human"})
            self._finish_locked(
                other_color(target),
                "resign",
                f"{self._side_title(target)} ({self._player_name(target)}) resigned.",
            )
            return self.get_state()

    # ============================================================ retry AI
    async def retry_move(self) -> dict[str, Any]:
        async with self._lock:
            self._restored_guard()
            try:
                authorize_control("retry_move", "human", human_side=self.human_side, human_vs_ai=self.mode == "human_vs_ai")
            except SecurityError as exc:
                raise GameError(str(exc), code=exc.code, status=403)
            if self.state != "running":
                raise GameError("Game is not running.", code="invalid_state", status=409)
            if not self._is_ai(self.active_side):
                raise GameError("It is not an AI player's turn.", code="invalid_state", status=409)
            if self.ai_task is not None and not self.ai_task.done():
                raise GameError("AI is already working on a move.", code="invalid_state", status=409)
            self.error_state = None
            self._stall_warned = False
            self.status_text = f"{self._side_title(self.active_side)} ({self._player_name(self.active_side)}) is thinking…"
            self._emit("ai_retry_requested", {"side": self.active_side, "turn_id": self.turn_id})
            self._schedule_ai_turn()
            return self.get_state()

    # ======================================================== dynamic clocks
    async def update_clock(self, total_limit: Any, move_limit: Any) -> dict[str, Any]:
        async with self._lock:
            try:
                authorize_control("change_clock", "human", human_side=self.human_side, human_vs_ai=self.mode == "human_vs_ai")
            except SecurityError as exc:
                raise GameError(str(exc), code=exc.code, status=403)
            if self.state not in ("running", "paused", "ready"):
                raise GameError("Clock settings cannot be changed in the current game state.", code="invalid_state", status=409)
            try:
                new_total, new_move = validate_clock_config(total_limit, move_limit)
            except ClockConfigError as exc:
                raise GameError(str(exc), code="invalid_config", status=422)
            old_total, old_move = self.clocks.total_limit, self.clocks.move_limit
            old_mode = self.clocks.mode
            self.clocks.set_limits(new_total, new_move, self._clock_fn())
            now = self._clock_fn()
            desc = describe_rule_change(
                old_total,
                old_move,
                new_total,
                new_move,
                self.clocks.remaining_total(now),
                self.clocks.remaining_move(now),
            )
            self.rule_changes.append(desc)
            if len(self.rule_changes) > 30:
                self.rule_changes = self.rule_changes[-30:]
            self._emit(
                "clock_changed",
                {
                    "old": {"total_limit": old_total, "move_limit": old_move, "mode": old_mode},
                    "new": {"total_limit": new_total, "move_limit": new_move, "mode": self.clocks.mode},
                    "remaining_total": self.clocks.remaining_total(now),
                    "remaining_move": self.clocks.remaining_move(now),
                    "message": desc,
                    "elapsed_total_preserved": self.clocks.elapsed_total(now),
                },
                persist=True,
            )
            self._persist_session_locked()
            if self.state == "running":
                # Apply immediate expiry if the new deadline is already past.
                if self.clocks.is_total_expired(now):
                    self._handle_total_timeout_locked()
                    return self.get_state()
                if self.clocks.is_move_expired(now):
                    self._handle_move_timeout_locked(self.active_side)
                    return self.get_state()
                if self._is_ai(self.active_side):
                    if self.active_request is not None and self.active_request.task is not None:
                        if not self.active_request.task.done():
                            self._cancel_reason = "rule_change"
                            self._resubmit_notice = desc
                            self._emit(
                                "request_cancelled",
                                {
                                    "side": self.active_side,
                                    "reason": "rule_change",
                                    "request_id": self.active_request.request_id,
                                    "turn_id": self.turn_id,
                                },
                                broadcast=False,
                            )
                            self.active_request.task.cancel()
                    elif self.ai_task is None or self.ai_task.done():
                        if self.error_state is None:
                            self._schedule_ai_turn()
            return self.get_state()

    # ============================================================ mid-game swap
    async def swap_player(self, side: str, config: dict[str, Any]) -> dict[str, Any]:
        """Hot-swap an AI player's provider / API key / model mid-match.

        The replacement connection is validated (model discovery, reasoning
        capability check) before anything changes; on failure the old player
        stays active.  Board, clocks and history are untouched.  If it is that
        player's turn and a request is in flight, the request is cancelled and
        resubmitted with the new model.
        """
        async with self._lock:
            try:
                authorize_control("swap_player", "human", human_side=self.human_side, human_vs_ai=self.mode == "human_vs_ai")
            except SecurityError as exc:
                raise GameError(str(exc), code=exc.code, status=403)
            if self.state not in ("running", "paused", "ready"):
                raise GameError("Players can only be swapped during an active match.", code="invalid_state", status=409)
            side = (side or "").strip().lower()
            if side not in ("white", "black"):
                raise GameError("side must be 'white' or 'black'", code="invalid_config", status=422)
            cfg = self.configs.get(side)
            if cfg is None:
                raise GameError("No game is configured.", code="invalid_state", status=409)
            if cfg.kind != "ai":
                raise GameError(f"{self._side_title(side)} is Human — there is no model to swap.", code="invalid_config", status=409)
            if not isinstance(config, dict):
                raise GameError("swap configuration must be an object", code="invalid_config", status=422)

            # Merge over the current config so partial updates (e.g. only api_key or only model) work.
            provider_changed = bool(config.get("provider")) and config.get("provider") != cfg.provider
            # A blank API key field means "keep the current key" (as the UI
            # states) for the same provider.  When switching provider, a blank
            # key must stay blank so the old provider's secret is never reused.
            if "api_key" in config:
                raw_key = config.get("api_key")
                clean_key = raw_key.strip() if isinstance(raw_key, str) else ""
                merged_api_key = clean_key if clean_key else ("" if provider_changed else cfg.api_key)
            else:
                merged_api_key = "" if provider_changed else cfg.api_key
            merged = {
                "provider": config.get("provider", cfg.provider),
                "base_url": config.get("base_url", cfg.base_url),
                "api_key": merged_api_key,
                "model": config.get("model", cfg.model),
                "reasoning_effort": config.get("reasoning_effort", cfg.reasoning_effort),
                "temperature": config.get("temperature", cfg.temperature),
                "max_tokens": config.get("max_tokens", cfg.max_tokens),
                "manual_reasoning_levels": config.get("manual_reasoning_levels", cfg.manual_reasoning_levels),
                "manual_reasoning_parameter": config.get("manual_reasoning_parameter", cfg.manual_reasoning_parameter),
                "stream": config.get("stream", cfg.stream),
                "connect_timeout": config.get("connect_timeout", cfg.connect_timeout),
                "header_timeout": config.get("header_timeout", cfg.header_timeout),
                "first_token_timeout": config.get("first_token_timeout", cfg.first_token_timeout),
                "idle_timeout": config.get("idle_timeout", cfg.idle_timeout),
            }
            # If provider changed and no explicit base_url was given, use the new provider's default.
            if "base_url" not in config and provider_changed:
                merged["base_url"] = None
            try:
                pconf = resolve_provider_config(merged)
                gen_timeout = self._parse_optional_timeout(
                    "generation_timeout", config.get("generation_timeout", cfg.generation_timeout)
                )
            except ConfigError as exc:
                raise GameError(str(exc), code="invalid_config", status=422)
            try:
                new_provider = self._create_provider(pconf)
            except Exception as exc:  # noqa: BLE001
                raise GameError(f"Could not create provider: {exc}", code="invalid_config", status=422)
            try:
                if not pconf.model:
                    try:
                        models = await new_provider.list_models()
                    except ProviderError as exc:
                        raise GameError(
                            f"{self._side_title(side)} provider error: {exc.message}",
                            code="invalid_config",
                            status=422,
                        )
                    if not models:
                        raise GameError(
                            f"{self._side_title(side)} provider reported no available models.",
                            code="invalid_config",
                            status=422,
                        )
                    pconf.model = models[0].id
                caps = await new_provider.detect_capabilities(pconf.model)
                try:
                    choice = validate_effort_choice(pconf.reasoning_effort, caps)
                except ValueError as exc:
                    raise GameError(f"{self._side_title(side)}: {exc}", code="invalid_config", status=422)
            except Exception:
                await new_provider.close()
                raise

            # ---- commit the swap atomically ----
            old_cfg = cfg
            old_desc = (
                f"{PROVIDER_LABELS.get(old_cfg.provider, old_cfg.provider)} · {old_cfg.model or '?'} "
                f"· reasoning: {old_cfg.reasoning_effort}"
            )
            new_cfg = PlayerConfig(
                side=side,
                kind="ai",
                provider=pconf.provider,
                base_url=pconf.base_url,
                api_key=pconf.api_key,
                model=pconf.model,
                reasoning_effort=choice,
                temperature=pconf.temperature,
                max_tokens=pconf.max_tokens,
                manual_reasoning_levels=pconf.manual_reasoning_levels,
                manual_reasoning_parameter=pconf.manual_reasoning_parameter,
                display_name=pconf.model,
                stream=pconf.stream,
                generation_timeout=gen_timeout,
                connect_timeout=pconf.connect_timeout,
                header_timeout=pconf.header_timeout,
                first_token_timeout=pconf.first_token_timeout,
                idle_timeout=pconf.idle_timeout,
            )
            old_provider = self.providers.get(side)
            self.configs[side] = new_cfg
            self.providers[side] = new_provider
            self.capabilities[side] = caps
            ps = self.stats.for_side(side)
            ps.model = new_cfg.model
            ps.provider = new_cfg.provider
            ps.reasoning_effort = new_cfg.reasoning_effort
            if old_provider is not None and old_provider is not new_provider:
                try:
                    await old_provider.close()
                except Exception:  # noqa: BLE001
                    pass
            new_desc = (
                f"{PROVIDER_LABELS.get(new_cfg.provider, new_cfg.provider)} · {new_cfg.model} "
                f"· reasoning: {new_cfg.reasoning_effort}"
            )
            desc = (
                f"Player config change: {self._side_title(side)} switched from [{old_desc}] to [{new_desc}] "
                "mid-match. Board, clocks and history are unchanged."
            )
            self.rule_changes.append(desc)
            if len(self.rule_changes) > 30:
                self.rule_changes = self.rule_changes[-30:]
            self._emit(
                "player_changed",
                {
                    "side": side,
                    "old": old_desc,
                    "new": new_desc,
                    "message": desc,
                    "config": new_cfg.public_dict(),
                    "capabilities": caps.to_dict(),
                    "provider_changed": old_cfg.provider != new_cfg.provider,
                    "model_changed": old_cfg.model != new_cfg.model,
                    "api_key_changed": old_cfg.api_key != new_cfg.api_key,
                    "old_provider": old_cfg.provider,
                    "new_provider": new_cfg.provider,
                    "old_model": old_cfg.model,
                    "new_model": new_cfg.model,
                },
                persist=True,
            )
            self._persist_session_locked()
            side_char = "white" if side == "white" else "black"
            if self.state == "running" and self.active_side == side_char:
                self.error_state = None
                if self.active_request is not None and self.active_request.task is not None and not self.active_request.task.done():
                    self._cancel_reason = "swap"
                    self._resubmit_notice = (
                        f"player configuration changed mid-match: {self._side_title(side)} now uses "
                        f"{new_cfg.model} via {PROVIDER_LABELS.get(new_cfg.provider, new_cfg.provider)}"
                    )
                    self._emit(
                        "request_cancelled",
                        {
                            "side": side,
                            "reason": "swap",
                            "request_id": self.active_request.request_id,
                            "turn_id": self.turn_id,
                        },
                        broadcast=False,
                    )
                    self.active_request.task.cancel()
                elif self.ai_task is None or self.ai_task.done():
                    self._schedule_ai_turn()
            self.status_text = (
                f"{self._side_title(side)} swapped to {new_cfg.model} "
                f"({PROVIDER_LABELS.get(new_cfg.provider, new_cfg.provider)})."
            )
            return self.get_state()

    # ============================================================ reasoning effort change
    async def update_reasoning(self, side: str, effort: Any) -> dict[str, Any]:
        """Change one AI player's reasoning effort mid-match (no model/provider change)."""
        async with self._lock:
            try:
                authorize_control("change_reasoning", "human", human_side=self.human_side, human_vs_ai=self.mode == "human_vs_ai")
            except SecurityError as exc:
                raise GameError(str(exc), code=exc.code, status=403)
            if self.state not in ("running", "paused", "ready"):
                raise GameError("Reasoning effort can only be changed during an active match.", code="invalid_state", status=409)
            side = (side or "").strip().lower()
            if side not in ("white", "black"):
                raise GameError("side must be 'white' or 'black'", code="invalid_config", status=422)
            cfg = self.configs.get(side)
            if cfg is None:
                raise GameError("No game is configured.", code="invalid_state", status=409)
            if cfg.kind != "ai":
                raise GameError(f"{self._side_title(side)} is Human — no reasoning effort to change.", code="invalid_config", status=409)
            caps = self.capabilities.get(side) or ReasoningCapabilities()
            try:
                choice = validate_effort_choice(effort if effort is not None else "auto", caps)
            except ValueError as exc:
                raise GameError(f"{self._side_title(side)}: {exc}", code="invalid_config", status=422)
            old = cfg.reasoning_effort
            if choice == old:
                return self.get_state()
            cfg.reasoning_effort = choice
            provider_for_side = self.providers.get(side)
            if provider_for_side is not None:
                provider_for_side.set_reasoning_effort(choice)
            self.stats.for_side(side).reasoning_effort = choice
            desc = (
                f"Reasoning effort change: {self._side_title(side)} switched from {old} to {choice} mid-match. "
                "Board, clocks and history are unchanged."
            )
            self.rule_changes.append(desc)
            if len(self.rule_changes) > 30:
                self.rule_changes = self.rule_changes[-30:]
            timestamp = self._iso_now()
            change_record = {
                "event": "REASONING_CHANGE",
                "side": side,
                "old": old,
                "new": choice,
                "old_level": old,
                "new_level": choice,
                "match_id": self.match_id,
                "reasoning_effort": choice,
                "timestamp": timestamp,
            }
            self.reasoning_changes.append(change_record)
            if len(self.reasoning_changes) > 100:
                self.reasoning_changes = self.reasoning_changes[-100:]
            reasoning_payload = {**change_record, "message": desc}
            # Keep the legacy event name for existing clients/tests and emit
            # the canonical REASONING_CHANGE audit event required by the spec.
            self._emit("reasoning_changed", reasoning_payload, persist=False)
            self._emit("REASONING_CHANGE", reasoning_payload, persist=False, broadcast=False)
            # Notify both AIs in their next prompt.  Each AI is told its own new
            # effective setting (honest, never claiming an unchanged side changed)
            # plus the opponent-side change event.
            other = other_color(side)
            own_notice = f"Your reasoning effort is now `{choice}`."
            other_notice = (
                f"Opponent reasoning change: {self._side_title(side)}'s reasoning effort is now `{choice}`."
            )
            self.pending_reasoning_notices.setdefault(side, []).append(own_notice)
            self.pending_reasoning_notices.setdefault(other, []).append(other_notice)
            for s_key in ("white", "black"):
                bucket = self.pending_reasoning_notices.get(s_key, [])
                if len(bucket) > 4:
                    self.pending_reasoning_notices[s_key] = bucket[-4:]
            self._persist_session_locked()
            self._persist_state_locked()
            side_char = "white" if side == "white" else "black"
            if self.state == "running" and self.active_side == side_char:
                if self.active_request is not None and self.active_request.task is not None and not self.active_request.task.done():
                    self._cancel_reason = "rule_change"
                    self._resubmit_notice = desc
                    self._emit(
                        "request_cancelled",
                        {
                            "side": side,
                            "reason": "reasoning_change",
                            "request_id": self.active_request.request_id,
                            "turn_id": self.turn_id,
                        },
                        broadcast=False,
                    )
                    self.active_request.task.cancel()
                elif (self.ai_task is None or self.ai_task.done()) and self.error_state is None:
                    self._schedule_ai_turn()
            self.status_text = f"{self._side_title(side)} reasoning effort changed to {choice}."
            return self.get_state()

    # ============================================================ table talk
    def _record_chat_locked(self, side: str, text: str, *, actor: str = "ai") -> dict[str, Any] | None:
        if actor == "ai" and not self.options.get("ai_commentary", True):
            return None
        clean = clean_chat(text)
        if not clean:
            return None
        self.chat_seq += 1
        author = self._side_title(side) if side in ("white", "black") else "Human"
        msg = {"seq": self.chat_seq, "side": side, "author": author, "text": clean, "ts": time.time(), "actor": actor}
        self.chat.append(msg)
        if len(self.chat) > 200:
            self.chat = self.chat[-200:]
        if self.match_id and self.match_id != "none":
            self.storage.save_comments(self.match_id, self.chat)
            if self.state == "finished" and self._current_summary_id:
                self.storage.update_match_record(self._current_summary_id, {"comments": [dict(m) for m in self.chat]})
        self._emit("chat", {"side": side, "author": author, "text": clean}, broadcast=True)
        return msg

    async def add_human_chat(self, text: str) -> dict[str, Any]:
        """Record an optional human table-talk message (max 10 words)."""
        async with self._lock:
            try:
                authorize_control("chat", "human", human_side=self.human_side, human_vs_ai=self.mode == "human_vs_ai")
            except SecurityError as exc:
                raise GameError(str(exc), code=exc.code, status=403)
            if self.state not in ("running", "paused"):
                raise GameError("Chat is only available during an active match.", code="invalid_state", status=409)
            if not isinstance(text, str):
                raise GameError("message must be a string", code="invalid_config", status=422)
            raw = " ".join(text.split()).strip()
            if not raw:
                raise GameError("Message is empty.", code="invalid_config", status=422)
            words = raw.split(" ")
            if len(words) > MAX_CHAT_WORDS:
                raise GameError(
                    f"Comment must be {MAX_CHAT_WORDS} words or fewer (you used {len(words)}).",
                    code="invalid_config",
                    status=422,
                )
            msg = self._record_chat_locked("human", raw, actor="human")
            if msg is None:
                raise GameError("Message is empty.", code="invalid_config", status=422)
            self._persist_state_locked()
            # Table talk is delivered with the next turn context.  It never
            # cancels or restarts an in-flight generation: the prompt context is
            # frozen from turn start until a move arrives or the deadline cuts
            # it off (see new1.md / new.md).
            return self.get_state()

    # ============================================================ reviews & match memory
    def _cancel_review_task_locked(self) -> None:
        self.review_token += 1
        task = self.review_task
        self.review_task = None
        if task is not None and not task.done() and task is not asyncio.current_task():
            task.cancel()

    def _record_match_summary_locked(self) -> None:
        if self.result is None:
            return
        cap = self.engine.capture_ledger(self.history)

        def side_info(side: str) -> dict[str, Any]:
            cfg = self.configs.get(side)
            if cfg is None:
                return {
                    "kind": "unknown",
                    "name": self._side_title(side),
                    "display_name": self._side_title(side),
                    "provider": "",
                    "model": "",
                    "reasoning_effort": "",
                }
            if cfg.kind == "human":
                return {
                    "kind": "human",
                    "name": self._player_name(side),
                    "display_name": self._player_name(side),
                    "provider": "human",
                    "model": "Human",
                    "reasoning_effort": "human",
                    "timeout_count": int(self.timeout_count.get(side, 0)),
                }
            return {
                "kind": "ai",
                "name": self._player_name(side),
                "display_name": self._player_name(side),
                "provider": cfg.provider,
                "model": cfg.model,
                "reasoning_effort": cfg.reasoning_effort,
                "timeout_count": int(self.timeout_count.get(side, 0)),
            }

        moves_detail = [rec.to_dict() for rec in self.history]
        initial_fen = moves_detail[0]["fen_before"] if moves_detail else self.engine.fen()
        final_fen = self.engine.fen()
        finished_at = time.time()
        timeout_events = [
            {
                "ts": ev.get("ts"),
                "data": dict(ev.get("data") or {}),
            }
            for ev in self.events
            if ev.get("type") in ("MOVE_TIMEOUT", "timeout")
        ]
        provider_events = [
            {
                "ts": ev.get("ts"),
                "type": ev.get("type"),
                "side": (ev.get("data") or {}).get("side"),
                "error": (ev.get("data") or {}).get("error"),
                "attempt": (ev.get("data") or {}).get("attempt"),
            }
            for ev in self.events
            if ev.get("type") in ("provider_error", "provider_retry", "ai_error", "ai_retry_requested")
        ]
        chat_comments = [dict(m) for m in self.chat]
        summary: dict[str, Any] = {
            "id": f"{self.match_id}-{int(finished_at * 1000)}",
            "match_id": self.match_id,
            "finished_at": finished_at,
            "finished_at_iso": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(finished_at)),
            "mode": self.mode,
            "white": side_info("white"),
            "black": side_info("black"),
            "result": {
                "winner": self.result.get("winner"),
                "winner_name": self.result.get("winner_name"),
                "reason": self.result.get("reason"),
                "text": self.result.get("result_text", ""),
                "pgn_result": self.result.get("pgn_result"),
                "is_draw": self.result.get("is_draw"),
            },
            "captured": {"white": cap["white_count"], "black": cap["black_count"]},
            "timeout_count": dict(self.timeout_count),
            "skipped_turns": sum(int(v) for v in self.timeout_count.values()),
            "position_log": [dict(item) for item in self.position_log],
            "moves": [rec.san for rec in self.history],
            "moves_detail": moves_detail,
            "initial_fen": initial_fen,
            "final_fen": final_fen,
            "pgn": self.pgn_string(),
            "duration_s": self.result.get("duration_s"),
            "stats": {"white": self.stats.white.to_dict(), "black": self.stats.black.to_dict()},
            "reviews": [dict(r) for r in self.reviews],
            "comments": chat_comments,
            "timeout_events": timeout_events,
            "provider_events": provider_events,
            "provider_reliability": {
                side: {
                    "provider_errors": int((self.stats.to_dict().get(side) or {}).get("provider_errors") or 0),
                    "retries": int((self.stats.to_dict().get(side) or {}).get("retries") or 0),
                    "timeouts": int((self.stats.to_dict().get(side) or {}).get("timeouts") or 0),
                    "illegal_attempts": int((self.stats.to_dict().get(side) or {}).get("illegal_attempts") or 0),
                    "parsing_failures": int((self.stats.to_dict().get(side) or {}).get("parsing_failures") or 0),
                }
                for side in ("white", "black")
            },
            "rule_changes": list(self.rule_changes),
            "undo_count": self.undo_count,
        }
        summary["key_mistakes"] = record_mistakes(summary)
        summary["turning_points"] = record_turning_points(summary)
        summary["key_moments"] = list(summary["turning_points"])
        self._current_summary_id = summary["id"]
        self.match_history.append(summary)
        # Keep complete history; do not silently drop older matches at 200.
        self.storage.save_match_history(self.match_history)
        self.storage.save_match_record(summary)
        self.storage.save_comments(self.match_id, chat_comments)
        self.storage.save_match_reviews(self.match_id, self.reviews)

    def _schedule_reviews_locked(self) -> None:
        if self.state != "finished" or self.result is None:
            return
        if not self.options.get("post_game_reviews", True):
            return
        ai_sides = [s for s in ("white", "black") if s in self.configs and self.configs[s].kind == "ai"]
        if not ai_sides:
            return
        self._cancel_review_task_locked()
        token = self.review_token
        match_id = self.match_id
        try:
            loop = asyncio.get_running_loop()
            self.review_task = loop.create_task(self._run_reviews(token, match_id, ai_sides))
        except RuntimeError:
            self.review_task = None

    async def _run_reviews(self, token: int, match_id: str, ai_sides: list[str]) -> None:
        try:
            for side in ai_sides:
                if token != self.review_token or match_id != self.match_id:
                    return
                async with self._lock:
                    if self.state != "finished" or self.match_id != match_id or token != self.review_token:
                        return
                    cfg = self.configs.get(side)
                    provider = self.providers.get(side)
                    if cfg is None or provider is None or cfg.kind != "ai":
                        return
                    other = "black" if side == "white" else "white"
                    opponent_cfg = self.configs.get(other)
                    opponent_review = None
                    for r in self.reviews:
                        if r.get("side") != side and r.get("text"):
                            opponent_review = r["text"]
                            break
                    cap = self.engine.capture_ledger(self.history)
                    ps = self.stats.for_side(side)
                    opp_name = "Opponent"
                    if opponent_cfg is not None:
                        if opponent_cfg.kind == "human":
                            opp_name = "Human"
                        else:
                            opp_name = f"{opponent_cfg.model} ({PROVIDER_LABELS.get(opponent_cfg.provider, opponent_cfg.provider)})"
                    avg = f"{round(ps.avg_response_ms, 1)} ms" if ps.avg_response_ms is not None else "n/a"
                    timeout_summary = [
                        (
                            f"Move {ev.get('move_number')}: {ev.get('player')} ran out of move time — "
                            f"turn skipped (timeout #{ev.get('timeout_count_for_player')}); board unchanged."
                        )
                        for ev in self.timeout_events
                    ]
                    context = {
                        "result_text": self.result.get("result_text", "") if self.result else "",
                        "side_name": side,
                        "model": cfg.model,
                        "opponent_name": opp_name,
                        "fen": self.engine.fen(),
                        "move_history": [rec.san for rec in self.history],
                        "captured": cap,
                        "stats_text": f"accepted moves: {ps.accepted_moves}, illegal attempts: {ps.illegal_attempts}, avg response: {avg}, timeouts: {ps.timeouts}",
                        "chat": [{"side": m["side"], "text": m["text"]} for m in self.chat[-8:]],
                        "opponent_review": opponent_review,
                        "timeout_notices": timeout_summary,
                    }
                    req = GenerationRequest(
                        request_id=f"review-{side}-{self.review_seq + 1}",
                        model=cfg.model,
                        system_prompt=self._scrub_prompt_locked(build_review_system_prompt(side)),
                        user_prompt=self._scrub_prompt_locked(build_review_prompt(context)),
                        reasoning_effort=cfg.reasoning_effort,
                        temperature=cfg.temperature,
                        max_tokens=cfg.max_tokens,
                        timeout=120.0,
                    )
                text = ""
                error: str | None = None
                try:
                    result = await provider.generate(req)
                    text = clean_review(result.text)
                    if not text:
                        error = "Model returned an empty review."
                except asyncio.CancelledError:
                    raise
                except ProviderError as exc:
                    error = exc.message
                except Exception as exc:  # noqa: BLE001
                    error = str(exc)
                async with self._lock:
                    if token != self.review_token or match_id != self.match_id or self.state != "finished":
                        return
                    self.review_seq += 1
                    rec = {
                        "seq": self.review_seq,
                        "side": side,
                        "model": cfg.model,
                        "text": text,
                        "error": error,
                        "ts": time.time(),
                    }
                    self.reviews.append(rec)
                    self._emit(
                        "review",
                        {
                            "side": side,
                            "author": self._side_title(side),
                            "model": cfg.model,
                            "text": text,
                            "error": error,
                        },
                        persist=True,
                    )
                    if self._current_summary_id:
                        review_entry = {
                            "side": side,
                            "model": cfg.model,
                            "provider": cfg.provider,
                            "text": text or (f"Review unavailable: {error}" if error else ""),
                            "error": error,
                            "ts": rec["ts"],
                        }
                        for item in reversed(self.match_history):
                            if item.get("id") == self._current_summary_id:
                                item.setdefault("reviews", []).append(review_entry)
                                break
                        self.storage.save_match_history(self.match_history)
                        self.storage.save_match_reviews(match_id, self.reviews)
                        self.storage.update_match_record(
                            self._current_summary_id,
                            {"reviews": [dict(r) for r in self.reviews]},
                        )
        except asyncio.CancelledError:
            return

    # ============================================================ AI turn flow
    def _ensure_ticker_locked(self) -> None:
        if not self.auto_tick:
            return
        if self.ticker_task is None or self.ticker_task.done():
            try:
                loop = asyncio.get_running_loop()
                self.ticker_task = loop.create_task(self._ticker_loop())
            except RuntimeError:
                self.ticker_task = None

    async def _ticker_loop(self) -> None:
        try:
            while not self._closed and self.state in ("running", "paused"):
                await asyncio.sleep(self.tick_seconds)
                if self.state not in ("running", "paused"):
                    break
                try:
                    await self._on_tick()
                except asyncio.CancelledError:
                    raise
                except Exception as exc:  # noqa: BLE001
                    try:
                        self._emit("internal_error", {"message": str(exc)[:300]})
                    except Exception:  # noqa: BLE001
                        pass
        except asyncio.CancelledError:
            return

    async def _on_tick(self, now: float | None = None) -> None:
        async with self._lock:
            if self.state != "running":
                return
            t = self._clock_fn() if now is None else now
            side = self.active_side
            # 1. Human-facing warning milestones ONLY.
            #    The AI context is frozen at prompt-build time; crossing a
            #    warning threshold NEVER cancels/resubmits the active request
            #    and NEVER injects a clock message into the model context.
            warnings = self.clocks.poll(side, t)
            warnings_enabled = bool(self.options.get("time_warnings", True))
            if warnings:
                for w in warnings:
                    limit_value = self.clocks.move_limit if w.channel == "move" else self.clocks.total_limit
                    payload = {
                        **w.to_dict(),
                        "event": "TIME_WARNING",
                        "threshold_seconds": w.threshold,
                        "remaining_seconds": max(0.0, w.remaining),
                        "limit_seconds": limit_value,
                        "side": side,
                        "active_side": side,
                        "move_number": self.current_move_number,
                        "match_id": self.match_id,
                        "warnings_enabled": warnings_enabled,
                        "event_id": (
                            f"{self.match_id}:warn:{w.channel}:"
                            f"{self.turn_counter if w.channel == 'move' else 0}:"
                            f"{int(w.threshold)}"
                        ),
                        "timestamp": self._iso_now(),
                    }
                    self._emit("time_warning", payload, broadcast=True)
                    if warnings_enabled:
                        self.last_warnings.append(w.message)
                if len(self.last_warnings) > 12:
                    self.last_warnings = self.last_warnings[-12:]
            # 2. Deadline expiry.
            if self.clocks.is_total_expired(t):
                self._handle_total_timeout_locked(t)
                return
            if self.clocks.is_move_expired(t):
                self._handle_move_timeout_locked(side)
                return
            # 3. Stall detection (unlimited move time): warn only, never forfeit.
            if (
                self._is_ai(side)
                and self.active_request is not None
                and not self._stall_warned
                and self.clocks.move_limit is None
            ):
                elapsed = t - self.active_request.started_at_mono
                if elapsed >= self.stall_warn_seconds:
                    self._stall_warned = True
                    self._emit(
                        "stall_warning",
                        {
                            "side": side,
                            "elapsed_s": round(elapsed, 1),
                            "message": (
                                f"{self._side_title(side)} model has been working for "
                                f"{format_duration(elapsed)} without finishing. The game is still active — "
                                "you can wait, pause, restart, or (if it fails) retry."
                            ),
                        },
                    )
            # 4. Lightweight clock broadcast for live UI.
            if t - self._last_clock_broadcast >= max(0.25, self.tick_seconds * 0.9):
                self._last_clock_broadcast = t
                active = self.active_request
                self._broadcast(
                    {
                        "type": "clock",
                        "clock": self.clocks.snapshot(t),
                        "state": self.state,
                        "active_side": self.active_side,
                        "thinking": active is not None and self.state == "running",
                        "thinking_side": active.side if active else None,
                        "thinking_elapsed_s": (
                            round(max(0.0, t - active.started_at_mono), 2)
                            if active is not None and self.state == "running"
                            else None
                        ),
                        "status_text": self.status_text,
                        "warnings": list(self.last_warnings),
                        "error_state": self.error_state,
                    }
                )

    def _handle_move_timeout_locked(
        self,
        side: str,
        now: float | None = None,
        *,
        forced_reason: str | None = None,
        last_illegal_move: str | None = None,
    ) -> None:
        """Move-time expiry = SKIP THE CURRENT TURN, never a match loss.

        Separate from ``_handle_total_timeout_locked`` (match termination in
        modes 3/4).  The single authoritative transition: cancel inference,
        mark request timed out, increment timeout_count, flip active side via
        the trusted engine (board/castling/captures/history unchanged, en
        passant cleared), start a fresh full move timer for the next side, and
        leave the overall match clock untouched.
        """
        if self.state != "running" or self.halted:
            return
        t = self._clock_fn() if now is None else float(now)
        # Overall match timeout always takes precedence and is never reset by
        # a skipped turn (modes 3/4).
        if self.clocks.is_total_expired(t):
            self._handle_total_timeout_locked(t)
            return
        if self.clocks.move_limit is None:
            if forced_reason is None:
                return
        elif forced_reason is None and not self.clocks.is_move_expired(t):
            return
        elapsed = max(0.0, float(self.clocks.elapsed_move(t)))
        move_limit = float(self.clocks.move_limit) if self.clocks.move_limit is not None else None
        move_no = int(self.current_move_number)
        timeout_no = int(self.timeout_count.get(side, 0)) + 1
        self.timeout_count[side] = timeout_no
        self.stats.for_side(side).record_timeout()

        # ---- cancel in-flight inference safely, close stream, reject output ----
        active = self.active_request
        self._cancel_reason = "timeout"
        if active is not None and active.task is not None and not active.task.done():
            active.cancel_requested = "timeout"
            active.task.cancel()
        if active is not None:
            self._finalize_activity_locked(
                active,
                "timed_out",
                cancel_reason="timeout",
                resubmitted=False,
                message="Move time expired — request timed out and its turn was skipped.",
            )
        self.active_request = None
        ai_task = self.ai_task
        if ai_task is not None and not ai_task.done() and ai_task is not asyncio.current_task():
            ai_task.cancel()
        self.ai_task = None

        # ---- trusted engine transition: skip turn without a chess move ----
        self.engine.skip_turn(side)
        next_side = other_color(side)
        # A completed Black half-move slot (even skipped) advances the chess
        # move number, so White's next actual move is N+1.
        if side == "black":
            self.current_move_number += 1
        self.active_side = next_side
        self.turn_counter += 1
        self.turn_id = f"t{self.turn_counter}"
        self._bump_state_version_locked()
        self.position_log.append({"kind": "skip", "side": side, "turn_id": self.turn_id})
        self.last_warnings = []
        self._stall_warned = False
        self.error_state = None
        # Fresh FULL move timer for the next side; total clock keeps running.
        self.clocks.new_turn(t)
        title = self._side_title(side)
        next_title = self._side_title(next_side)
        # Timeout notices use explicit seconds (e.g. "60s") exactly as in the
        # specification, rather than the compact "1m" clock display format.
        if move_limit is None:
            dur = "unlimited"
        elif abs(move_limit - round(move_limit)) < 0.05:
            dur = f"{int(round(move_limit))}s"
        else:
            dur = f"{move_limit:.1f}s"
        self.status_text = (
            f"{title} ran out of move time — turn skipped. "
            f"{next_title} to move with a fresh {dur} move timer."
        )

        # Prompt notices injected into both AIs' next context and the timed-out
        # player's next prompt (exact wording from the spec).
        general_notice = (
            f"NOTICE: {title} ran out of move time on move {move_no}. {title}'s turn was skipped.\n"
            f"The board is unchanged. It is now {next_title}'s turn with a fresh {dur} move timer.\n"
            f"{title} will receive a fresh {dur} move timer on their next turn."
        )
        personal_notice = (
            "NOTICE: You ran out of move time on your last turn. Your turn was skipped.\n"
            f"You now have a fresh {dur} move timer. Please provide a legal move in UCI format."
        )
        for s in ("white", "black"):
            bucket = self.pending_timeout_notices.setdefault(s, [])
            bucket.append(general_notice)
            if len(bucket) > 4:
                del bucket[:-4]
        bucket = self.pending_timeout_notices.setdefault(side, [])
        bucket.append(personal_notice)
        if len(bucket) > 4:
            del bucket[:-4]

        timestamp = self._iso_now()
        player_cfg = self.configs.get(side)
        player_type = "human" if player_cfg is not None and player_cfg.kind == "human" else "ai"
        reason_text = forced_reason or "No valid legal move was submitted before the deadline."
        if last_illegal_move is None:
            last_illegal_move = self._last_rejected_move.get(side)
        self._last_rejected_move.pop(side, None)
        payload: dict[str, Any] = {
            "event": "MOVE_TIMEOUT",
            "type": "MOVE_TIMEOUT",
            "event_type": "MOVE_TIMEOUT_SKIP",
            "channel": "move",
            "player": side,
            "side": side,
            "player_type": player_type,
            "move_number": move_no,
            "move_time_limit_seconds": move_limit,
            "elapsed_seconds": round(elapsed, 3),
            "timeout_count_for_player": timeout_no,
            "action_taken": "TURN_SKIPPED",
            "next_player": next_side,
            "next_player_fresh_move_time_seconds": move_limit,
            "reason": reason_text,
            "chess_move_executed": False,
            "board_changed": False,
            "timestamp": timestamp,
            "message": f"{title} ran out of move time — turn skipped.",
            "human_message": "You ran out of time — your turn was skipped.",
            "turn_id": self.turn_id,
            "state_version": self.state_version,
            "fen": self.engine.fen(),
        }
        if forced_reason is not None:
            payload["reason"] = forced_reason
        if last_illegal_move:
            payload["last_illegal_response"] = str(last_illegal_move)[:80]
        self.timeout_events.append(dict(payload))
        if len(self.timeout_events) > 500:
            del self.timeout_events[:-500]
        # Structured timeout awareness for the next prompts: the opponent gets
        # an opponent-timeout notice; the timed-out player gets a self-timeout
        # notice on their next turn.  Kept until that player actually moves.
        for target_side, kind in ((next_side, "opponent_timeout"), (side, "self_timeout")):
            bucket_ev = self.pending_timeout_events.setdefault(target_side, [])
            bucket_ev.append({**payload, "kind": kind})
            if len(bucket_ev) > 6:
                del bucket_ev[:-6]
        # Keep a legacy "timeout" audit event shape for memory/mistake tooling,
        # plus the distinct trusted skip events.
        self._emit(
            "timeout",
            {"channel": "move", "side": side, "remaining": 0.0, "message": payload["message"]},
            broadcast=False,
        )
        self._emit("MOVE_TIMEOUT", payload, broadcast=True)
        self._emit(
            "MOVE_TIMEOUT_SKIP",
            {**payload, "event": "MOVE_TIMEOUT_SKIP", "type": "MOVE_TIMEOUT_SKIP"},
            broadcast=False,
        )

        # Re-evaluate terminal conditions on the resulting position.  A skip
        # itself never fabricates a checkmate or winner, but any genuinely
        # terminal position (e.g. repetition) is handled by normal chess rules.
        outcome = self.engine.outcome()
        if outcome.over:
            self._finish_locked(outcome.winner, outcome.reason or "game_over", outcome.detail)
            return
        if not self._verify_integrity_locked():
            return
        self._persist_state_locked()
        if self._is_ai(next_side):
            self._schedule_ai_turn()

    def _handle_total_timeout_locked(self, now: float | None = None) -> None:
        if self.state == "finished" or self.halted:
            return
        ledger = self.engine.capture_ledger(self.history)
        w, b = ledger["white_count"], ledger["black_count"]
        winner = "white" if w > b else ("black" if b > w else None)
        detail = (
            f"Total match time expired. Captured pieces — White: {w}, Black: {b}. "
            + (
                f"{self._side_title(winner)} captured more pieces and wins."
                if winner
                else "Both players captured the same number of pieces: draw."
            )
        )
        self._emit(
            "timeout",
            {
                "channel": "total",
                "captures": {"white": w, "black": b},
                "winner": winner,
                "message": detail,
            },
            broadcast=False,
        )
        self._finish_locked(winner, "timeout_total_capture", detail)

    def _result_text(self, winner: str | None, reason: str, detail: str) -> str:
        if winner is None:
            if reason == "stalemate":
                return "Draw by stalemate."
            if reason == "insufficient_material":
                return "Draw by insufficient material."
            if reason in ("fifty_moves", "seventyfive_moves"):
                return f"Draw by the {reason.replace('_', ' ')} rule."
            if reason in ("threefold_repetition", "fivefold_repetition"):
                return f"Draw by {reason.replace('_', ' ')}."
            if reason == "timeout_total_capture":
                return detail
            return detail or "Draw."
        name = self._player_name(winner)
        if reason == "checkmate":
            return f"{self._side_title(winner)} ({name}) wins by checkmate."
        if reason == "timeout_total_capture":
            return detail
        if reason == "resign":
            return f"{self._side_title(winner)} ({name}) wins by resignation."
        return detail or f"{self._side_title(winner)} wins ({reason})."

    def _finish_locked(self, winner: str | None, reason: str, detail: str) -> None:
        if self.state == "finished":
            return
        self.state = "finished"
        self.clocks.stop()
        ended = time.time()
        self.stats.ended_at = ended
        if self.stats.started_at is not None:
            self.stats.duration_s = round(max(0.0, ended - self.stats.started_at), 3)
        ledger = self.engine.capture_ledger(self.history)
        result_text = self._result_text(winner, reason, detail)
        pgn_result = "1-0" if winner == "white" else "0-1" if winner == "black" else "1/2-1/2"
        result = {
            "winner": winner,
            "winner_name": self._player_name(winner) if winner else None,
            "reason": reason,
            "detail": detail,
            "is_draw": winner is None,
            "result_text": result_text,
            "pgn_result": pgn_result,
            "captured": ledger,
            "timeouts": dict(self.timeout_count),
            "duration_s": self.stats.duration_s,
            "mode": self.mode,
            "finished_at": ended,
        }
        self.result = result
        self.stats.result = result
        self.status_text = result_text
        self.error_state = None
        self.last_warnings = []
        self._cancel_ai_task_locked("finish")
        self._emit("game_over", {"result": result}, persist=True)
        self._record_match_summary_locked()
        self._schedule_reviews_locked()

    # ------------------------------------------------------------- move commit
    def _commit_move_locked(
        self,
        move: chess.Move,
        *,
        actor: str,
        comment: str = "",
        latency_ms: float | None = None,
        reasoning_effort: str | None = None,
        turn_id: str | None = None,
        warnings: list[str] | None = None,
        prompt_tokens: int | None = None,
        completion_tokens: int | None = None,
        raw_response: str = "",
        request_id: str | None = None,
        state_version: int | None = None,
    ) -> MoveRecord:
        """Atomically validate, apply, audit and broadcast one chess move.

        Anti-cheat / race invariants enforced here under the controller lock:
        - authoritative turn ownership & engine side-to-move agree
        - request state-version & turn-id still current (stale responses lose)
        - monotonic deadline check (move vs total timeout) resolves the
          move-vs-timeout race atomically -- only one can win
        - AI moves must match strict UCI regex and be in legal_moves
        - board.push happens only inside ChessEngine.apply_move
        - FEN is recomputed from history+skips and compared immediately
        - immutable hash-chained audit entry is appended
        """
        if self.halted:
            raise GameError(
                "Game halted after CRITICAL TAMPER_DETECTED.", code="tamper_halted", status=409
            )
        if self.state != "running":
            raise GameError("Game is not running.", code="invalid_state", status=409)
        side = self.active_side
        if turn_id is not None and turn_id != self.turn_id:
            self._emit(
                "CHEAT_ATTEMPT",
                {
                    "event": "CHEAT_ATTEMPT",
                    "actor": actor,
                    "route": "controller:commit_move",
                    "reason": "stale turn_id",
                    "turn_id": turn_id,
                    "current_turn_id": self.turn_id,
                    "timestamp": self._iso_now(),
                },
                broadcast=False,
            )
            raise GameError("Stale turn: the game has moved on.", code="stale_turn", status=409)
        if state_version is not None and state_version != self.state_version:
            self._emit(
                "CHEAT_ATTEMPT",
                {
                    "event": "CHEAT_ATTEMPT",
                    "actor": actor,
                    "route": "controller:commit_move",
                    "reason": "stale state_version",
                    "state_version": state_version,
                    "current_state_version": self.state_version,
                    "timestamp": self._iso_now(),
                },
                broadcast=False,
            )
            raise GameError("Stale state version.", code="stale_state", status=409)
        if request_id is not None and self.active_request is not None and self.active_request.request_id != request_id:
            self._emit(
                "STALE_REQUEST_REJECTED",
                {
                    "event": "STALE_REQUEST_REJECTED",
                    "side": side,
                    "request_id": request_id,
                    "active_request_id": self.active_request.request_id,
                    "timestamp": self._iso_now(),
                },
                broadcast=False,
            )
            raise GameError("Stale request id.", code="stale_request", status=409)
        if self.engine.turn() != side:
            raise GameError("Internal turn mismatch.", code="internal_error", status=500)

        # ---- atomic acceptance-vs-timeout resolution (monotonic clock) ----
        now = self._clock_fn()
        if self.clocks.is_total_expired(now):
            self._handle_total_timeout_locked(now)
            raise GameError("Total match time expired.", code="timeout_total", status=409)
        if self.clocks.is_move_expired(now):
            self._handle_move_timeout_locked(side, now)
            raise GameError("Move time expired — turn skipped.", code="timeout_skipped", status=409)

        uci = move.uci() if isinstance(move, chess.Move) else ""
        if actor == "ai" and not is_strict_uci(uci):
            self._emit(
                "ILLEGAL_MOVE",
                {
                    "event": "ILLEGAL_MOVE",
                    "player": side,
                    "actor": actor,
                    "attempt": 1,
                    "proposed": uci[:80],
                    "error": "move does not match strict UCI format",
                    "timestamp": self._iso_now(),
                },
                broadcast=False,
            )
            raise GameError(f"Illegal move {uci}", code="illegal_move", status=400)
        if not isinstance(move, chess.Move) or move not in self.engine.board.legal_moves:
            self._emit(
                "ILLEGAL_MOVE",
                {
                    "event": "ILLEGAL_MOVE",
                    "player": side,
                    "actor": actor,
                    "attempt": 1,
                    "proposed": uci[:80],
                    "error": "not a legal move in the current position",
                    "timestamp": self._iso_now(),
                },
                broadcast=False,
            )
            raise GameError(f"Illegal move {uci}", code="illegal_move", status=400)
        move_duration_ms = round(max(0.0, float(self.clocks.elapsed_move())) * 1000.0, 3)
        chess_move_number = int(self.current_move_number)
        record = self.engine.apply_move(
            move,
            actor=actor,
            comment=comment,
            latency_ms=latency_ms,
            reasoning_effort=reasoning_effort,
            turn_id=turn_id,
            warnings=warnings,
            timestamp=time.time(),
            ply=len(self.history) + 1,
            move_number=chess_move_number,
        )
        if side == "black":
            self.current_move_number += 1
        self._last_rejected_move.pop(side, None)
        record.match_id = self.match_id
        record.move_id = f"{self.match_id}-m{len(self.history) + 1}"
        record.board_version_before = self.state_version
        record.duration_ms = move_duration_ms
        self.history.append(record)
        self.position_log.append(
            {
                "kind": "move",
                "move_id": record.move_id,
                "uci": record.uci,
                "color": record.color,
                "ply": record.ply,
                "turn_id": turn_id,
                "actor": actor,
            }
        )
        self._bump_state_version_locked()
        record.board_version_after = self.state_version
        stats = self.stats.for_side(side)
        if actor == "ai":
            stats.record_success(latency_ms or 0.0, prompt_tokens, completion_tokens)
        if record.captured:
            stats.captures += 1
        # A player who moved has consumed their timeout notices for this turn.
        if side in self.pending_timeout_notices:
            self.pending_timeout_notices[side] = []
        if side in self.pending_timeout_events:
            self.pending_timeout_events[side] = []

        # ---- state-integrity verification + immutable move audit ----
        if not self._verify_integrity_locked():
            raise GameError(
                "CRITICAL TAMPER_DETECTED: board does not match replayed history.",
                code="tamper_detected",
                status=500,
            )
        self._append_move_audit_locked(record, side=side, raw_response=raw_response)
        if self.halted:
            raise GameError(
                "CRITICAL TAMPER_DETECTED: move audit chain invalid.",
                code="tamper_detected",
                status=500,
            )
        # Dual-history architecture: only accepted legal moves are appended to
        # chess_history.jsonl; events/timeouts live in event_history.jsonl.
        chess_saved = self.storage.append_chess_history(
            {
                "match_id": self.match_id,
                "move_id": record.move_id,
                "move_number": record.move_number,
                "ply": record.ply,
                "side": side,
                "color": side,
                "uci": record.uci,
                "san": record.san,
                "from": record.from_square,
                "to": record.to_square,
                "promotion": record.promotion,
                "captured": record.captured,
                "captured_color": record.captured_color,
                "is_check": record.is_check,
                "is_checkmate": record.is_checkmate,
                "fen_before": record.fen_before,
                "fen_after": record.fen_after,
                "duration_ms": record.duration_ms,
                "latency_ms": record.latency_ms,
                "previous_board_version": record.board_version_before,
                "resulting_board_version": record.board_version_after,
                "actor": actor,
                "turn_id": turn_id,
                "timestamp": self._iso_now(),
            }
        )
        if chess_saved is None:
            self._emit(
                "chess_history_write_failed",
                {"message": self.storage.last_error or "could not append chess_history.jsonl"},
                broadcast=False,
            )

        outcome = self.engine.outcome()
        if outcome.over:
            self._emit(
                "move_accepted",
                {"move": record.to_dict(), "actor": actor, "side": side, "turn_id": turn_id},
                persist=False,
                broadcast=False,
            )
            self._finish_locked(outcome.winner, outcome.reason or "game_over", outcome.detail)
            return record
        # Advance to the next turn.
        self.turn_counter += 1
        self.turn_id = f"t{self.turn_counter}"
        self.active_side = other_color(side)
        self._bump_state_version_locked()
        self.last_warnings = []
        self.clocks.new_turn(self._clock_fn())
        self._stall_warned = False
        self.error_state = None
        nxt = self.active_side
        if self._is_ai(nxt):
            self.status_text = (
                f"{self._side_title(side)} played {record.san}. "
                f"{self._side_title(nxt)} ({self._player_name(nxt)}) is thinking…"
            )
        else:
            self.status_text = f"{self._side_title(side)} played {record.san}. {self._side_title(nxt)} to move."
        self._emit(
            "move_accepted",
            {
                "move": record.to_dict(),
                "actor": actor,
                "side": side,
                "turn_id": turn_id,
                "next_side": nxt,
                "next_turn_id": self.turn_id,
                "state_version": self.state_version,
            },
            persist=True,
        )
        if self._is_ai(nxt):
            self._schedule_ai_turn()
        return record

    # ------------------------------------------------------------ AI turn loop
    def _schedule_ai_turn(self) -> None:
        if self._closed:
            return
        if self.state != "running":
            return
        if not self._is_ai(self.active_side):
            return
        if self.ai_task is not None and not self.ai_task.done():
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        self.ai_task = loop.create_task(self._run_ai_turn(self.active_side, self.turn_id))

    async def _run_ai_turn(self, side: str, turn_id: str) -> None:
        current = asyncio.current_task()
        try:
            await self._ai_turn_loop(side, turn_id)
        except asyncio.CancelledError:
            pass
        except Exception as exc:  # noqa: BLE001
            try:
                async with self._lock:
                    if self.state == "running" and self.turn_id == turn_id and self.active_side == side:
                        active = self.active_request
                        if active is not None and active.turn_id == turn_id:
                            self._finalize_activity_locked(
                                active,
                                "error",
                                error={"category": "controller", "message": str(exc)[:300]},
                                message=f"Unexpected controller error: {exc}",
                            )
                        self._enter_ai_error_locked(side, turn_id, f"Unexpected controller error: {exc}")
            except Exception:  # noqa: BLE001
                pass
        finally:
            try:
                if (
                    not self._closed
                    and self.state == "running"
                    and self._is_ai(self.active_side)
                    and self.error_state is None
                ):
                    existing = self.ai_task
                    if existing is None or existing is current or existing.done():
                        self.ai_task = None
                        self._schedule_ai_turn()
            except Exception:  # noqa: BLE001
                pass

    def _remaining_budget(self, now: float | None = None) -> float | None:
        rems = [r for r in (self.clocks.remaining_move(now), self.clocks.remaining_total(now)) if r is not None]
        return min(rems) if rems else None

    def _build_ai_context_locked(
        self,
        side: str,
        *,
        attempt: int,
        previous_error: str | None,
        previous_move: str | None,
        resubmitted_for: str | None,
    ) -> dict[str, Any]:
        now = self._clock_fn()
        snapshot_ts = self._iso_now()
        try:
            snapshot = build_verified_snapshot(
                self.engine.board,
                match_id=self.match_id,
                board_version=self.state_version,
                snapshot_timestamp=snapshot_ts,
            )
        except BoardContextError as exc:
            self._emit(
                "CONTEXT_INCONSISTENT",
                {"side": side, "error": str(exc)[:300], "turn_id": self.turn_id},
                broadcast=False,
            )
            self._emit(
                "CONTEXT_INCOMPLETE",
                {
                    "side": side,
                    "error": "Board snapshot could not be validated; AI request blocked.",
                    "turn_id": self.turn_id,
                },
                broadcast=False,
            )
            raise GameError(
                f"Application-state context integrity error: {exc}",
                code="context_integrity",
                status=500,
            )

        previous: list[str] = []
        # Previous-match memory is injected on the first turn of a new game only
        # (keeps token budget focused on the authoritative current board).
        if (
            self.options.get("previous_match_memory", True)
            and self.match_history
            and not any(rec.color == side for rec in self.history)
        ):
            cfg = self.configs.get(side)
            other = "black" if side == "white" else "white"
            opponent_cfg = self.configs.get(other)
            my_identity = current_identity(side, cfg) if cfg is not None else None
            opp_identity = current_identity(other, opponent_cfg) if opponent_cfg is not None else None
            opening = [rec.san for rec in self.history[:8]]
            previous = build_memory_context(
                self.match_history,
                side,
                my_identity=my_identity,
                opponent_identity=opp_identity,
                scope=str(self.options.get("memory_scope", "shared")),
                budget_chars=int(self.options.get("memory_budget_chars", DEFAULT_CONTEXT_CHARS)),
                opening_moves=opening,
            )
        cfg_side = self.configs.get(side)
        reasoning_effort = cfg_side.reasoning_effort if cfg_side is not None else "auto"
        timeout_notices = list(self.pending_timeout_notices.get(side, []))
        pending_timeout_events = list(self.pending_timeout_events.get(side, []))
        reasoning_notices = list(self.pending_reasoning_notices.get(side, []))
        if reasoning_notices:
            self.pending_reasoning_notices[side] = []
        context = build_turn_context(
            snapshot,
            side=side,
            history=self.history,
            timeout_count=dict(self.timeout_count),
            timeout_events=self.timeout_events,
            pending_timeout_events=pending_timeout_events,
            timeout_notices=timeout_notices,
            captured=self.engine.capture_ledger(self.history),
            clock=self.clocks.snapshot(now),
            legal_moves=snapshot.legal_moves,
            chat=[{"side": m["side"], "text": m["text"]} for m in self.chat[-8:]],
            commentary_enabled=bool(self.options.get("ai_commentary", True)),
            previous_matches=previous,
            status_text=self.status_text,
            reasoning_effort=reasoning_effort,
            reasoning_notices=reasoning_notices,
            # Warnings are human-UI milestones only and are intentionally NOT
            # injected into the AI turn context.
            warnings=[],
            rule_changes=list(self.rule_changes[-8:]),
            attempt=attempt,
            previous_error=previous_error,
            previous_move=previous_move,
            resubmitted_for=resubmitted_for,
            match_id=self.match_id,
            turn_id=self.turn_id,
            state_version=self.state_version,
            snapshot_timestamp=snapshot_ts,
            event_seq=self.event_seq,
            current_move_number=self.current_move_number,
            player_identity=self._player_public(side),
            player_name=self._player_name(side),
            model=cfg_side.model if cfg_side is not None else "",
            provider=cfg_side.provider if cfg_side is not None else "",
        )
        # Log timeout notices once per notified player/event with board FEN at
        # notice time (append-only timeout_events.jsonl).
        for ev in pending_timeout_events:
            key = (
                f"{side}|{ev.get('player')}|{ev.get('turn_id')}|"
                f"{ev.get('timeout_count_for_player')}|{ev.get('kind')}"
            )
            if key in self._logged_timeout_notice_keys:
                continue
            self._logged_timeout_notice_keys.add(key)
            last_side = ev.get("player")
            last_move = (
                context.get("last_accepted_move_by_white")
                if last_side == "white"
                else context.get("last_accepted_move_by_black")
            )
            self.storage.append_timeout_event(
                {
                    "event": "SELF_TIMEOUT_NOTICE" if ev.get("kind") == "self_timeout" else "OPPONENT_TIMEOUT_NOTICE",
                    "notified_player": side,
                    "timed_out_player": last_side,
                    "move_number": ev.get("move_number"),
                    "move_time_limit_seconds": ev.get("move_time_limit_seconds"),
                    "elapsed_seconds": ev.get("elapsed_seconds"),
                    "timeout_count_for_player": ev.get("timeout_count_for_player"),
                    "timeout_counts": dict(self.timeout_count),
                    f"{last_side or 'player'}_last_actual_move": (last_move or {}).get("uci"),
                    f"{last_side or 'player'}_last_actual_move_san": (last_move or {}).get("san"),
                    f"{last_side or 'player'}_timeout_count": self.timeout_count.get(last_side or "", 0),
                    "board_fen_at_notice": snapshot.fen,
                    "board_hash": snapshot.board_hash,
                    "turn_id": self.turn_id,
                    "state_version": self.state_version,
                    "timestamp": ev.get("timestamp") or self._iso_now(),
                }
            )
        return context

    def _context_inspector_payload_locked(
        self,
        side: str,
        context: dict[str, Any],
        system_prompt: str,
        user_prompt: str,
        cfg: PlayerConfig,
    ) -> dict[str, Any]:
        clock = context.get("clock") or {}
        payload = {
            "side": side,
            "player_name": self._player_name(side),
            "model": cfg.model,
            "provider": cfg.provider,
            "match_id": self.match_id,
            "turn_id": self.turn_id,
            "snapshot_id": f"{self.match_id}:{self.turn_id}:{self.state_version}",
            "board_state_version": self.state_version,
            "snapshot_timestamp": context.get("snapshot_timestamp"),
            "active_player": self.active_side,
            "side_to_move": context.get("side_to_move"),
            "fen": context.get("fen"),
            "board_hash": context.get("board_hash"),
            "ascii_board": context.get("ascii_board"),
            "pieces": context.get("pieces"),
            "square_map": context.get("square_map"),
            "in_check": context.get("check_status"),
            "game_status": context.get("game_status"),
            "castling": context.get("castling"),
            "castling_xfen": context.get("castling_xfen"),
            "en_passant": context.get("en_passant"),
            "halfmove_clock": context.get("halfmove_clock"),
            "fullmove_number": context.get("fullmove_number"),
            "latest_move": context.get("latest_move"),
            "last_accepted_chess_move": context.get("last_accepted_chess_move"),
            "last_accepted_move_by_white": context.get("last_accepted_move_by_white"),
            "last_accepted_move_by_black": context.get("last_accepted_move_by_black"),
            "recent_moves": context.get("recent_moves"),
            "chess_history_count": len(self.history),
            "chess_history_seq": len(self.history),
            "current_move_number": self.current_move_number,
            "event_history_seq": self.event_seq,
            "timeout_count": context.get("timeout_count"),
            "timeout_events": context.get("pending_timeout_events") or (context.get("timeout_events") or [])[-4:],
            "legal_moves": context.get("legal_moves"),
            "reasoning_effort": context.get("reasoning_effort"),
            "remaining_move": clock.get("remaining_move"),
            "remaining_total": clock.get("remaining_total"),
            "elapsed_total": clock.get("elapsed_total"),
            "snapshot": context.get("board_snapshot"),
            "system_prompt": system_prompt,
            "user_prompt": user_prompt,
        }
        return payload

    async def _ai_turn_loop(self, side: str, turn_id: str) -> None:
        attempt = 0
        invalid_failures = 0
        provider_failures = 0
        previous_error: str | None = None
        previous_move: str | None = None
        resubmit_notice: str | None = None

        while True:
            context: dict[str, Any] = {}
            system_prompt = ""
            user_prompt = ""
            chess_budget: float | None = None
            async with self._lock:
                if self.state != "running" or self.turn_id != turn_id or self.active_side != side:
                    return
                cfg = self.configs.get(side)
                provider = self.providers.get(side)
                if cfg is None or provider is None or cfg.kind != "ai":
                    return
                attempt += 1
                self.request_counter += 1
                request_id = f"{turn_id}-r{self.request_counter}"
                caps = self.capabilities.get(side)
                context = self._build_ai_context_locked(
                    side,
                    attempt=attempt,
                    previous_error=previous_error,
                    previous_move=previous_move,
                    resubmitted_for=resubmit_notice,
                )
                system_prompt = self._scrub_prompt_locked(
                    build_system_prompt(
                        side,
                        commentary_enabled=bool(self.options.get("ai_commentary", True)),
                        reviews_enabled=bool(self.options.get("post_game_reviews", True)),
                        memory_enabled=bool(self.options.get("previous_match_memory", True)),
                    )
                )
                user_prompt = self._scrub_prompt_locked(build_turn_prompt(context))
                inspector_payload = self._context_inspector_payload_locked(
                    side, context, system_prompt, user_prompt, cfg
                )
                self.ai_contexts[side] = inspector_payload
                compact_history = dict(inspector_payload)
                compact_history["user_prompt"] = user_prompt[:4000]
                compact_history["system_prompt"] = system_prompt[:4000]
                self.ai_context_history.append(compact_history)
                if len(self.ai_context_history) > 12:
                    del self.ai_context_history[:-12]
                now = self._clock_fn()
                budget = self._remaining_budget(now)
                if self.clocks.is_total_expired(now):
                    self._handle_total_timeout_locked(now)
                    return
                if self.clocks.is_move_expired(now) or (budget is not None and budget <= 0):
                    self._handle_move_timeout_locked(side, now)
                    return
                request_state_version = self.state_version
                chess_budget = budget if budget is not None and budget > 0 else None
                effective_timeout: float | None = None
                candidates = [v for v in (budget, cfg.generation_timeout) if v is not None]
                if candidates:
                    effective_timeout = max(0.05, min(candidates))
                request_id_for_cb = request_id

                def on_stream(kind: str, text: str, meta: dict[str, Any]) -> bool:
                    self._on_provider_stream(request_id_for_cb, side, kind, text, meta)
                    # Move-first: stop the stream as soon as a complete JSON
                    # object with a legal move has arrived; optional commentary
                    # or explanations after it must never delay the move.
                    if kind == "content":
                        active = self.active_request
                        if active is not None and active.request_id == request_id:
                            content = active.content_preview
                            if content.rstrip().endswith("}"):
                                for obj in _iter_json_dicts(content):
                                    if isinstance(obj, dict) and isinstance(obj.get("move"), str):
                                        parsed_stream = parse_model_move(json.dumps(obj), self.engine.board)
                                        if parsed_stream.ok and not parsed_stream.suspicious_keys:
                                            return True
                                        break
                    return False

                def on_provider_retry(info: dict[str, Any]) -> None:
                    try:
                        self._emit(
                            "provider_retry",
                            {
                                "side": side,
                                "turn_id": turn_id,
                                "request_id": request_id,
                                "attempt": info.get("attempt"),
                                "next_attempt": info.get("next_attempt"),
                                "retry_delay_ms": info.get("retry_delay_ms"),
                                "provider": info.get("provider") or cfg.provider,
                                "model": info.get("model") or cfg.model,
                                "error_code": info.get("error_code"),
                                "error_message": info.get("error_message"),
                                "error_category": info.get("error_category"),
                                "status_code": info.get("status_code"),
                                "isolation_client_id": info.get("isolation_client_id"),
                                "source": "provider_adapter",
                            },
                            broadcast=True,
                        )
                    except Exception:  # noqa: BLE001 - observer failure is non-fatal
                        pass

                req = GenerationRequest(
                    request_id=request_id,
                    model=cfg.model,
                    system_prompt=system_prompt,
                    user_prompt=user_prompt,
                    reasoning_effort=cfg.reasoning_effort,
                    temperature=cfg.temperature,
                    max_tokens=cfg.max_tokens,
                    timeout=effective_timeout,
                    on_stream=on_stream,
                    stream=cfg.stream,
                    extra={"provider_retry_cb": on_provider_retry},
                )
                attempt_task = asyncio.create_task(provider.generate(req))
                self.active_request = ActiveRequest(
                    request_id=request_id,
                    turn_id=turn_id,
                    side=side,
                    attempt=attempt,
                    started_at_mono=now,
                    task=attempt_task,
                    provider=cfg.provider,
                    model=cfg.model,
                    reasoning_effort=cfg.reasoning_effort,
                    started_wall=time.time(),
                    stage="request_sent",
                    streaming=bool(cfg.stream),
                    updated_at=time.time(),
                    state_version=request_state_version,
                    turn_token=self.turn_counter,
                )
                self._cancel_reason = None
                self._resubmit_notice = None
                self._stall_warned = False
                self.error_state = None
                self.status_text = f"{self._side_title(side)} ({self._player_name(side)}) is thinking…"
                self._emit(
                    "ai_thinking",
                    {
                        "side": side,
                        "turn_id": turn_id,
                        "request_id": request_id,
                        "attempt": attempt,
                        "model": cfg.model,
                        "provider": cfg.provider,
                        "reasoning_effort": cfg.reasoning_effort,
                        "stage": "request_sent",
                        "streaming": bool(cfg.stream),
                    },
                    broadcast=True,
                )
                self._publish_activity_locked(self.active_request, stage="request_sent")

            # ---- wait for the generation outside the lock ----
            # Chess deadlines are enforced independently of the model with a
            # hard asyncio.wait_for; unlimited-time modes run without a chess
            # wait_for (provider operational timeouts still apply internally).
            result: GenerationResult | None = None
            try:
                if chess_budget is not None:
                    result = await asyncio.wait_for(attempt_task, timeout=max(0.05, float(chess_budget)))
                else:
                    result = await attempt_task
            except asyncio.TimeoutError:
                async with self._lock:
                    active = self.active_request
                    if active is not None and active.request_id == request_id:
                        self.active_request = None
                    if self.state != "running" or self.turn_id != turn_id or self.active_side != side:
                        return
                    deadline_now = self._clock_fn()
                    if self.clocks.is_total_expired(deadline_now):
                        self._handle_total_timeout_locked(deadline_now)
                    else:
                        self._handle_move_timeout_locked(side, forced_reason="hard_deadline")
                return
            except asyncio.CancelledError:
                resubmit = False
                async with self._lock:
                    active = self.active_request
                    if active is not None and active.request_id == request_id:
                        self.active_request = None
                    reason = self._cancel_reason
                    if (
                        reason in ("rule_change", "swap")
                        and self.state == "running"
                        and self.turn_id == turn_id
                        and self.active_side == side
                    ):
                        resubmit = True
                        resubmit_notice = self._resubmit_notice or (
                            "player configuration changed mid-match"
                            if reason == "swap"
                            else "clock/rule change"
                        )
                        self.stats.for_side(side).record_retry()
                        self._cancel_reason = None
                        self._resubmit_notice = None
                    self._finalize_activity_locked(
                        active if active and active.request_id == request_id else None,
                        "cancelled",
                        cancel_reason=reason,
                        resubmitted=resubmit,
                        message=(
                            "Request cancelled and resubmitted: " + str(resubmit_notice)
                            if resubmit
                            else f"Request cancelled ({reason or 'cancelled'})."
                        ),
                    )
                if resubmit:
                    continue
                return
            except ProviderError as exc:
                async with self._lock:
                    active = self.active_request
                    if active is not None and active.request_id == request_id:
                        self.active_request = None
                    if self.state != "running" or self.turn_id != turn_id or self.active_side != side:
                        return
                    stats = self.stats.for_side(side)
                    stats.record_provider_error()
                    self._emit(
                        "provider_error",
                        {
                            "side": side,
                            "turn_id": turn_id,
                            "request_id": request_id,
                            "attempt": attempt,
                            "error": exc.to_dict(),
                        },
                        broadcast=True,
                    )
                    self.storage.log_model_call(
                        request_id,
                        side,
                        {
                            "event": "provider_error",
                            "attempt": attempt,
                            "model": cfg.model,
                            "provider": cfg.provider,
                            "reasoning_effort": cfg.reasoning_effort,
                            "error": exc.to_dict(),
                            "exposed_reasoning": (
                                active.reasoning_preview[:8000] if active and active.request_id == request_id else ""
                            ),
                            "board_hash": context.get("board_hash"),
                            "snapshot_id": f"{self.match_id}:{turn_id}:{request_state_version}",
                            "chess_history_count": len(self.history),
                            "chess_history_seq": len(self.history),
                            "event_history_seq": self.event_seq,
                            "timeout_notices_included": bool(
                                context.get("pending_timeout_events") or context.get("timeout_notices")
                            ),
                            "timeout_events": context.get("pending_timeout_events") or [],
                            "system_prompt": system_prompt,
                            "user_prompt": user_prompt,
                            "context_snapshot": {
                                "fen": context.get("fen"),
                                "ascii_board": context.get("ascii_board"),
                                "pieces": context.get("pieces"),
                                "square_map": context.get("square_map"),
                                "side_to_move": context.get("side_to_move"),
                                "in_check": context.get("check_status"),
                                "castling_xfen": context.get("castling_xfen"),
                                "en_passant": context.get("en_passant"),
                                "halfmove_clock": context.get("halfmove_clock"),
                                "fullmove_number": context.get("fullmove_number"),
                                "legal_moves": context.get("legal_moves"),
                                "latest_move": context.get("latest_move"),
                                "last_accepted_move_by_white": context.get("last_accepted_move_by_white"),
                                "last_accepted_move_by_black": context.get("last_accepted_move_by_black"),
                                "timeout_count": context.get("timeout_count"),
                                "board_hash": context.get("board_hash"),
                            },
                        },
                    )
                    provider_failures += 1
                    previous_error = None
                    previous_move = None
                    resubmit_notice = None
                    budget_now = self._remaining_budget(self._clock_fn())
                    can_retry = (
                        exc.retryable
                        and provider_failures <= self.max_provider_retries
                        and (budget_now is None or budget_now > 0.05)
                    )
                    self._finalize_activity_locked(
                        active if active and active.request_id == request_id else None,
                        "error",
                        error=exc.to_dict(),
                        will_retry=bool(can_retry),
                        message=f"Provider error: {exc.message}",
                    )
                    if not can_retry:
                        if budget_now is not None and budget_now <= 0.05:
                            return  # let the ticker apply the timeout
                        self._enter_ai_error_locked(
                            side,
                            turn_id,
                            f"Provider error after {attempt} attempt(s): {exc.message}",
                        )
                        return
                    stats.record_retry()
                    delay = exc.retry_after if exc.retry_after is not None else self.retry_backoff[
                        min(provider_failures - 1, len(self.retry_backoff) - 1)
                    ]
                    if budget_now is not None:
                        delay = min(delay, max(0.0, budget_now - 0.02))
                    self._emit(
                        "provider_retry",
                        {
                            "side": side,
                            "turn_id": turn_id,
                            "request_id": request_id,
                            "attempt": attempt,
                            "next_attempt": attempt + 1,
                            "retry_delay_ms": int(round(max(0.0, delay) * 1000.0)),
                            "provider": cfg.provider,
                            "model": cfg.model,
                            "error_code": exc.code or exc.category,
                            "error_message": exc.message,
                            "error_category": exc.category,
                            "status_code": exc.status_code,
                            "source": "controller",
                        },
                        broadcast=True,
                    )
                if delay > 0:
                    await asyncio.sleep(delay)
                continue
            except Exception as exc:  # noqa: BLE001 - unexpected adapter bug
                async with self._lock:
                    active = self.active_request
                    if active is not None and active.request_id == request_id:
                        self.active_request = None
                    if self.state != "running" or self.turn_id != turn_id or self.active_side != side:
                        return
                    self.stats.for_side(side).record_provider_error()
                    self._emit(
                        "provider_error",
                        {
                            "side": side,
                            "turn_id": turn_id,
                            "request_id": request_id,
                            "attempt": attempt,
                            "error": {"category": "unexpected", "message": str(exc)[:300], "retryable": False},
                        },
                    )
                    self._finalize_activity_locked(
                        active if active and active.request_id == request_id else None,
                        "error",
                        error={"category": "unexpected", "message": str(exc)[:300], "retryable": False},
                        will_retry=False,
                        message=f"Unexpected adapter error: {exc}",
                    )
                    self._enter_ai_error_locked(side, turn_id, f"Unexpected adapter error: {exc}")
                    return

            # ---- process a completed generation ----
            async with self._lock:
                active = self.active_request
                stale_reason: str | None = None
                if active is None or active.request_id != request_id:
                    stale_reason = "request is no longer active"
                elif self.state != "running" or self.turn_id != turn_id or self.active_side != side:
                    stale_reason = "turn/state changed"
                elif active.state_version != self.state_version:
                    stale_reason = "state version changed"
                elif active.side != side or active.turn_token != self.turn_counter:
                    stale_reason = "request ownership changed"
                now_accept = self._clock_fn()
                if stale_reason is None:
                    if self.clocks.is_total_expired(now_accept):
                        self._handle_total_timeout_locked(now_accept)
                        return
                    if self.clocks.is_move_expired(now_accept):
                        self._handle_move_timeout_locked(side, now_accept)
                        return
                if stale_reason is not None:
                    # Stale/delayed response from a cancelled/superseded request:
                    # it may never mutate the board or clocks.
                    if active is not None and active.request_id == request_id:
                        self._finalize_activity_locked(active, "cancelled", message="Stale response ignored.")
                        if self.active_request is active:
                            self.active_request = None
                    self._emit(
                        "stale_response_ignored",
                        {
                            "side": side,
                            "request_id": request_id,
                            "turn_id": turn_id,
                            "reason": stale_reason,
                        },
                        broadcast=False,
                    )
                    return
                stats = self.stats.for_side(side)
                parsed = parse_model_move(result.text, self.engine.board)
                streamed_reasoning = getattr(result, "reasoning_text", "") or ""
                if not streamed_reasoning and active is not None and active.request_id == request_id:
                    streamed_reasoning = active.reasoning_preview
                self.storage.log_model_call(
                    request_id,
                    side,
                    {
                        "event": "model_response",
                        "attempt": attempt,
                        "model": cfg.model,
                        "provider": cfg.provider,
                        "reasoning_effort": cfg.reasoning_effort,
                        "latency_ms": result.latency_ms,
                        "ttft_ms": result.ttft_ms,
                        "finish_reason": result.finish_reason,
                        "prompt_tokens": result.prompt_tokens,
                        "completion_tokens": result.completion_tokens,
                        "raw_text": result.text[:4000],
                        "streamed": bool(getattr(result, "streamed", False)),
                        "exposed_reasoning": streamed_reasoning[:8000],
                        "parsed": parsed.to_dict(),
                        "board_hash": context.get("board_hash"),
                        "snapshot_id": f"{self.match_id}:{turn_id}:{request_state_version}",
                        "chess_history_count": len(self.history),
                        "chess_history_seq": len(self.history),
                        "event_history_seq": self.event_seq,
                        "timeout_notices_included": bool(
                            context.get("pending_timeout_events") or context.get("timeout_notices")
                        ),
                        "timeout_events": context.get("pending_timeout_events") or [],
                        "system_prompt": system_prompt,
                        "user_prompt": user_prompt,
                        "context_snapshot": {
                            "fen": context.get("fen"),
                            "ascii_board": context.get("ascii_board"),
                            "pieces": context.get("pieces"),
                            "square_map": context.get("square_map"),
                            "side_to_move": context.get("side_to_move"),
                            "in_check": context.get("check_status"),
                            "castling_xfen": context.get("castling_xfen"),
                            "en_passant": context.get("en_passant"),
                            "halfmove_clock": context.get("halfmove_clock"),
                            "fullmove_number": context.get("fullmove_number"),
                            "legal_moves": context.get("legal_moves"),
                            "latest_move": context.get("latest_move"),
                            "last_accepted_move_by_white": context.get("last_accepted_move_by_white"),
                            "last_accepted_move_by_black": context.get("last_accepted_move_by_black"),
                            "timeout_count": context.get("timeout_count"),
                            "board_hash": context.get("board_hash"),
                        },
                    },
                )
                final_activity = (
                    self._activity_payload_locked(active, stage="completed")
                    if active is not None and active.request_id == request_id
                    else {}
                )
                final_activity.update(
                    {
                        "request_id": request_id,
                        "side": side,
                        "turn_id": turn_id,
                        "attempt": attempt,
                        "model": cfg.model,
                        "provider": cfg.provider,
                        "stage": "completed" if parsed.ok else "response_rejected",
                        "done": True,
                        "content_preview": result.text[-4000:],
                        "reasoning_text": streamed_reasoning[-8000:],
                        "reasoning_exposed": bool(streamed_reasoning),
                        "reasoning_available": bool(streamed_reasoning),
                        "ttft_ms": result.ttft_ms if result.ttft_ms is not None else final_activity.get("ttft_ms"),
                        "latency_ms": result.latency_ms,
                        "prompt_tokens": result.prompt_tokens,
                        "completion_tokens": result.completion_tokens,
                        "finish_reason": result.finish_reason,
                        "streamed": bool(getattr(result, "streamed", False)),
                        "parse_ok": parsed.ok,
                        "proposed_move": parsed.move_uci if parsed.ok else None,
                        "error": None if parsed.ok else parsed.error,
                        "updated_at": time.time(),
                    }
                )
                self.last_activity = dict(final_activity)
                if self.options.get("activity_panel", True):
                    try:
                        self._broadcast({"type": "activity", "activity": final_activity, "match_id": self.match_id})
                    except Exception:  # noqa: BLE001
                        pass
                self._emit("ai_activity", final_activity, persist=False, broadcast=False)
                if not parsed.ok:
                    stats.record_invalid(parsed.error_kind or "parse")
                    if result.prompt_tokens:
                        stats.prompt_tokens += result.prompt_tokens
                    if result.completion_tokens:
                        stats.completion_tokens += result.completion_tokens
                    invalid_failures += 1
                    if self.active_request is active:
                        self.active_request = None
                    self._emit(
                        "move_rejected",
                        {
                            "side": side,
                            "actor": "ai",
                            "turn_id": turn_id,
                            "request_id": request_id,
                            "attempt": attempt,
                            "proposed": parsed.move_uci or parsed.raw_excerpt[:80],
                            "error": parsed.error,
                            "error_kind": parsed.error_kind,
                            "extracted_via": parsed.extracted_via,
                            "extra_keys": parsed.extra_keys,
                            "suspicious_keys": parsed.suspicious_keys,
                            "comment": parsed.comment,
                            "latency_ms": result.latency_ms,
                        },
                        broadcast=True,
                    )
                    self._emit(
                        "ILLEGAL_MOVE",
                        {
                            "event": "ILLEGAL_MOVE",
                            "player": side,
                            "side": side,
                            "actor": "ai",
                            "turn_id": turn_id,
                            "request_id": request_id,
                            "attempt": attempt,
                            "proposed": parsed.move_uci or parsed.raw_excerpt[:80],
                            "error": parsed.error,
                            "error_kind": parsed.error_kind,
                            "raw_response": result.text[:2000],
                            "timestamp": self._iso_now(),
                        },
                        broadcast=False,
                    )
                    previous_error = parsed.error or "invalid response"
                    previous_move = parsed.raw_excerpt[:200]
                    self._last_rejected_move[side] = (parsed.move_uci or parsed.raw_excerpt or "")[:80]
                    resubmit_notice = None
                    budget_now = self._remaining_budget(self._clock_fn())
                    if budget_now is not None and budget_now <= 0.05:
                        return
                    if invalid_failures >= self.max_invalid_retries:
                        if self.clocks.move_limit is not None:
                            # Limited move-time games: retry failure converges on
                            # the same turn-skip outcome as a timer expiry.
                            self._handle_move_timeout_locked(
                                side,
                                forced_reason="illegal_move_retries_exhausted",
                                last_illegal_move=previous_move,
                            )
                            return
                        self._enter_ai_error_locked(
                            side,
                            turn_id,
                            f"Model failed to provide a legal move after {invalid_failures} attempts: {parsed.error}",
                        )
                        return
                    stats.record_retry()
                    delay = 0.0
                else:
                    if parsed.chat:
                        if getattr(parsed, "chat_truncated", False):
                            self._emit(
                                "COMMENT_TRUNCATED",
                                {
                                    "event": "COMMENT_TRUNCATED",
                                    "player": side,
                                    "side": side,
                                    "max_words": MAX_CHAT_WORDS,
                                    "text": parsed.chat,
                                    "timestamp": self._iso_now(),
                                },
                                broadcast=False,
                            )
                        self._record_chat_locked(side, parsed.chat, actor="ai")
                    move = chess.Move.from_uci(parsed.move_uci or "")
                    effective_effort = cfg.reasoning_effort
                    if effective_effort == "auto" and caps is not None and caps.supported:
                        effective_effort = caps.default or "auto"
                    try:
                        self._commit_move_locked(
                            move,
                            actor="ai",
                            comment=parsed.comment,
                            latency_ms=result.latency_ms,
                            reasoning_effort=effective_effort,
                            turn_id=turn_id,
                            warnings=list(self.last_warnings),
                            prompt_tokens=result.prompt_tokens,
                            completion_tokens=result.completion_tokens,
                            raw_response=result.text,
                            request_id=request_id,
                            state_version=request_state_version,
                        )
                    finally:
                        if self.active_request is active:
                            self.active_request = None
                    return
            if delay > 0:
                await asyncio.sleep(delay)

    def _enter_ai_error_locked(self, side: str, turn_id: str, message: str) -> None:
        """Expose an actionable AI failure state without fabricating a move.

        With a move-time limit the clock keeps running and the normal timeout
        rule applies at the deadline.  With unlimited move time the game stays
        intact and the user can retry, undo (human game) or restart.
        """
        if self.active_request is not None and self.active_request.turn_id == turn_id:
            self.active_request = None
        self.error_state = message
        limited = self.clocks.move_limit is not None
        if limited:
            self.status_text = (
                f"{self._side_title(side)} AI error: {message} "
                "The move clock is still running; the deadline will apply the timeout rule."
            )
        else:
            self.status_text = (
                f"{self._side_title(side)} AI error: {message} "
                "No time limit is active, so the game is waiting: retry the move, undo, or restart."
            )
        self._emit(
            "ai_error",
            {
                "side": side,
                "turn_id": turn_id,
                "message": message,
                "limited_move_time": limited,
                "actionable": "Use Retry Move to ask the model again, or Undo/Restart.",
            },
            persist=True,
        )

    def _cancel_ai_task_locked(self, reason: str) -> None:
        self._cancel_reason = reason
        req = self.active_request
        if req is not None and reason in (
            "pause",
            "undo",
            "restart",
            "swap",
            "rule_change",
            "warning",
            "chat",
            "exit",
        ):
            self._emit(
                "request_cancelled",
                {
                    "side": req.side,
                    "reason": reason,
                    "request_id": req.request_id,
                    "turn_id": req.turn_id,
                },
                broadcast=False,
            )
        if req is not None and req.task is not None and not req.task.done():
            req.task.cancel()
        self.active_request = None
        task = self.ai_task
        current = asyncio.current_task()
        if task is not None and not task.done() and task is not current:
            task.cancel()
        self.ai_task = None

    # ========================================================= memory management
    @staticmethod
    def _compact_history_record(rec: dict[str, Any]) -> dict[str, Any]:
        res = rec.get("result") or {}
        white = rec.get("white") or {}
        black = rec.get("black") or {}
        return {
            "id": rec.get("id"),
            "match_id": rec.get("match_id"),
            "finished_at": rec.get("finished_at"),
            "finished_at_iso": rec.get("finished_at_iso"),
            "mode": rec.get("mode"),
            "white": {
                "kind": white.get("kind"),
                "name": white.get("name"),
                "provider": white.get("provider"),
                "model": white.get("model"),
                "reasoning_effort": white.get("reasoning_effort"),
            },
            "black": {
                "kind": black.get("kind"),
                "name": black.get("name"),
                "provider": black.get("provider"),
                "model": black.get("model"),
                "reasoning_effort": black.get("reasoning_effort"),
            },
            "result": {
                "winner": res.get("winner"),
                "winner_name": res.get("winner_name"),
                "reason": res.get("reason"),
                "text": res.get("text"),
                "pgn_result": res.get("pgn_result"),
                "is_draw": res.get("is_draw"),
            },
            "duration_s": rec.get("duration_s"),
            "moves_count": len(rec.get("moves") or []),
            "review_count": len(rec.get("reviews") or []),
            "comment_count": len(rec.get("comments") or []),
            "mistake_count": len(rec.get("key_mistakes") or []),
            "has_pgn": bool(rec.get("pgn")),
        }

    def list_match_history(self, *, limit: int = 100, offset: int = 0) -> dict[str, Any]:
        limit = max(1, min(500, int(limit)))
        offset = max(0, int(offset))
        newest = list(reversed(self.match_history))
        total = len(newest)
        rows = [self._compact_history_record(r) for r in newest[offset : offset + limit]]
        return {"total": total, "offset": offset, "limit": limit, "count": len(rows), "matches": rows}

    def search_match_history(
        self,
        query: str = "",
        *,
        side: str | None = None,
        result: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> dict[str, Any]:
        q = (query or "").strip().lower()
        side = (side or "").strip().lower() or None
        result_filter = (result or "").strip().lower() or None
        limit = max(1, min(500, int(limit)))
        offset = max(0, int(offset))
        rows: list[dict[str, Any]] = []
        for rec in reversed(self.match_history):
            if side in ("ai", "human"):
                kinds = {
                    str((rec.get("white") or {}).get("kind") or ""),
                    str((rec.get("black") or {}).get("kind") or ""),
                }
                if side not in kinds:
                    continue
            if result_filter:
                res = rec.get("result") or {}
                winner = res.get("winner")
                pgn_result = str(res.get("pgn_result") or "")
                reason = str(res.get("reason") or "").lower()
                if result_filter in ("white", "white_wins", "1-0"):
                    if winner != "white" and pgn_result != "1-0":
                        continue
                elif result_filter in ("black", "black_wins", "0-1"):
                    if winner != "black" and pgn_result != "0-1":
                        continue
                elif result_filter in ("draw", "draws", "1/2-1/2"):
                    if winner is not None and pgn_result != "1/2-1/2":
                        continue
                elif result_filter in ("win", "decisive"):
                    if winner is None:
                        continue
                elif result_filter not in (
                    "white",
                    "black",
                    "draw",
                    "draws",
                    "win",
                    "white_wins",
                    "black_wins",
                    "1-0",
                    "0-1",
                    "1/2-1/2",
                    "decisive",
                ) and result_filter not in reason:
                    continue
            if q:
                hay_parts = [
                    str(rec.get("id") or ""),
                    str(rec.get("match_id") or ""),
                    str(rec.get("pgn") or ""),
                    " ".join(str(x) for x in (rec.get("moves") or [])),
                    str((rec.get("white") or {}).get("name") or ""),
                    str((rec.get("white") or {}).get("model") or ""),
                    str((rec.get("black") or {}).get("name") or ""),
                    str((rec.get("black") or {}).get("model") or ""),
                    str((rec.get("result") or {}).get("text") or ""),
                    " ".join(
                        str(r.get("text") or "") for r in (rec.get("reviews") or []) if isinstance(r, dict)
                    ),
                    " ".join(
                        str(c.get("text") or "") for c in (rec.get("comments") or []) if isinstance(c, dict)
                    ),
                    " ".join(
                        str(m.get("note") or "") for m in (rec.get("key_mistakes") or []) if isinstance(m, dict)
                    ),
                ]
                if q not in "\n".join(hay_parts).lower():
                    continue
            rows.append(self._compact_history_record(rec))
        total = len(rows)
        return {"total": total, "offset": offset, "limit": limit, "count": len(rows[offset : offset + limit]), "matches": rows[offset : offset + limit]}

    def get_match_record(self, match_id: str) -> dict[str, Any] | None:
        for rec in reversed(self.match_history):
            if rec.get("id") == match_id or rec.get("match_id") == match_id:
                out = dict(rec)
                if not out.get("reviews"):
                    stored_reviews = self.storage.load_match_reviews(match_id) or self.storage.load_match_reviews(
                        str(rec.get("id") or "")
                    )
                    if stored_reviews:
                        out["reviews"] = stored_reviews
                if not out.get("comments"):
                    stored_comments = self.storage.load_comments(str(rec.get("match_id") or match_id))
                    if stored_comments:
                        out["comments"] = stored_comments
                return out
        stored = self.storage.load_match_record(match_id)
        if stored is not None:
            if not stored.get("reviews"):
                stored["reviews"] = self.storage.load_match_reviews(match_id)
            if not stored.get("comments"):
                stored["comments"] = self.storage.load_comments(str(stored.get("match_id") or match_id))
        return stored

    async def delete_match(self, match_id: str) -> dict[str, Any]:
        async with self._lock:
            match_id = str(match_id or "")
            kept = [
                r
                for r in self.match_history
                if r.get("id") != match_id and r.get("match_id") != match_id
            ]
            if len(kept) == len(self.match_history):
                raise GameError("Match record not found.", code="not_found", status=404)
            # Remove by both id and match_id (a match id may refer to one record).
            removed_ids = [
                str(r.get("id"))
                for r in self.match_history
                if r.get("id") == match_id or r.get("match_id") == match_id
            ]
            self.match_history = kept
            self.storage.save_match_history(self.match_history)
            for rid in removed_ids:
                self.storage.delete_match_record(rid)
            self.storage.delete_match_record(match_id)
            if self._current_summary_id in removed_ids:
                self._current_summary_id = None
            self._emit("memory_deleted", {"match_id": match_id, "remaining": len(self.match_history)})
            return {"deleted": match_id, "remaining": len(self.match_history), "state": self.get_state()}

    async def delete_matches(self, match_ids: list[str]) -> dict[str, Any]:
        async with self._lock:
            ids = {str(x) for x in (match_ids or []) if str(x)}
            removed: list[str] = []
            kept: list[dict[str, Any]] = []
            for rec in self.match_history:
                if rec.get("id") in ids or rec.get("match_id") in ids:
                    removed.append(str(rec.get("id") or rec.get("match_id")))
                else:
                    kept.append(rec)
            if removed:
                self.match_history = kept
                self.storage.save_match_history(self.match_history)
                for rid in removed:
                    self.storage.delete_match_record(rid)
                for mid in ids:
                    self.storage.delete_match_record(mid)
                if self._current_summary_id in removed:
                    self._current_summary_id = None
                self._emit("memory_deleted", {"match_ids": removed, "remaining": len(self.match_history)})
            return {"deleted": removed, "count": len(removed), "remaining": len(self.match_history)}

    async def clear_match_history(self) -> dict[str, Any]:
        async with self._lock:
            count = len(self.match_history)
            self.match_history = []
            self._current_summary_id = None
            self.storage.clear_match_history()
            self._emit("memory_cleared", {"cleared": count})
            return {"cleared": count, "remaining": 0, "state": self.get_state()}

    def export_memory(self) -> dict[str, Any]:
        package = export_memory(self.match_history)
        package["options"] = {
            "memory_scope": self.options.get("memory_scope", "shared"),
            "memory_budget_chars": self.options.get("memory_budget_chars", DEFAULT_CONTEXT_CHARS),
        }
        return package

    # ============================================================== restore
    def _restore_player_cfg(self, side: str, data: dict[str, Any] | None) -> PlayerConfig:
        data = data or {}
        kind = str(data.get("kind") or "ai")
        if kind == "human":
            return PlayerConfig(side=side, kind="human", display_name=data.get("display_name") or "Human")
        try:
            gen_timeout = self._parse_optional_timeout("generation_timeout", data.get("generation_timeout"))
        except ConfigError:
            gen_timeout = None

        def _num(key: str, default: float) -> float:
            try:
                val = float(data.get(key, default))
                return val if math.isfinite(val) and val > 0 else default
            except (TypeError, ValueError):
                return default

        return PlayerConfig(
            side=side,
            kind="ai",
            provider=str(data.get("provider") or ""),
            base_url=str(data.get("base_url") or ""),
            api_key="",  # API keys are never persisted to disk.
            model=str(data.get("model") or ""),
            reasoning_effort=str(data.get("reasoning_effort") or "auto"),
            temperature=data.get("temperature"),
            max_tokens=data.get("max_tokens"),
            display_name=data.get("display_name") or data.get("model"),
            stream=bool(data.get("stream", True)),
            generation_timeout=gen_timeout,
            connect_timeout=_num("connect_timeout", DEFAULT_CONNECT_TIMEOUT),
            header_timeout=_num("header_timeout", DEFAULT_HEADER_TIMEOUT),
            first_token_timeout=_num("first_token_timeout", DEFAULT_FIRST_TOKEN_TIMEOUT),
            idle_timeout=_num("idle_timeout", DEFAULT_IDLE_TIMEOUT),
        )

    async def restore(self) -> dict[str, Any] | None:
        """Restore the last saved match snapshot after an application restart.

        Completed games are restored fully (history, PGN, reviews, comments,
        memory).  An interrupted active game is restored as a read-only paused
        snapshot because secrets (API keys) are intentionally never persisted;
        start a New Match to continue playing with fresh provider settings.
        """
        async with self._lock:
            saved = self.storage.load_state()
            session = self.storage.load_session() or {}
            if not isinstance(saved, dict) or not saved.get("match_id") or saved.get("match_id") == "none":
                return None
            if saved.get("state") in (None, "idle") and not saved.get("history"):
                return None
            self.match_id = str(saved.get("match_id"))
            self.mode = saved.get("mode") or (
                "human_vs_ai" if saved.get("human_side") else "ai_vs_ai"
            )
            self.human_side = saved.get("human_side")
            players_src = {
                "white": (session.get("white") or (saved.get("players") or {}).get("white") or {}),
                "black": (session.get("black") or (saved.get("players") or {}).get("black") or {}),
            }
            self.configs = {
                "white": self._restore_player_cfg("white", players_src["white"]),
                "black": self._restore_player_cfg("black", players_src["black"]),
            }
            self.capabilities = {}
            raw_history = saved.get("history") or []

            # ---- anti-cheat: verify the immutable move audit chain on resume ----
            chain_ok, chain_err, chain_entries = self.storage.verify_move_audit_chain()
            if chain_ok and raw_history and not self.storage.move_audit_path.exists():
                chain_ok = False
                chain_err = "move_audit.jsonl is missing but saved history contains moves"
            if chain_ok and raw_history:
                # The audit log is append-only and shared by all matches in this
                # logs directory.  A finished match can therefore contain entries
                # from earlier games, and human undo legitimately leaves superseded
                # entries in the chain.  What must hold is that every move in the
                # saved history appears in order in this match's audit entries with
                # the exact same player / parsed move / FEN triplet.
                match_entries = [
                    e for e in chain_entries if str(e.get("match_id") or "") == self.match_id
                ]
                if not match_entries:
                    legacy_entries = [e for e in chain_entries if not e.get("match_id")]
                    if legacy_entries:
                        match_entries = legacy_entries
                if not match_entries:
                    chain_ok = False
                    chain_err = (
                        f"move_audit.jsonl has no entries for match {self.match_id} "
                        f"but saved history contains {len(raw_history)} move(s)"
                    )
                else:
                    cursor = 0
                    for move_idx, item in enumerate(raw_history, start=1):
                        if not isinstance(item, dict):
                            continue
                        uci = str(item.get("uci") or "")
                        color = str(item.get("color") or "")
                        fen_before = str(item.get("fen_before") or "")
                        fen_after = str(item.get("fen_after") or "")
                        found = False
                        while cursor < len(match_entries):
                            entry = match_entries[cursor]
                            cursor += 1
                            if (
                                str(entry.get("parsed_move") or "") == uci
                                and str(entry.get("fen_before") or "") == fen_before
                                and str(entry.get("fen_after") or "") == fen_after
                                and str(entry.get("player") or "") == color
                            ):
                                found = True
                                break
                        if not found:
                            chain_ok = False
                            chain_err = (
                                "move_audit.jsonl has no matching audit entry for saved move "
                                f"#{move_idx} ({uci or '?'}) — history and audit trail diverge"
                            )
                            break
            # ---- dual histories: verify chess_history and event_history chains ----
            chess_ok, chess_err, chess_entries = self.storage.verify_chess_history_chain()
            event_ok, event_err, event_entries = self.storage.verify_event_history_chain()
            if chain_ok and not chess_ok:
                chain_ok = False
                chain_err = f"chess_history.jsonl chain verification failed: {chess_err}"
            if chain_ok and raw_history and not self.storage.chess_history_path.exists():
                chain_ok = False
                chain_err = "chess_history.jsonl is missing but saved history contains moves"
            if chain_ok and not event_ok:
                chain_ok = False
                chain_err = f"event_history.jsonl chain verification failed: {event_err}"
            if chain_ok:
                match_event_entries = [
                    e for e in event_entries if str(e.get("match_id") or "") == self.match_id
                ]
                self.event_history_log = [dict(e) for e in match_event_entries[-1000:]]
                has_undo_event = any(e.get("event_type") == "HUMAN_UNDO" for e in match_event_entries)
                match_chess_entries = [
                    e for e in chess_entries if str(e.get("match_id") or "") == self.match_id
                ]
                if raw_history and not match_chess_entries:
                    chain_ok = False
                    chain_err = (
                        f"chess_history.jsonl has no entries for match {self.match_id} "
                        f"but saved history contains {len(raw_history)} move(s)"
                    )
                elif raw_history:
                    if len(match_chess_entries) != len(raw_history) and not has_undo_event:
                        chain_ok = False
                        chain_err = (
                            f"chess_history.jsonl has {len(match_chess_entries)} entries for this match "
                            f"but saved history has {len(raw_history)} moves and no undo event exists"
                        )
                if chain_ok and raw_history:
                    cursor = 0
                    for move_idx, item in enumerate(raw_history, start=1):
                        if not isinstance(item, dict):
                            continue
                        uci = str(item.get("uci") or "")
                        side_name = str(item.get("color") or item.get("side") or "")
                        fen_before = str(item.get("fen_before") or "")
                        fen_after = str(item.get("fen_after") or "")
                        found = False
                        while cursor < len(match_chess_entries):
                            entry = match_chess_entries[cursor]
                            cursor += 1
                            if (
                                str(entry.get("uci") or "") == uci
                                and str(entry.get("side") or "") == side_name
                                and str(entry.get("fen_before") or "") == fen_before
                                and str(entry.get("fen_after") or "") == fen_after
                            ):
                                found = True
                                break
                        if not found:
                            chain_ok = False
                            chain_err = (
                                "chess_history.jsonl has no matching entry for saved move "
                                f"#{move_idx} ({uci or '?'})"
                            )
                            break
                if chain_ok:
                    # A MOVE_TIMEOUT event must never have a fabricated chess move
                    # for the same side/move-number in chess history.
                    saved_moves = []
                    for item in raw_history:
                        if not isinstance(item, dict):
                            continue
                        fb = str(item.get("fen_before") or "").split()
                        try:
                            mn = int(fb[5]) if len(fb) > 5 else 0
                        except ValueError:
                            mn = 0
                        saved_moves.append(
                            (str(item.get("color") or item.get("side") or ""), mn, str(item.get("uci") or ""))
                        )
                    for ev in match_event_entries:
                        if ev.get("event_type") == "MOVE_TIMEOUT":
                            ev_side = str(ev.get("side") or (ev.get("details") or {}).get("player") or "")
                            try:
                                ev_move_no = int(ev.get("move_number") or 0)
                            except (TypeError, ValueError):
                                ev_move_no = 0
                            if any(m_side == ev_side and m_move == ev_move_no for m_side, m_move, _ in saved_moves):
                                chain_ok = False
                                chain_err = (
                                    "event_history.jsonl records a MOVE_TIMEOUT for "
                                    f"{ev_side} move {ev_move_no} but chess_history.jsonl contains a move for that side/move"
                                )
                                break
            if not chain_ok:
                reason = f"move_audit.jsonl chain verification failed: {chain_err}"
                self.halted = True
                self.tamper_reason = reason
                self.state = "halted"
                self.error_state = f"CRITICAL TAMPER_DETECTED: {reason}"
                self.status_text = (
                    "CRITICAL TAMPER_DETECTED — the saved match audit chain failed verification. "
                    "Resume was refused; see progress/ALERT_TAMPER.md."
                )
                self.result = None
                self.restored_from_disk = True
                self._restored_at = time.time()
                self.storage.write_tamper_alert(reason, {"match_id": self.match_id})
                self._emit(
                    "TAMPER_DETECTED",
                    {
                        "event": "CRITICAL TAMPER_DETECTED",
                        "level": "CRITICAL",
                        "reason": reason,
                        "match_id": self.match_id,
                        "timestamp": self._iso_now(),
                    },
                    persist=False,
                    broadcast=False,
                )
                return self.get_state()

            records: list[MoveRecord] = []
            for item in raw_history:
                if not isinstance(item, dict):
                    continue
                try:
                    records.append(
                        MoveRecord(
                            ply=int(item.get("ply") or len(records) + 1),
                            color=str(item.get("color") or "white"),
                            uci=str(item.get("uci") or ""),
                            san=str(item.get("san") or ""),
                            fen_before=str(item.get("fen_before") or ""),
                            fen_after=str(item.get("fen_after") or ""),
                            captured=item.get("captured"),
                            captured_color=item.get("captured_color"),
                            is_check=bool(item.get("is_check")),
                            is_checkmate=bool(item.get("is_checkmate")),
                            actor=str(item.get("actor") or "ai"),
                            comment=str(item.get("comment") or ""),
                            latency_ms=item.get("latency_ms"),
                            reasoning_effort=item.get("reasoning_effort"),
                            turn_id=item.get("turn_id"),
                            warnings=list(item.get("warnings") or []),
                            timestamp=float(item.get("timestamp") or 0.0),
                            move_id=str(item.get("move_id") or ""),
                            match_id=str(item.get("match_id") or self.match_id),
                            move_number=int(item.get("move_number") or 0),
                            from_square=str(item.get("from") or str(item.get("uci") or "")[:2]),
                            to_square=str(item.get("to") or str(item.get("uci") or "")[2:4]),
                            promotion=item.get("promotion"),
                            board_version_before=int(item.get("previous_board_version") or 0),
                            board_version_after=int(item.get("resulting_board_version") or 0),
                            duration_ms=item.get("duration_ms"),
                        )
                    )
                except (TypeError, ValueError):
                    continue
            self.history = records
            raw_position_log = saved.get("position_log")
            position_log: list[dict[str, Any]] = []
            if isinstance(raw_position_log, list) and raw_position_log:
                position_log = [dict(item) for item in raw_position_log if isinstance(item, dict)]
            if not position_log and records:
                position_log = [
                    {
                        "kind": "move",
                        "uci": rec.uci,
                        "color": rec.color,
                        "ply": rec.ply,
                        "turn_id": rec.turn_id,
                        "actor": rec.actor,
                    }
                    for rec in records
                ]
            self.position_log = position_log
            self.current_move_number = self._move_number_from_position_log(position_log)
            self._last_rejected_move = {}
            self.engine = ChessEngine()
            try:
                if position_log:
                    self.engine.rebuild_from_position_log(position_log)
                elif saved.get("fen"):
                    import chess as _chess

                    self.engine.board = _chess.Board(str(saved["fen"]))
                saved_fen = saved.get("fen")
                if saved_fen and str(saved_fen) != self.engine.fen():
                    raise ValueError("saved FEN does not match replayed move/skip history")
            except Exception as exc:  # noqa: BLE001
                logger.warning("Restored history replay failed: %s", exc)
                reason = f"restored board/history mismatch: {exc}"
                self.halted = True
                self.tamper_reason = reason
                self.state = "halted"
                self.error_state = f"CRITICAL TAMPER_DETECTED: {reason}"
                self.status_text = (
                    "CRITICAL TAMPER_DETECTED — restored FEN did not match the move history. "
                    "Resume was refused; see progress/ALERT_TAMPER.md."
                )
                self.read_only = True
                self.restored_from_disk = True
                self.storage.write_tamper_alert(reason, {"match_id": self.match_id})
                try:
                    import chess as _chess

                    self.engine.board = _chess.Board(str(saved.get("fen") or ""))
                except Exception:  # noqa: BLE001
                    self.engine.reset()
            # Restore timeout counters / application events (never replayed as moves).
            tc_src = saved.get("timeout_count") or session.get("timeout_count") or {}
            self.timeout_count = {
                "white": int(tc_src.get("white") or 0),
                "black": int(tc_src.get("black") or 0),
            }
            self.timeout_events = [
                dict(e)
                for e in (saved.get("timeout_events") or session.get("timeout_events") or [])
                if isinstance(e, dict)
            ]
            self.pending_timeout_notices = {"white": [], "black": []}
            self.pending_reasoning_notices = {"white": [], "black": []}
            self.reasoning_changes = [
                dict(r)
                for r in (
                    saved.get("reasoning_changes") or session.get("reasoning_changes") or []
                )
                if isinstance(r, dict)
            ]
            self.chat = [dict(m) for m in (saved.get("chat") or []) if isinstance(m, dict)]
            self.chat_seq = max([int(m.get("seq") or 0) for m in self.chat] + [len(self.chat)])
            # Prefer persisted reviews (including ones written after the last state snapshot).
            rec_for_match = None
            for rec in reversed(self.match_history):
                if rec.get("match_id") == self.match_id or rec.get("id") == self.match_id:
                    rec_for_match = rec
                    break
            restored_reviews = list(saved.get("reviews") or [])
            if rec_for_match is not None:
                self._current_summary_id = rec_for_match.get("id")
                rec_reviews = rec_for_match.get("reviews") or []
                if len(rec_reviews) >= len(restored_reviews):
                    restored_reviews = rec_reviews
                if not self.chat and rec_for_match.get("comments"):
                    self.chat = [dict(m) for m in rec_for_match["comments"] if isinstance(m, dict)]
            self.reviews = [dict(r) for r in restored_reviews]
            self.review_seq = max([int(r.get("seq") or 0) for r in self.reviews] + [len(self.reviews)])
            self.result = saved.get("result")
            # Restore stats as best-effort observed counters.
            saved_stats = saved.get("stats") or {}
            self.stats = MatchStats()
            for side in ("white", "black"):
                side_saved = saved_stats.get(side) or {}
                ps = self.stats.for_side(side)
                cfg = self.configs.get(side)
                ps.model = str(side_saved.get("model") or (cfg.model if cfg and cfg.kind == "ai" else "Human"))
                ps.provider = str(side_saved.get("provider") or (cfg.provider if cfg and cfg.kind == "ai" else "human"))
                ps.reasoning_effort = str(side_saved.get("reasoning_effort") or "auto")
                ps.accepted_moves = int(side_saved.get("accepted_moves") or 0)
                ps.illegal_attempts = int(side_saved.get("illegal_attempts") or 0)
                ps.parsing_failures = int(side_saved.get("parsing_failures") or 0)
                ps.retries = int(side_saved.get("retries") or 0)
                ps.provider_errors = int(side_saved.get("provider_errors") or 0)
                ps.timeouts = int(side_saved.get("timeouts") or 0)
                ps.total_thinking_ms = float(side_saved.get("total_thinking_ms") or 0.0)
                ps.prompt_tokens = int(side_saved.get("prompt_tokens") or 0)
                ps.completion_tokens = int(side_saved.get("completion_tokens") or 0)
                ps.captures = int(side_saved.get("captures") or 0)
                avg = side_saved.get("avg_response_ms")
                if avg is not None:
                    ps._response_count = max(1, ps.accepted_moves)
                    ps._response_ms_total = float(avg) * ps._response_count
            self.stats.started_at = saved_stats.get("started_at")
            self.stats.ended_at = saved_stats.get("ended_at")
            self.stats.duration_s = saved_stats.get("duration_s")
            self.stats.result = self.result
            self.rule_changes = list(saved.get("rule_changes") or [])
            self.last_warnings = list(saved.get("warnings") or [])
            self.undo_count = int(saved.get("undo_count") or 0)
            saved_contexts = saved.get("ai_contexts")
            if isinstance(saved_contexts, dict):
                self.ai_contexts = {
                    "white": saved_contexts.get("white"),
                    "black": saved_contexts.get("black"),
                }
            else:
                self.ai_contexts = {"white": None, "black": None}
            saved_ctx_hist = saved.get("ai_context_history")
            self.ai_context_history = (
                [dict(c) for c in saved_ctx_hist[-12:] if isinstance(c, dict)]
                if isinstance(saved_ctx_hist, list)
                else []
            )
            self.pending_timeout_events = {"white": [], "black": []}
            self._logged_timeout_notice_keys = set()
            self.error_state = saved.get("error_state")
            self.active_side = saved.get("active_side") or (self.engine.turn() and "white" or "black")
            if saved.get("active_side") in ("white", "black"):
                self.active_side = saved["active_side"]
            self.turn_id = saved.get("turn_id") or "t0"
            self.turn_counter = 0
            if isinstance(self.turn_id, str) and self.turn_id.startswith("t") and self.turn_id[1:].isdigit():
                self.turn_counter = int(self.turn_id[1:])
            # Restore options, clock settings and (optionally) clock elapsed values.
            saved_options = session.get("options")
            if isinstance(saved_options, dict):
                try:
                    patch = self._validate_options_patch(saved_options)
                    self.options.update(patch)
                    self.max_provider_retries = int(self.options.get("provider_retries", self.max_provider_retries))
                    self.max_invalid_retries = int(self.options.get("invalid_retries", self.max_invalid_retries))
                except GameError:
                    pass
            clock_saved = saved.get("clock") or session.get("clock") or {}
            try:
                total, move = validate_clock_config(
                    clock_saved.get("total_limit"), clock_saved.get("move_limit")
                )
            except ClockConfigError:
                total, move = None, None
            self.clocks = ClockManager(total_limit=total, move_limit=move, clock=self._clock_fn)
            now = self._clock_fn()
            elapsed_total = float(clock_saved.get("elapsed_total") or 0.0)
            elapsed_move = float(clock_saved.get("elapsed_move") or 0.0)
            if not self.halted and saved.get("state") == "finished":
                self.state = "finished"
                self.clocks._started = True
                self.clocks._match_start = now - elapsed_total
                self.clocks._turn_start = now - elapsed_move
                self.clocks._paused = True
                self.clocks._paused_at = now
                self.clocks._paused_total = 0.0
                records_stats = self.stats
                self.status_text = (self.result or {}).get("result_text") or "Restored completed match."
            elif not self.halted:
                self.state = "paused"
                self.clocks._started = True
                self.clocks._match_start = now - elapsed_total
                self.clocks._turn_start = now - elapsed_move
                self.clocks._paused = True
                self.clocks._paused_at = now
                self.clocks._paused_total = 0.0
                self.status_text = (
                    "Restored the previous unfinished match after restart in read-only paused state "
                    "(provider credentials are never persisted). Start a New Match to continue playing."
                )
            self.active_request = None
            self.ai_task = None
            self.ticker_task = None
            self.providers = {}
            self.last_activity = self.last_activity or None
            self.restored_from_disk = True
            self._restored_at = time.time()
            saved_events = saved.get("events")
            if isinstance(saved_events, list):
                self.events = [e for e in saved_events if isinstance(e, dict)][-100:]
                self.event_seq = max([int(e.get("seq") or 0) for e in self.events] + [int(saved.get("event_seq") or 0)])
            self._emit(
                "state_restored",
                {
                    "match_id": self.match_id,
                    "restored_state": saved.get("state"),
                    "read_only": self.state != "finished",
                    "memory_count": len(self.match_history),
                },
                persist=False,
                broadcast=False,
            )
            return self.get_state()

    def _restored_guard(self) -> None:
        if self.restored_from_disk and self.state != "finished":
            raise GameError(
                "This match was restored after a restart in read-only paused state. Start a New Match to continue playing.",
                code="restored_readonly",
                status=409,
            )

    # ============================================================== teardown
    async def _teardown_locked(self) -> None:
        self._cancel_ai_task_locked("restart")
        self._cancel_review_task_locked()
        ticker = self.ticker_task
        self.ticker_task = None
        if ticker is not None and not ticker.done() and ticker is not asyncio.current_task():
            ticker.cancel()
        for provider in list(self.providers.values()):
            try:
                await provider.close()
            except Exception:  # noqa: BLE001
                pass
        self.providers = {}
        self.capabilities = {}
        self.state = "idle"

    async def shutdown(self) -> None:
        self._closed = True
        async with self._lock:
            if self.state in ("running", "paused", "ready"):
                try:
                    saved = self.get_state(include_events=True, recent_events=100)
                    saved["state"] = "paused" if self.state == "running" else self.state
                    self.storage.save_state(saved)
                except Exception as exc:  # noqa: BLE001
                    logger.warning("Shutdown state snapshot failed: %s", exc)
            await self._teardown_locked()

    # ================================================================= PGN
    def pgn_string(self) -> str:
        result_str = None
        if self.result is not None:
            result_str = self.result.get("pgn_result")
        return self.engine.export_pgn(
            self.history,
            white=self._player_name("white"),
            black=self._player_name("black"),
            result=result_str,
        )

    def audit_events(self) -> list[dict[str, Any]]:
        return list(self.events)
