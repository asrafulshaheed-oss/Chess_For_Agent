"""Trusted / untrusted boundary enforcement.

The AI model is an untrusted chess player.  It never talks to the HTTP API,
never sees source code or secrets, and its only possible contribution is a
move proposal string that the authoritative engine validates.  Control
actions (undo, resign, clock changes, rule changes, restart, ...) are
authorised server-side by actor: only the human game owner may perform them,
and only where the game mode permits (undo is Human-vs-AI only).
"""
from __future__ import annotations

from typing import Any

from .config import redact_secrets


class SecurityError(PermissionError):
    """Raised when an unauthorised actor attempts a control action."""

    def __init__(self, message: str, code: str = "forbidden") -> None:
        super().__init__(message)
        self.code = code


ACTIONS = {
    "move",
    "undo",
    "resign",
    "pause",
    "resume",
    "restart",
    "change_clock",
    "change_rule",
    "change_reasoning",
    "swap_player",
    "chat",
    "retry_move",
    "abort",
}

# Actions an AI player can never invoke, even if it could somehow reach the API.
AI_FORBIDDEN_ACTIONS = ACTIONS - {"move"}

# Actions only available in Human-vs-AI games.
HUMAN_ONLY_MODE_ACTIONS = {"undo", "resign", "retry_move"}


def authorize_control(
    action: str,
    actor: str,
    *,
    human_side: str | None,
    human_vs_ai: bool,
    side: str | None = None,
) -> None:
    """Server-side authorization for game control actions.

    ``actor`` is "human" (the local game owner via the web UI) or "ai".
    Raises ``SecurityError`` when the action is not permitted.
    """
    if action not in ACTIONS:
        raise SecurityError(f"Unknown control action {action!r}", code="unknown_action")
    if actor != "human":
        raise SecurityError(
            f"AI players are not permitted to perform control action {action!r}; "
            "the only AI action is proposing a chess move for validation.",
            code="ai_forbidden",
        )
    if action == "undo":
        if not human_vs_ai:
            raise SecurityError("Undo is only available in Human vs AI games.", code="undo_unavailable")
        if side is not None and side != human_side:
            raise SecurityError("Only the human player may undo.", code="undo_human_only")
    if action in ("resign",) and human_vs_ai:
        if side is not None and side != human_side:
            raise SecurityError("Only the human player may resign.", code="resign_human_only")
    if action in ("resign",) and not human_vs_ai:
        raise SecurityError("Resign is only available for a human player.", code="resign_unavailable")


def sanitize_error_for_client(message: str) -> str:
    """Redact secrets before an error message is sent to the browser."""
    return redact_secrets(message)


def untrusted_ai_payload_summary(parsed: dict[str, Any]) -> dict[str, Any]:
    """Whitelist-only view of a parsed AI response for audit/UI."""
    return {
        "move_uci": parsed.get("move_uci"),
        "comment": parsed.get("comment", "")[:600],
        "extracted_via": parsed.get("extracted_via"),
        "suspicious_keys": list(parsed.get("suspicious_keys") or []),
        "extra_keys": list(parsed.get("extra_keys") or []),
    }
