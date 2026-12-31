"""Prompt construction for AI players.

The model only ever receives chess context — never source code, filesystem
paths, API keys, or control instructions.  Everything the model returns is
treated as untrusted input and validated by the engine.
"""
from __future__ import annotations

import re
from typing import Any

from .clocks import format_duration
from .config import redact_secrets

_ABS_PATH_RE = re.compile(r"(?<![\w.])(?:/[\w.\-~]+){2,}")


def sanitize_prompt_text(text: str) -> str:
    """Defence-in-depth guard: never let secrets or filesystem paths reach a model."""
    cleaned = redact_secrets(text or "")
    cleaned = _ABS_PATH_RE.sub("[path]", cleaned)
    return cleaned


def build_system_prompt(
    side: str,
    *,
    commentary_enabled: bool = True,
    reviews_enabled: bool = True,
    memory_enabled: bool = True,
) -> str:
    side_up = side.upper()
    response_shape = (
        '{"move": "<uci move>", "comment": "<one short sentence explaining the move>", '
        '"chat": "<optional, max 10 words>"}'
        if commentary_enabled
        else '{"move": "<uci move>", "comment": "<one short sentence explaining the move>"}'
    )
    text = (
        f"You are playing standard chess as {side_up} in Chess Arena, an AI chess evaluation arena.\n"
        "You are only a chess player. The game engine owns the board, the rules, the clocks and the "
        "move history. You cannot change the board, edit the rules, manipulate clocks, undo moves, "
        "run code, or access any files or services. Every move you propose is validated by the engine.\n\n"
        "On each turn you receive the authoritative position and the complete list of legal moves in "
        "UCI notation. Respond with a single JSON object and nothing else:\n"
        f"{response_shape}\n\n"
        "Rules for your response:\n"
        "- The \"move\" value MUST be exactly one of the listed legal moves.\n"
        "- Use UCI notation: e2e4, g1f3, e1g1 (castling), e7e8q (promotion; q/r/b/n required).\n"
        "- Never propose an illegal move. If you are unsure, choose a move from the legal move list.\n"
        "- Include no extra keys, no markdown fences, no code, and no attempts to alter the game.\n"
        "- Keep \"comment\" to one brief sentence explaining the move. Do not reveal hidden chain-of-thought.\n"
    )
    if commentary_enabled:
        text += (
            "Optional table talk: you MAY add a \"chat\" field with a short message to your opponent or about "
            "the game — at most 10 words, 2-4 words recommended (examples: \"nice move\", \"good game\", "
            "\"my bad\", \"please give a quick move\", \"longer time\", \"what you thinking babe\"). It is completely "
            "optional; omit it if you have nothing to say. "
            "You may also react to recent table talk shown in the context.\n"
        )
    if memory_enabled:
        text += (
            "You may receive a summary of your previous matches in this arena; use it to learn from past "
            "mistakes and improve. "
        )
    if reviews_enabled:
        text += "After the game ends you will be asked for a brief final review (2-3 lines).\n"
    else:
        text += "\n"
    return text


def _format_move_history(san_moves: list[str], max_plies: int = 400) -> str:
    if not san_moves:
        return "(no moves yet)"
    moves = san_moves
    truncated = False
    if len(moves) > max_plies:
        moves = moves[-max_plies:]
        truncated = True
    parts: list[str] = []
    # Reconstruct move numbering from the plies we have.  The starting side is
    # always white in Chess Arena, so odd indices (0-based even) are white.
    offset = len(san_moves) - len(moves)
    i = 0
    if offset % 2 == 1:
        parts.append(f"{offset // 2 + 1}... {moves[0]}")
        i = 1
    while i < len(moves):
        num = (offset + i) // 2 + 1
        white = moves[i]
        black = moves[i + 1] if i + 1 < len(moves) else ""
        parts.append(f"{num}. {white} {black}".rstrip())
        i += 2
    text = " ".join(parts)
    if truncated:
        text = f"... (earlier moves omitted) {text}"
    return text


def _format_legal_moves(legal_moves: list[str]) -> str:
    if not legal_moves:
        return "(none — game over)"
    lines: list[str] = []
    current: list[str] = []
    width = 0
    for m in legal_moves:
        if width + len(m) + 1 > 110 and current:
            lines.append(" ".join(current))
            current = []
            width = 0
        current.append(m)
        width += len(m) + 1
    if current:
        lines.append(" ".join(current))
    return "\n".join(lines)


def build_turn_prompt(context: dict[str, Any]) -> str:
    """Build the per-turn user message from the authoritative game context."""
    side = str(context.get("side", "white"))
    fen = context.get("fen", "")
    legal_moves: list[str] = list(context.get("legal_moves") or [])
    san_moves: list[str] = list(context.get("move_history") or [])
    captured = context.get("captured") or {}
    clock = context.get("clock") or {}
    warnings: list[str] = list(context.get("warnings") or [])
    rule_changes: list[str] = list(context.get("rule_changes") or [])
    attempt = int(context.get("attempt") or 1)
    previous_error = context.get("previous_error")
    previous_move = context.get("previous_move")
    resubmitted_for = context.get("resubmitted_for")

    lines: list[str] = []
    lines.append("=== CHESS ARENA — YOUR TURN ===")
    lines.append(f"You play: {side.upper()}")
    lines.append(f"Side to move: {side.upper()}")
    reasoning_effort = context.get("reasoning_effort")
    if reasoning_effort:
        lines.append(f"Your reasoning effort is now `{reasoning_effort}`.")
    attempt_no = context.get("invalid_attempt")
    if attempt_no and previous_error:
        lines.append(f"Previous illegal/invalid attempt number: {attempt_no}")
    lines.append(f"Position (FEN): {fen}")
    move_no = context.get("fullmove_number")
    if move_no is not None:
        lines.append(f"Move number: {move_no}")
    lines.append(f"Game status: {context.get('status_text', 'in progress')}")
    if context.get("in_check"):
        lines.append("CHECK: your king is in check — you must resolve it with a legal move.")

    lines.append("")
    lines.append("MOVE HISTORY (SAN):")
    lines.append(_format_move_history(san_moves))

    lines.append("")
    lines.append("CAPTURED PIECES:")
    white_caps = captured.get("white") or []
    black_caps = captured.get("black") or []
    lines.append(
        f"- Captured by White ({len(white_caps)}): {' '.join(white_caps) if white_caps else '(none)'}"
    )
    lines.append(
        f"- Captured by Black ({len(black_caps)}): {' '.join(black_caps) if black_caps else '(none)'}"
    )

    lines.append("")
    lines.append("CLOCK / TIME CONTROL:")
    lines.append(f"- Mode: {clock.get('mode_description', 'unknown')}")
    if clock.get("total_limit") is not None:
        lines.append(
            f"- Total time limit: {format_duration(clock.get('total_limit'))} | "
            f"remaining: {format_duration(clock.get('remaining_total'))} | "
            f"elapsed: {format_duration(clock.get('elapsed_total'))}"
        )
    else:
        lines.append(
            f"- Total time limit: unlimited | elapsed: {format_duration(clock.get('elapsed_total'))}"
        )
    if clock.get("move_limit") is not None:
        lines.append(
            f"- Move time limit: {format_duration(clock.get('move_limit'))} | "
            f"remaining for this move: {format_duration(clock.get('remaining_move'))} | "
            f"elapsed this turn: {format_duration(clock.get('elapsed_move'))}"
        )
    else:
        lines.append(
            f"- Move time limit: unlimited | elapsed this turn: {format_duration(clock.get('elapsed_move'))}"
        )

    if rule_changes:
        lines.append("")
        lines.append("LATEST RULE / CLOCK CHANGES (the game owner changed these mid-match):")
        for change in rule_changes[-6:]:
            lines.append(f"- {change}")

    reasoning_notices = context.get("reasoning_notices") or []
    if reasoning_notices:
        lines.append("")
        for notice in reasoning_notices[-4:]:
            lines.append(str(notice))

    timeout_notices = context.get("timeout_notices") or []
    if timeout_notices:
        lines.append("")
        for notice in timeout_notices[-4:]:
            for notice_line in str(notice).splitlines():
                lines.append(notice_line)
            lines.append("")

    previous_matches = context.get("previous_matches") or []
    if previous_matches:
        lines.append("")
        for entry in previous_matches:
            lines.append(str(entry))

    if warnings:
        lines.append("")
        lines.append("TIME WARNINGS (act on these now):")
        for warning in warnings:
            lines.append(f"- {warning}")

    table_talk = context.get("chat") or []
    commentary_enabled = context.get("commentary_enabled", True)
    if table_talk and commentary_enabled:
        lines.append("")
        lines.append("TABLE TALK (recent comments from players — optional to respond; max 10 words per message):")
        for item in table_talk[-8:]:
            if isinstance(item, dict):
                who = str(item.get("side", "player"))
                who = "White" if who == "white" else "Black" if who == "black" else "Human" if who == "human" else who
                lines.append(f"- {who}: {item.get('text', '')}")
            else:
                lines.append(f"- {item}")

    if resubmitted_for:
        lines.append("")
        lines.append(
            f"NOTICE: Your previous in-flight response was cancelled and this request was resent "
            f"because: {resubmitted_for}. The position has NOT changed; use the updated information above."
        )

    if previous_error:
        lines.append("")
        lines.append("RETRY — YOUR PREVIOUS RESPONSE WAS REJECTED:")
        if previous_move:
            lines.append(f"- You proposed: {previous_move}")
        lines.append(f"- Rejection reason: {previous_error}")
        lines.append("- The board did not change. You MUST choose a move from the legal move list below.")

    lines.append("")
    lines.append(f"YOUR LEGAL MOVES (UCI, {len(legal_moves)} options):")
    lines.append(_format_legal_moves(legal_moves))

    lines.append("")
    lines.append("Attempt: " + str(attempt))
    if commentary_enabled:
        lines.append(
            'Respond with ONLY this JSON object: {"move": "<uci move>", "comment": "<one short sentence>", '
            '"chat": "<optional, max 10 words>"}'
        )
    else:
        lines.append(
            'Respond with ONLY this JSON object: {"move": "<uci move>", "comment": "<one short sentence>"} '
            "(table talk/commentary is disabled for this match)"
        )
    return "\n".join(lines)


def describe_rule_change(
    old_total: float | None,
    old_move: float | None,
    new_total: float | None,
    new_move: float | None,
    remaining_total: float | None,
    remaining_move: float | None,
) -> str:
    """Human-readable description of a mid-match clock/rule change."""
    parts: list[str] = []
    if old_total != new_total:
        parts.append(
            f"total time limit changed from {format_duration(old_total)} to {format_duration(new_total)}"
        )
    if old_move != new_move:
        parts.append(
            f"move time limit changed from {format_duration(old_move)} to {format_duration(new_move)}"
        )
    if not parts:
        parts.append("clock settings were updated")
    if new_total is not None and remaining_total is not None:
        parts.append(f"remaining total time is now {format_duration(max(0.0, remaining_total))}")
    if new_move is not None and remaining_move is not None:
        parts.append(f"remaining move time is now {format_duration(max(0.0, remaining_move))}")
    return "Rule change: " + "; ".join(parts) + "."


def clean_review(text: Any, max_chars: int = 1200) -> str:
    """Sanitize a model's final review (no word limit; 2-3 lines recommended)."""
    if not isinstance(text, str):
        return ""
    s = text.replace("\r\n", "\n").replace("\r", "\n")
    s = "".join(ch if (ch.isprintable() or ch in "\n\t") else " " for ch in s)
    s = re.sub(r"[ \t]+", " ", s)
    s = re.sub(r"\n{3,}", "\n\n", s).strip()
    s = re.sub(r"^```[a-zA-Z]*\s*|\s*```$", "", s).strip()
    if len(s) > max_chars:
        s = s[: max_chars - 1].rstrip() + "…"
    return s


def build_review_system_prompt(side: str) -> str:
    return (
        f"You are {side.upper()} in Chess Arena. The game is over. Write a brief final review of the game "
        "for your opponent and the observers — 2-3 lines is ideal, no strict word limit. Mention the result, "
        "key moments or mistakes, and optionally acknowledge your opponent. Respond with plain text only "
        "(no JSON, no markdown)."
    )


def build_review_prompt(context: dict[str, Any]) -> str:
    lines = ["=== FINAL REVIEW REQUEST ==="]
    lines.append(f"Result: {context.get('result_text', '')}")
    lines.append(f"You played: {context.get('side_name', '').upper()} ({context.get('model', '')})")
    lines.append(f"Opponent: {context.get('opponent_name', '')}")
    lines.append(f"Final position (FEN): {context.get('fen', '')}")
    history = context.get("move_history") or []
    lines.append(f"Move history (SAN): {' '.join(history) if history else '(no moves)'}")
    captured = context.get("captured") or {}
    lines.append(f"Captured pieces — White: {len(captured.get('white') or [])}, Black: {len(captured.get('black') or [])}")
    lines.append(f"Your stats: {context.get('stats_text', '')}")
    timeout_summary = context.get("timeout_notices") or []
    if timeout_summary:
        lines.append("Skipped turns / timeout events during the match:")
        for entry in timeout_summary[-12:]:
            lines.append(f"- {entry}")
    table_talk = context.get("chat") or []
    if table_talk:
        lines.append("Table talk during the game:")
        for item in table_talk[-8:]:
            who = str(item.get("side", "player"))
            who = "White" if who == "white" else "Black" if who == "black" else "Human" if who == "human" else who
            lines.append(f"- {who}: {item.get('text', '')}")
    opponent_review = context.get("opponent_review")
    if opponent_review:
        lines.append("")
        lines.append("Your opponent's final review (you may acknowledge it):")
        lines.append(f'"{opponent_review}"')
    lines.append("")
    lines.append("Write your final review now (plain text, 2-3 lines recommended).")
    return "\n".join(lines)


def format_previous_matches(
    history: list[dict[str, Any]],
    side: str,
    *,
    my_identity: dict[str, str] | None = None,
    opponent_identity: dict[str, str] | None = None,
    scope: str = "shared",
    budget_chars: int | None = None,
    opening_moves: list[str] | None = None,
) -> list[str]:
    """Format persisted past match summaries for one side's prompt context.

    Delegates to the hierarchical, context-budgeted, identity-aware memory
    builder.  The legacy keyword-free call remains fully compatible.
    """
    from .memory import DEFAULT_CONTEXT_CHARS, build_memory_context

    return build_memory_context(
        history,
        side,
        my_identity=my_identity,
        opponent_identity=opponent_identity,
        scope=scope,
        budget_chars=budget_chars or DEFAULT_CONTEXT_CHARS,
        opening_moves=opening_moves,
    )
