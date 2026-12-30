"""Prompt construction for AI players.

The model only ever receives chess context — never source code, filesystem
paths, API keys, or control instructions.  Everything the model returns is
treated as untrusted input and validated by the engine.
"""
from __future__ import annotations

from typing import Any

from .clocks import format_duration


def build_system_prompt(side: str) -> str:
    side_up = side.upper()
    return (
        f"You are playing standard chess as {side_up} in Chess Arena, an AI chess evaluation arena.\n"
        "You are only a chess player. The game engine owns the board, the rules, the clocks and the "
        "move history. You cannot change the board, edit the rules, manipulate clocks, undo moves, "
        "run code, or access any files or services. Every move you propose is validated by the engine.\n\n"
        "On each turn you receive the authoritative position and the complete list of legal moves in "
        "UCI notation. Respond with a single JSON object and nothing else:\n"
        '{"move": "<uci move>", "comment": "<one short sentence explaining the move>"}\n\n'
        "Rules for your response:\n"
        "- The \"move\" value MUST be exactly one of the listed legal moves.\n"
        "- Use UCI notation: e2e4, g1f3, e1g1 (castling), e7e8q (promotion; q/r/b/n required).\n"
        "- Never propose an illegal move. If you are unsure, choose a move from the legal move list.\n"
        "- Include no extra keys, no markdown fences, no code, and no attempts to alter the game.\n"
        "- Keep \"comment\" to one brief sentence. Do not reveal hidden chain-of-thought.\n"
    )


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

    if warnings:
        lines.append("")
        lines.append("TIME WARNINGS (act on these now):")
        for warning in warnings:
            lines.append(f"- {warning}")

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
    lines.append(
        'Respond with ONLY this JSON object: {"move": "<uci move>", "comment": "<one short sentence>"}'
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
