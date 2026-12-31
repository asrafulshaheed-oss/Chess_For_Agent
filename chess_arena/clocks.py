"""Clock system for the four Chess Arena time-control modes.

Terminology (per the project specification):
- Total time: shared maximum duration of the whole match, measured from the
  beginning of the match.  It is NOT a per-player chess clock.
- Move time: maximum duration of one turn, measured from the beginning of the
  current turn.

All deadline arithmetic uses a monotonic clock (injectable for deterministic
tests) so system-clock changes cannot corrupt timing.
"""
from __future__ import annotations

import math
import time
from dataclasses import dataclass
from typing import Any, Callable


class ClockConfigError(ValueError):
    """Raised when a clock configuration violates the rules."""


def _check_positive(name: str, value: Any) -> float | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ClockConfigError(f"{name} must be a number or null")
    v = float(value)
    if not math.isfinite(v) or v <= 0:
        raise ClockConfigError(f"{name} must be a positive finite number of seconds")
    return v


def validate_clock_config(total_limit: Any, move_limit: Any) -> tuple[float | None, float | None]:
    """Validate and normalise a (total_limit, move_limit) pair in seconds.

    Restriction (mode 4): ``move_limit <= total_limit / 4`` whenever both are
    set.  Enforced here in the backend, not only in the UI.
    """
    total = _check_positive("total time limit", total_limit)
    move = _check_positive("move time limit", move_limit)
    if total is not None and move is not None:
        if move > total / 4.0 + 1e-9:
            raise ClockConfigError(
                f"move time limit ({format_duration(move)}) cannot exceed one fourth "
                f"of the total time limit ({format_duration(total)}); "
                f"maximum allowed move time is {format_duration(total / 4.0)}"
            )
    return total, move


def clock_mode(total_limit: float | None, move_limit: float | None) -> int:
    if total_limit is None and move_limit is None:
        return 1
    if total_limit is None and move_limit is not None:
        return 2
    if total_limit is not None and move_limit is None:
        return 3
    return 4


MODE_DESCRIPTIONS: dict[int, str] = {
    1: "Unlimited total time + unlimited move time",
    2: "Unlimited total time + limited move time",
    3: "Limited total time + unlimited move time",
    4: "Limited total time + limited move time",
}


def format_duration(seconds: float | None) -> str:
    """Human-friendly compact duration."""
    if seconds is None:
        return "unlimited"
    s = max(0.0, float(seconds))
    if s < 60:
        if abs(s - round(s)) < 0.05:
            return f"{int(round(s))}s"
        return f"{s:.1f}s"
    total = int(math.ceil(s))
    h, rem = divmod(total, 3600)
    m, sec = divmod(rem, 60)
    if h:
        return f"{h}h {m:02d}m"
    if sec == 0:
        return f"{m}m"
    return f"{m}m {sec:02d}s"


def get_warning_thresholds(limit_seconds: float | None) -> list[int]:
    """Return the spaced one-time warning milestones for a time limit.

    Exact schedule from TIME_BUDGET_AND_WARNINGS:
    - >= 20 min : 5 min, 3 min, 1 min, 30 sec
    - 5–20 min  : 3 min, 1 min, 30 sec
    - 1–5 min   : 1 min, 30 sec
    - 30s–1 min : 30 sec
    - < 30 sec  : none
    Nothing fires after the 30-second milestone.  Each threshold is meant to
    fire at most once (see ``TimeWarningScheduler``).
    """
    if limit_seconds is None:
        return []
    try:
        m = float(limit_seconds)
    except (TypeError, ValueError):
        return []
    if m <= 0:
        return []
    if m >= 1200:
        return [300, 180, 60, 30]
    if m >= 300:
        return [180, 60, 30]
    if m >= 60:
        return [60, 30]
    if m >= 30:
        return [30]
    return []


def warning_thresholds(limit: float | None) -> list[float]:
    """Backward-compatible wrapper returning the spaced milestone schedule."""
    return [float(t) for t in get_warning_thresholds(limit)]


class TimeWarningScheduler:
    """Per-turn (or per-match) idempotent human-facing warning tracker."""

    def __init__(self, time_limit_seconds: float | None) -> None:
        self.limit_seconds = time_limit_seconds
        self.thresholds: list[int] = get_warning_thresholds(time_limit_seconds)
        self.fired: set[int] = set()

    def tick(self, remaining_seconds: float | None) -> list[int]:
        if remaining_seconds is None:
            return []
        due = [
            t
            for t in self.thresholds
            if remaining_seconds <= t and t not in self.fired
        ]
        for t in due:
            self.fired.add(t)
        return due

    def reset(self) -> None:
        self.fired.clear()


@dataclass(frozen=True)
class WarningEvent:
    channel: str  # "move" | "total"
    threshold: float
    remaining: float
    side: str  # active side at warning time
    message: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "channel": self.channel,
            "threshold": self.threshold,
            "remaining": max(0.0, self.remaining),
            "side": self.side,
            "message": self.message,
        }


class ClockManager:
    """Shared match clock with dynamic reconfiguration and warning scheduling."""

    def __init__(
        self,
        total_limit: float | None = None,
        move_limit: float | None = None,
        clock: Callable[[], float] | None = None,
    ) -> None:
        total, move = validate_clock_config(total_limit, move_limit)
        self.total_limit: float | None = total
        self.move_limit: float | None = move
        self._clock: Callable[[], float] = clock or time.monotonic
        self._started = False
        self._paused = False
        self._match_start = 0.0
        self._turn_start = 0.0
        self._paused_at = 0.0
        self._paused_total = 0.0
        self._move_warned: set[float] = set()
        self._total_warned: set[float] = set()

    # ------------------------------------------------------------ properties
    @property
    def mode(self) -> int:
        return clock_mode(self.total_limit, self.move_limit)

    @property
    def started(self) -> bool:
        return self._started

    @property
    def paused(self) -> bool:
        return self._paused

    # ------------------------------------------------------------ time base
    def _effective(self, now: float | None = None) -> float:
        """Monotonic time with paused intervals removed."""
        raw = self._clock() if now is None else now
        if self._paused:
            return self._paused_at - self._paused_total
        return raw - self._paused_total

    # ------------------------------------------------------------- lifecycle
    def start(self, now: float | None = None) -> None:
        self._started = True
        self._paused = False
        self._paused_total = 0.0
        t = self._effective(now)
        self._match_start = t
        self._turn_start = t
        self._move_warned.clear()
        self._total_warned.clear()

    def stop(self) -> None:
        """Freeze the clock permanently (game finished)."""
        if self._started and not self._paused:
            self._paused_at = self._clock()
            self._paused = True

    def pause(self, now: float | None = None) -> None:
        if not self._started or self._paused:
            return
        self._paused_at = self._clock() if now is None else now
        self._paused = True

    def resume(self, now: float | None = None) -> None:
        if not self._started or not self._paused:
            return
        raw = self._clock() if now is None else now
        self._paused_total += max(0.0, raw - self._paused_at)
        self._paused = False

    def new_turn(self, now: float | None = None) -> None:
        self._turn_start = self._effective(now)
        self._move_warned.clear()

    # --------------------------------------------------------------- readings
    def elapsed_total(self, now: float | None = None) -> float:
        if not self._started:
            return 0.0
        return max(0.0, self._effective(now) - self._match_start)

    def elapsed_move(self, now: float | None = None) -> float:
        if not self._started:
            return 0.0
        return max(0.0, self._effective(now) - self._turn_start)

    def remaining_total(self, now: float | None = None) -> float | None:
        if self.total_limit is None:
            return None
        if not self._started:
            return self.total_limit
        return self.total_limit - (self._effective(now) - self._match_start)

    def remaining_move(self, now: float | None = None) -> float | None:
        if self.move_limit is None:
            return None
        if not self._started:
            return self.move_limit
        return self.move_limit - (self._effective(now) - self._turn_start)

    def is_total_expired(self, now: float | None = None) -> bool:
        if self.total_limit is None or not self._started:
            return False
        return self.remaining_total(now) <= 0.0

    def is_move_expired(self, now: float | None = None) -> bool:
        if self.move_limit is None or not self._started:
            return False
        return self.remaining_move(now) <= 0.0

    # -------------------------------------------------------------- warnings
    def poll(self, side: str, now: float | None = None) -> list[WarningEvent]:
        """Return any newly crossed warning thresholds for the active turn."""
        events: list[WarningEvent] = []
        if not self._started:
            return events
        raw = self._clock() if now is None else now
        if self.total_limit is not None:
            rem = self.remaining_total(raw)
            assert rem is not None
            for threshold in warning_thresholds(self.total_limit):
                if rem <= threshold and threshold not in self._total_warned:
                    self._total_warned.add(threshold)
                    events.append(
                        WarningEvent(
                            channel="total",
                            threshold=threshold,
                            remaining=max(0.0, rem),
                            side=side,
                            message=(
                                f"TIME WARNING: only {format_duration(threshold)} of total match time "
                                f"remains ({format_duration(max(0.0, rem))} left)."
                            ),
                        )
                    )
        if self.move_limit is not None:
            rem = self.remaining_move(raw)
            assert rem is not None
            for threshold in warning_thresholds(self.move_limit):
                if rem <= threshold and threshold not in self._move_warned:
                    self._move_warned.add(threshold)
                    events.append(
                        WarningEvent(
                            channel="move",
                            threshold=threshold,
                            remaining=max(0.0, rem),
                            side=side,
                            message=(
                                f"TIME WARNING: only {format_duration(threshold)} remains for this move "
                                f"({format_duration(max(0.0, rem))} left). Make a legal move now."
                            ),
                        )
                    )
        events.sort(key=lambda e: (e.channel, -e.threshold))
        return events

    # Convenience: expose the scheduler object for tests/callers that want to
    # track a fresh turn independently (the controller still uses poll()).
    def new_turn_scheduler(self) -> TimeWarningScheduler:
        return TimeWarningScheduler(self.move_limit)

    def reset_warnings(self) -> None:
        self._move_warned.clear()
        self._total_warned.clear()

    # ---------------------------------------------------------- reconfiguration
    def set_limits(
        self,
        total_limit: float | None,
        move_limit: float | None,
        now: float | None = None,
    ) -> None:
        """Apply new limits to an active match without resetting elapsed time."""
        total, move = validate_clock_config(total_limit, move_limit)
        self.total_limit = total
        self.move_limit = move
        # Drop warned markers for thresholds that no longer exist in the schedule.
        if total is None:
            self._total_warned.clear()
        else:
            valid = set(warning_thresholds(total))
            self._total_warned &= valid
        if move is None:
            self._move_warned.clear()
        else:
            valid = set(warning_thresholds(move))
            self._move_warned &= valid

    def snapshot(self, now: float | None = None) -> dict[str, Any]:
        raw = self._clock() if now is None else now
        rem_total = self.remaining_total(raw)
        rem_move = self.remaining_move(raw)
        return {
            "mode": self.mode,
            "mode_description": MODE_DESCRIPTIONS[self.mode],
            "total_limit": self.total_limit,
            "move_limit": self.move_limit,
            "started": self._started,
            "paused": self._paused,
            "elapsed_total": self.elapsed_total(raw),
            "elapsed_move": self.elapsed_move(raw),
            "remaining_total": None if rem_total is None else max(0.0, rem_total),
            "remaining_move": None if rem_move is None else max(0.0, rem_move),
            "total_expired": self.is_total_expired(raw),
            "move_expired": self.is_move_expired(raw),
        }
