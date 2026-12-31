"""Authoritative game controller: turns, AI orchestration, clocks, undo, rules.

Security boundary: AI models only ever produce text that is parsed into a move
proposal and validated by ``ChessEngine``.  They never receive control methods,
source code, secrets, or direct state access.
"""
from __future__ import annotations

import asyncio
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable

import chess

from .clocks import ClockConfigError, ClockManager, format_duration, validate_clock_config
from .config import (
    DEFAULT_STALL_WARN_SECONDS,
    DEFAULT_TICK_SECONDS,
    PROVIDER_LABELS,
    ConfigError,
)
from .engine import ChessEngine, MoveRecord, other_color
from .evaluation import MatchStats, PlayerStats
from .move_parser import MAX_CHAT_WORDS, clean_chat, parse_model_move, validate_human_move
from .prompts import (
    build_review_prompt,
    build_review_system_prompt,
    build_system_prompt,
    build_turn_prompt,
    clean_review,
    describe_rule_change,
    format_previous_matches,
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

    # ================================================================ helpers
    @staticmethod
    def _side_title(side: str) -> str:
        return "White" if side == "white" else "Black"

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
        return data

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
        if persist:
            self._persist_state_locked()
        if broadcast:
            self._broadcast({"type": "event", "event": event, "state": self.get_state()})
        return event

    def _persist_state_locked(self) -> None:
        try:
            self.storage.save_state(self.get_state(include_events=True, recent_events=100))
        except Exception:  # noqa: BLE001 - persistence must never break gameplay
            pass

    def _persist_session_locked(self) -> None:
        try:
            self.storage.save_session(
                {
                    "match_id": self.match_id,
                    "mode": self.mode,
                    "human_side": self.human_side,
                    "white": self.configs["white"].public_dict() if "white" in self.configs else None,
                    "black": self.configs["black"].public_dict() if "black" in self.configs else None,
                    "capabilities": {
                        side: caps.to_dict() for side, caps in self.capabilities.items()
                    },
                    "clock": self.clocks.snapshot(self._clock_fn()),
                    "rule_changes": list(self.rule_changes),
                }
            )
        except Exception:  # noqa: BLE001
            pass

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
            "players": {
                "white": self._player_public("white"),
                "black": self._player_public("black"),
            },
            "clock": self.clocks.snapshot(now),
            "history": [rec.to_dict() for rec in self.history],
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
                }
                if active is not None
                else None
            ),
            "error_state": self.error_state,
            "result": self.result,
            "stats": self.stats.to_dict(),
            "undo_count": self.undo_count,
            "can_undo": self._can_undo(),
            "can_resign": self.mode == "human_vs_ai" and self.state in ("running", "paused"),
            "can_retry_ai": self._can_retry_ai(),
            "outcome": outcome.to_dict(),
            "event_seq": self.event_seq,
        }
        if include_events:
            state["events"] = self.events[-recent_events:]
        return state

    def _can_undo(self) -> bool:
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
    ) -> dict[str, Any]:
        """Validate configuration, create providers and prepare a new match."""
        async with self._lock:
            # Validate the new configuration first; only tear down the current
            # match once the replacement is known to be valid.
            try:
                white_cfg = self._parse_player("white", white)
                black_cfg = self._parse_player("black", black)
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
                        }
                    )
                    provider = self.provider_factory(pconf)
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
                },
                persist=True,
            )
            return self.get_state()

    def _parse_player(self, side: str, data: dict[str, Any] | PlayerConfig) -> PlayerConfig:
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
        pconf = resolve_provider_config(data)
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
            self.last_warnings = []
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
            if self.mode != "human_vs_ai" or self.human_side is None:
                raise GameError("There is no human player in this game.", code="forbidden", status=403)
            if self.state == "paused":
                raise GameError("Game is paused. Resume before moving.", code="invalid_state", status=409)
            if self.state != "running":
                raise GameError("Game is not running.", code="invalid_state", status=409)
            if self.active_side != self.human_side:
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
                raise GameError(err or "Illegal move", code="illegal_move", status=400)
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

            # Restore genuine previous position by replaying accepted moves.
            self.engine.rebuild_from_records(new_history)
            self.history = new_history
            ledger = self.engine.capture_ledger(self.history)
            self.stats.white.captures = ledger["white_count"]
            self.stats.black.captures = ledger["black_count"]

            if was_finished:
                # Reopen the game: cancel post-game reviews, drop the premature summary and do not charge paused time.
                self._cancel_review_task_locked()
                self.reviews = []
                self.review_seq = 0
                if self._current_summary_id:
                    self.match_history = [m for m in self.match_history if m.get("id") != self._current_summary_id]
                    self.storage.save_match_history(self.match_history)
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
            merged = {
                "provider": config.get("provider", cfg.provider),
                "base_url": config.get("base_url", cfg.base_url),
                # Never leak the old provider's API key to a different provider.
                "api_key": config.get("api_key", "" if provider_changed else cfg.api_key),
                "model": config.get("model", cfg.model),
                "reasoning_effort": config.get("reasoning_effort", cfg.reasoning_effort),
                "temperature": config.get("temperature", cfg.temperature),
                "max_tokens": config.get("max_tokens", cfg.max_tokens),
                "manual_reasoning_levels": config.get("manual_reasoning_levels", cfg.manual_reasoning_levels),
                "manual_reasoning_parameter": config.get("manual_reasoning_parameter", cfg.manual_reasoning_parameter),
            }
            # If provider changed and no explicit base_url was given, use the new provider's default.
            if "base_url" not in config and provider_changed:
                merged["base_url"] = None
            try:
                pconf = resolve_provider_config(merged)
            except ConfigError as exc:
                raise GameError(str(exc), code="invalid_config", status=422)
            try:
                new_provider = self.provider_factory(pconf)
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
            self.stats.for_side(side).reasoning_effort = choice
            desc = (
                f"Reasoning effort change: {self._side_title(side)} switched from {old} to {choice} mid-match. "
                "Board, clocks and history are unchanged."
            )
            self.rule_changes.append(desc)
            if len(self.rule_changes) > 30:
                self.rule_changes = self.rule_changes[-30:]
            self._emit("reasoning_changed", {"side": side, "old": old, "new": choice, "message": desc}, persist=True)
            self._persist_session_locked()
            side_char = "white" if side == "white" else "black"
            if self.state == "running" and self.active_side == side_char:
                if self.active_request is not None and self.active_request.task is not None and not self.active_request.task.done():
                    self._cancel_reason = "rule_change"
                    self._resubmit_notice = desc
                    self.active_request.task.cancel()
                elif (self.ai_task is None or self.ai_task.done()) and self.error_state is None:
                    self._schedule_ai_turn()
            self.status_text = f"{self._side_title(side)} reasoning effort changed to {choice}."
            return self.get_state()

    # ============================================================ table talk
    def _record_chat_locked(self, side: str, text: str, *, actor: str = "ai") -> dict[str, Any] | None:
        clean = clean_chat(text)
        if not clean:
            return None
        self.chat_seq += 1
        author = self._side_title(side) if side in ("white", "black") else "Human"
        msg = {"seq": self.chat_seq, "side": side, "author": author, "text": clean, "ts": time.time(), "actor": actor}
        self.chat.append(msg)
        if len(self.chat) > 200:
            self.chat = self.chat[-200:]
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
            if self.state == "running" and self._is_ai(self.active_side):
                if self.active_request is not None and self.active_request.task is not None and not self.active_request.task.done():
                    self._cancel_reason = "chat"
                    self._resubmit_notice = f'new message from Human: "{msg["text"]}"'
                    self.active_request.task.cancel()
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
            return {
                "kind": cfg.kind if cfg else "unknown",
                "name": self._player_name(side),
                "provider": cfg.provider if cfg and cfg.kind == "ai" else "",
                "reasoning_effort": cfg.reasoning_effort if cfg and cfg.kind == "ai" else "",
            }

        summary = {
            "id": f"{self.match_id}-{int(time.time() * 1000)}",
            "finished_at": time.time(),
            "finished_at_iso": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "mode": self.mode,
            "white": side_info("white"),
            "black": side_info("black"),
            "result": {
                "winner": self.result.get("winner"),
                "reason": self.result.get("reason"),
                "text": self.result.get("result_text", ""),
            },
            "captured": {"white": cap["white_count"], "black": cap["black_count"]},
            "moves": [rec.san for rec in self.history],
            "duration_s": self.result.get("duration_s"),
            "stats": {"white": self.stats.white.to_dict(), "black": self.stats.black.to_dict()},
            "reviews": [],
        }
        self._current_summary_id = summary["id"]
        self.match_history.append(summary)
        if len(self.match_history) > 200:
            self.match_history = self.match_history[-200:]
        self.storage.save_match_history(self.match_history)

    def _schedule_reviews_locked(self) -> None:
        if self.state != "finished" or self.result is None:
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
                    context = {
                        "result_text": self.result.get("result_text", "") if self.result else "",
                        "side_name": side,
                        "model": cfg.model,
                        "opponent_name": opp_name,
                        "fen": self.engine.fen(),
                        "move_history": [rec.san for rec in self.history],
                        "captured": cap,
                        "stats_text": f"accepted moves: {ps.accepted_moves}, illegal attempts: {ps.illegal_attempts}, avg response: {avg}",
                        "chat": [{"side": m["side"], "text": m["text"]} for m in self.chat[-8:]],
                        "opponent_review": opponent_review,
                    }
                    req = GenerationRequest(
                        request_id=f"review-{side}-{self.review_seq + 1}",
                        model=cfg.model,
                        system_prompt=build_review_system_prompt(side),
                        user_prompt=build_review_prompt(context),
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
                        for item in reversed(self.match_history):
                            if item.get("id") == self._current_summary_id:
                                item.setdefault("reviews", []).append(
                                    {
                                        "side": side,
                                        "model": cfg.model,
                                        "text": text or (f"Review unavailable: {error}" if error else ""),
                                    }
                                )
                                break
                        self.storage.save_match_history(self.match_history)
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
            # 1. Warning thresholds (move + total channels).
            warnings = self.clocks.poll(side, t)
            if warnings:
                msgs: list[str] = []
                for w in warnings:
                    self.last_warnings.append(w.message)
                    msgs.append(w.message)
                    self._emit(
                        "time_warning",
                        {**w.to_dict(), "active_side": side},
                        broadcast=True,
                    )
                if len(self.last_warnings) > 12:
                    self.last_warnings = self.last_warnings[-12:]
                if self._is_ai(side) and self.active_request is not None:
                    req = self.active_request
                    if req.task is not None and not req.task.done():
                        self._cancel_reason = "warning"
                        self._resubmit_notice = " ".join(msgs)
                        req.task.cancel()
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

    def _handle_move_timeout_locked(self, side: str, now: float | None = None) -> None:
        if self.state == "finished":
            return
        self.stats.for_side(side).record_timeout()
        self._emit(
            "timeout",
            {
                "channel": "move",
                "side": side,
                "remaining": 0.0,
                "message": f"{self._side_title(side)} ran out of move time.",
            },
            broadcast=False,
        )
        self._finish_locked(
            other_color(side),
            "timeout_move",
            f"{self._side_title(side)} ran out of move time ({format_duration(self.clocks.move_limit)} limit).",
        )

    def _handle_total_timeout_locked(self, now: float | None = None) -> None:
        if self.state == "finished":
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
        if reason == "timeout_move":
            return f"{self._side_title(winner)} ({name}) wins — opponent ran out of move time."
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
    ) -> MoveRecord:
        side = self.active_side
        if self.engine.turn() != side:
            raise GameError("Internal turn mismatch.", code="internal_error", status=500)
        if move not in self.engine.board.legal_moves:
            raise GameError(f"Illegal move {move.uci()}", code="illegal_move", status=400)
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
        )
        self.history.append(record)
        stats = self.stats.for_side(side)
        if actor == "ai":
            stats.record_success(latency_ms or 0.0, prompt_tokens, completion_tokens)
        if record.captured:
            stats.captures += 1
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
        return {
            "side": side,
            "fen": self.engine.fen(),
            "legal_moves": self.engine.legal_moves_uci(),
            "move_history": [rec.san for rec in self.history],
            "captured": self.engine.capture_ledger(self.history),
            "chat": [{"side": m["side"], "text": m["text"]} for m in self.chat[-8:]],
            "previous_matches": format_previous_matches(self.match_history, side),
            "status_text": self.status_text,
            "fullmove_number": self.engine.fullmove_number(),
            "in_check": self.engine.in_check(),
            "clock": self.clocks.snapshot(now),
            "warnings": list(self.last_warnings),
            "rule_changes": list(self.rule_changes[-8:]),
            "attempt": attempt,
            "previous_error": previous_error,
            "previous_move": previous_move,
            "resubmitted_for": resubmitted_for,
        }

    async def _ai_turn_loop(self, side: str, turn_id: str) -> None:
        attempt = 0
        invalid_failures = 0
        provider_failures = 0
        previous_error: str | None = None
        previous_move: str | None = None
        resubmit_notice: str | None = None

        while True:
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
                system_prompt = build_system_prompt(side)
                user_prompt = build_turn_prompt(context)
                now = self._clock_fn()
                budget = self._remaining_budget(now)
                if budget is not None and budget <= 0:
                    return  # ticker will apply the timeout result
                req = GenerationRequest(
                    request_id=request_id,
                    model=cfg.model,
                    system_prompt=system_prompt,
                    user_prompt=user_prompt,
                    reasoning_effort=cfg.reasoning_effort,
                    temperature=cfg.temperature,
                    max_tokens=cfg.max_tokens,
                    timeout=max(0.05, budget) if budget is not None else None,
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
                    },
                    broadcast=True,
                )

            # ---- wait for the generation outside the lock ----
            result: GenerationResult | None = None
            try:
                result = await attempt_task
            except asyncio.CancelledError:
                resubmit = False
                async with self._lock:
                    if self.active_request is not None and self.active_request.request_id == request_id:
                        self.active_request = None
                    reason = self._cancel_reason
                    if (
                        reason in ("warning", "rule_change", "swap", "chat")
                        and self.state == "running"
                        and self.turn_id == turn_id
                        and self.active_side == side
                    ):
                        resubmit = True
                        resubmit_notice = self._resubmit_notice or (
                            "time warning"
                            if reason == "warning"
                            else "player configuration changed mid-match"
                            if reason == "swap"
                            else "new table talk message"
                            if reason == "chat"
                            else "clock/rule change"
                        )
                        self.stats.for_side(side).record_retry()
                        self._cancel_reason = None
                        self._resubmit_notice = None
                if resubmit:
                    continue
                return
            except ProviderError as exc:
                async with self._lock:
                    if self.active_request is not None and self.active_request.request_id == request_id:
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
                            "error": exc.to_dict(),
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
                if delay > 0:
                    await asyncio.sleep(delay)
                continue
            except Exception as exc:  # noqa: BLE001 - unexpected adapter bug
                async with self._lock:
                    if self.active_request is not None and self.active_request.request_id == request_id:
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
                    self._enter_ai_error_locked(side, turn_id, f"Unexpected adapter error: {exc}")
                    return

            # ---- process a completed generation ----
            async with self._lock:
                if self.active_request is not None and self.active_request.request_id == request_id:
                    self.active_request = None
                if self.state != "running" or self.turn_id != turn_id or self.active_side != side:
                    # Stale response from a cancelled/superseded request: ignore it.
                    self._emit(
                        "stale_response_ignored",
                        {"side": side, "request_id": request_id, "turn_id": turn_id},
                        broadcast=False,
                    )
                    return
                stats = self.stats.for_side(side)
                parsed = parse_model_move(result.text, self.engine.board)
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
                        "parsed": parsed.to_dict(),
                    },
                )
                if not parsed.ok:
                    stats.record_invalid(parsed.error_kind or "parse")
                    if result.prompt_tokens:
                        stats.prompt_tokens += result.prompt_tokens
                    if result.completion_tokens:
                        stats.completion_tokens += result.completion_tokens
                    invalid_failures += 1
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
                    previous_error = parsed.error or "invalid response"
                    previous_move = parsed.raw_excerpt[:200]
                    resubmit_notice = None
                    budget_now = self._remaining_budget(self._clock_fn())
                    if budget_now is not None and budget_now <= 0.05:
                        return
                    if invalid_failures >= self.max_invalid_retries:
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
                        self._record_chat_locked(side, parsed.chat, actor="ai")
                    move = chess.Move.from_uci(parsed.move_uci or "")
                    effective_effort = cfg.reasoning_effort
                    if effective_effort == "auto" and caps is not None and caps.supported:
                        effective_effort = caps.default or "auto"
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
                    )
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
        if req is not None and req.task is not None and not req.task.done():
            req.task.cancel()
        self.active_request = None
        task = self.ai_task
        current = asyncio.current_task()
        if task is not None and not task.done() and task is not current:
            task.cancel()
        self.ai_task = None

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
