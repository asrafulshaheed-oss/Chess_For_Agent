"""Prompt construction for AI players.

The model only ever receives chess context — never source code, filesystem
paths, API keys, or control instructions.  Everything the model returns is
treated as untrusted input and validated by the engine.
"""
from __future__ import annotations

import json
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
    text += (
        "\nIMPORTANT POSITION AWARENESS RULES:\n"
        "1. The complete board representation supplied in every turn request is the authoritative current chess position.\n"
        "2. Both White and Black pieces are included, with empty squares and all 64 squares mapped.\n"
        "3. Read the entire current board (FEN + ASCII + structured piece mapping + square map); never rely only on recent move history.\n"
        "4. Never assume the board is unchanged from a previous request or from conversation memory.\n"
        "5. Always inspect your own latest accepted move and your opponent's latest accepted move from Chess History.\n"
        "6. Pay attention to timeout and skipped-turn notices from Event History. A skipped turn is NOT a chess move and moves no piece.\n"
        "7. If your own previous turn timed out, the opponent may have played since your previous request — read the updated board.\n"
        "8. Select only one move from the supplied current legal move list. Never invent a move or modify the game state.\n"
    )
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


def _fmt_move_detail(mv: Any) -> str:
    if not isinstance(mv, dict):
        return "none (no accepted chess move yet)"
    uci = mv.get("uci") or "?"
    san = mv.get("san") or "?"
    num = mv.get("move_number")
    color = str(mv.get("color") or mv.get("side") or "").title()
    suffix = ""
    if mv.get("captured"):
        suffix += f", captured {mv.get('captured')}"
    if mv.get("promotion"):
        suffix += f", promotion {mv.get('promotion')}"
    if mv.get("is_checkmate"):
        suffix += ", checkmate"
    elif mv.get("is_check"):
        suffix += ", check"
    where = f"played on move {num} by {color}" if num else "accepted chess move"
    return f"{uci} (SAN: {san}) — {where}{suffix}"


def _fmt_piece_group(snapshot: dict[str, Any], color: str) -> list[str]:
    pieces = snapshot.get("pieces") or {}
    group = pieces.get(color) or {}
    def joined(key: str) -> str:
        vals = group.get(key) or []
        return ",".join(str(x) for x in vals) if vals else "none"
    return [
        f"  King {joined('king')} | Queen {joined('queen')} | Rooks {joined('rooks')} | "
        f"Bishops {joined('bishops')} | Knights {joined('knights')}",
        f"  Pawns: {joined('pawns')}",
    ]


def _fmt_seconds(seconds: Any) -> str:
    if seconds is None:
        return "unlimited"
    try:
        v = max(0.0, float(seconds))
    except (TypeError, ValueError):
        return "unlimited"
    if abs(v - round(v)) < 0.05:
        return f"{int(round(v))} seconds"
    return f"{v:.1f} seconds"


def _render_timeout_event_notice(event: dict[str, Any], context: dict[str, Any]) -> list[str]:
    kind = event.get("kind") or event.get("notice_kind") or "opponent_timeout"
    side = str(context.get("side", "white"))
    other = "black" if side == "white" else "white"
    counts = context.get("timeout_count") or context.get("timeout_counts") or {}
    my_count = counts.get(side, 0) or 0
    opp_count = counts.get(other, 0) or 0
    timed_out = str(event.get("player") or event.get("side") or (other if kind == "opponent_timeout" else side))
    move_no = event.get("move_number")
    limit = _fmt_seconds(event.get("move_time_limit_seconds"))
    elapsed = event.get("elapsed_seconds")
    lines: list[str] = []
    if kind == "self_timeout":
        lines.extend([
            "═══════════════════════════════════════════════════════════════",
            "YOUR TIMEOUT NOTICE — READ THIS FIRST",
            "═══════════════════════════════════════════════════════════════",
            "",
            f"You ran out of move time on move {move_no} (limit {limit}, elapsed {elapsed}s).",
            "Your turn was SKIPPED. You did NOT make a move.",
            "You have NOT been penalized with a loss — you simply lost that turn.",
            "",
            "Your most recent ACTUAL chess move (from Chess History):",
            f"  {_fmt_move_detail(context.get('previous_move_by_current_player'))}",
            "",
            "Your opponent's most recent ACTUAL chess move (from Chess History):",
            f"  {_fmt_move_detail(context.get('previous_move_by_opponent'))}",
            "",
            "The opponent's move was successfully accepted and is now on the board.",
            "The board did not change because of your timeout; it has changed only by actual accepted chess moves.",
            "",
            f"Your timeout count this game: {my_count}",
            f"Opponent's timeout count this game: {opp_count}",
            "",
            f"You now have a FRESH move timer ({_fmt_seconds(event.get('next_player_fresh_move_time_seconds'))} remaining).",
            "The board below is current. Do not repeat a missed turn's intended move unless it is still legal.",
            f"Your current reasoning effort is: {context.get('reasoning_effort') or 'auto'}.",
            "Analyze the entire current position and submit one legal move in UCI format.",
            "═══════════════════════════════════════════════════════════════",
        ])
        if event.get("last_illegal_response"):
            lines.extend([
                "",
                f'Your last response ("{event.get("last_illegal_response")}") was ILLEGAL and was rejected by the move validator. '
                "The timer then expired. Your turn was skipped. Do not repeat illegal moves. The legal move list is below.",
            ])
    else:
        lines.extend([
            "═══════════════════════════════════════════════════════════════",
            "OPPONENT TIMEOUT NOTICE — READ THIS FIRST",
            "═══════════════════════════════════════════════════════════════",
            "",
            f"Your opponent ({timed_out.upper()}) ran out of move time on move {move_no} (limit {limit}, elapsed {elapsed}s).",
            "Their turn was SKIPPED. They did NOT make a move.",
            "The board is UNCHANGED from before their turn.",
            "",
            "Opponent's most recent ACTUAL chess move (from Chess History):",
            f"  {_fmt_move_detail(context.get('previous_move_by_opponent'))}",
            "  (If none, the opponent has not made an accepted chess move yet — never invent one.)",
            "That move is still on the board — it was NOT replayed or undone.",
            "",
            "Your most recent ACTUAL chess move (from Chess History):",
            f"  {_fmt_move_detail(context.get('previous_move_by_current_player'))}",
            "",
            f"Opponent's timeout count this game: {opp_count}",
            f"Your timeout count this game: {my_count}",
            "",
            "You now have a fresh move timer. The board you see below is current.",
            "Choose your legal move as normal.",
            "═══════════════════════════════════════════════════════════════",
        ])
    return lines


def _format_timeout_event_history(events: list[dict[str, Any]]) -> list[str]:
    if not events:
        return []
    lines = ["EVENT HISTORY — TIMEOUT / SKIPPED-TURN EVENTS (NOT chess moves):"]
    for ev in events[-5:]:
        if not isinstance(ev, dict):
            continue
        player = str(ev.get("player") or ev.get("side") or "?")
        lines.append(
            f"- move {ev.get('move_number', '?')}: {player} timed out "
            f"(limit {ev.get('move_time_limit_seconds')}s, elapsed {ev.get('elapsed_seconds')}s) — "
            f"turn SKIPPED; no chess move executed; board unchanged; next {ev.get('next_player', '?')}; "
            f"timeout count for {player}: {ev.get('timeout_count_for_player', '?')}; "
            f"reason: {ev.get('reason') or 'deadline expired'}"
        )
    return lines


def build_turn_prompt(context: dict[str, Any]) -> str:
    """Build the per-turn user message from one authoritative turn context."""
    side = str(context.get("side", "white"))
    other = "black" if side == "white" else "white"
    snapshot = context.get("board_snapshot") or {}
    fen = context.get("fen", snapshot.get("fen", ""))
    if not snapshot and fen:
        try:
            import chess as _chess
            from .context_builder import snapshot_board as _snapshot_board

            snapshot = _snapshot_board(
                _chess.Board(fen),
                match_id=str(context.get("match_id") or ""),
                board_version=int(context.get("state_version") or 0),
            ).to_dict()
        except Exception:  # noqa: BLE001 - fallback only for legacy direct callers
            snapshot = {}
    legal_moves: list[str] = list(context.get("legal_moves") or snapshot.get("legal_moves") or [])
    san_moves: list[str] = list(context.get("move_history") or [])
    captured = context.get("captured") or {}
    clock = context.get("clock") or {}
    warnings: list[str] = list(context.get("warnings") or [])
    rule_changes: list[str] = list(context.get("rule_changes") or [])
    attempt = int(context.get("attempt") or 1)
    previous_error = context.get("previous_error")
    previous_move = context.get("previous_move")
    resubmitted_for = context.get("resubmitted_for")
    reasoning_effort = context.get("reasoning_effort")
    timeout_counts = context.get("timeout_count") or context.get("timeout_counts") or {}
    my_timeouts = timeout_counts.get(side, 0) or 0
    opp_timeouts = timeout_counts.get(other, 0) or 0
    ascii_board = context.get("ascii_board") or snapshot.get("ascii_board") or ""
    pieces = context.get("pieces") or snapshot.get("pieces") or {}
    square_map = context.get("square_map") or snapshot.get("square_map") or {}
    check_status = context.get("check_status") or snapshot.get("in_check") or {}
    castling = context.get("castling") or snapshot.get("castling") or {}
    castling_xfen = context.get("castling_xfen") or snapshot.get("castling_xfen") or "-"
    en_passant = context.get("en_passant") if "en_passant" in context else snapshot.get("en_passant")
    halfmove = context.get("halfmove_clock", snapshot.get("halfmove_clock"))
    fullmove = context.get("fullmove_number", snapshot.get("fullmove_number"))
    board_hash = context.get("board_hash") or snapshot.get("board_hash") or ""
    game_status = context.get("game_status") or snapshot.get("game_status") or "in_progress"

    lines: list[str] = []
    # ---- 1/2. Timeout notices MUST appear before the board snapshot ----
    pending_events = [e for e in (context.get("pending_timeout_events") or []) if isinstance(e, dict)]
    # fet4 order: self-timeout notice first, then opponent-timeout notice.
    ordered = [e for e in pending_events if e.get("kind") == "self_timeout"] + [
        e for e in pending_events if e.get("kind") != "self_timeout"
    ]
    for ev in ordered[-4:]:
        lines.extend(_render_timeout_event_notice(ev, context))
        lines.append("")
    legacy_notices = context.get("timeout_notices") or []
    if legacy_notices:
        for notice in legacy_notices[-4:]:
            for notice_line in str(notice).splitlines():
                lines.append(notice_line)
            lines.append("")

    # ---- 3. Mandatory full board snapshot (single atomic source) ----
    lines.append("═══════════════════════════════════════════════════════════════")
    lines.append("BOARD STATE — YOU MUST USE THIS TO CHOOSE YOUR MOVE")
    lines.append("═══════════════════════════════════════════════════════════════")
    lines.append("")
    lines.append("=== CHESS ARENA — YOUR TURN ===")
    lines.append(f"You play: {side.upper()}")
    lines.append(
        f"Current player: {context.get('player_name') or side} ({context.get('model') or 'AI'} · {context.get('provider') or 'provider'})"
    )
    lines.append(f"Side to move: {str(context.get('side_to_move') or side).upper()}")
    lines.append(f"Match: {context.get('match_id') or '?'} · Turn ID: {context.get('turn_id') or '?'} · "
                 f"Board state version: {context.get('state_version', '?')} · Event seq: {context.get('event_seq', '?')}")
    lines.append(f"Snapshot timestamp: {context.get('snapshot_timestamp') or '?'}")
    if reasoning_effort:
        lines.append(f"Your reasoning effort is now `{reasoning_effort}`.")
    lines.append("")
    lines.append("FEN:")
    lines.append(fen)
    lines.append(f"Position (FEN): {fen}")
    lines.append("")
    lines.append('ASCII BOARD (uppercase = White, lowercase = Black, "." = empty):')
    lines.append(ascii_board)
    lines.append("")
    lines.append("STRUCTURED PIECE MAPPING (every piece, both colors):")
    lines.append(json.dumps(pieces, ensure_ascii=False, indent=2))
    lines.append("")
    lines.append(f"WHITE PIECES ({'you = WHITE' if side == 'white' else 'opponent = WHITE'}):")
    lines.extend(_fmt_piece_group(snapshot, "white"))
    lines.append(f"BLACK PIECES ({'you = BLACK' if side == 'black' else 'opponent = BLACK'}):")
    lines.extend(_fmt_piece_group(snapshot, "black"))
    lines.append("")
    lines.append('SQUARE MAP (all 64 squares; "empty" = no piece):')
    square_items = [f"{sq}={val}" for sq, val in square_map.items()]
    for i in range(0, len(square_items), 8):
        lines.append("  " + ", ".join(square_items[i : i + 8]))
    lines.append("")
    lines.append(f"SIDE TO MOVE: {str(context.get('side_to_move') or side).upper()} ({'you' if (context.get('side_to_move') or side) == side else 'opponent'})")
    lines.append(
        f"IN CHECK: {'YES' if check_status.get(side) else 'NO'} (you) · "
        f"{'YES' if check_status.get(other) else 'NO'} (opponent)"
    )
    lines.append(
        f"CASTLING RIGHTS: White {'+'.join(castling.get('white') or []) or 'none'} · "
        f"Black {'+'.join(castling.get('black') or []) or 'none'} (FEN: {castling_xfen})"
    )
    lines.append(f"EN PASSANT TARGET: {en_passant if en_passant else 'none'}")
    lines.append(f"HALF-MOVE CLOCK: {halfmove}")
    lines.append(f"FULL MOVE NUMBER: {fullmove}")
    if context.get("current_move_number") is not None:
        lines.append(f"NEXT CHESS MOVE NUMBER (accounts for skipped turns): {context.get('current_move_number')}")
    lines.append(f"BOARD HASH: {board_hash}")
    lines.append(f"GAME STATUS: {game_status}")
    if context.get("in_check"):
        lines.append("CHECK: your king is in check — you must resolve it with a legal move.")
    lines.append(f"Game status text: {context.get('status_text', 'in progress')}")
    lines.append("")
    lines.append("CHESS HISTORY — ACTUAL ACCEPTED MOVES ONLY (Events are NOT chess moves):")
    lines.append(f"LATEST ACCEPTED CHESS MOVE: {_fmt_move_detail(context.get('latest_move') or context.get('last_accepted_chess_move'))}")
    lines.append(f"YOUR LAST CHESS MOVE: {_fmt_move_detail(context.get('previous_move_by_current_player'))}")
    lines.append(f"OPPONENT LAST CHESS MOVE: {_fmt_move_detail(context.get('previous_move_by_opponent'))}")
    lines.append(f"LAST ACCEPTED MOVE BY WHITE: {_fmt_move_detail(context.get('last_accepted_move_by_white'))}")
    lines.append(f"LAST ACCEPTED MOVE BY BLACK: {_fmt_move_detail(context.get('last_accepted_move_by_black'))}")
    latest = context.get("latest_move") or context.get("last_accepted_chess_move")
    if isinstance(latest, dict) and latest.get("from"):
        who = "your move" if latest.get("color") == side else "opponent's move"
        lines.append(f"LAST-MOVE SQUARES: {latest.get('from')} → {latest.get('to')} ({who}; highlight these on your mental board)")
    else:
        lines.append("LAST-MOVE SQUARES: none (no chess move has been accepted yet)")
    lines.append("")
    lines.append("MOVE HISTORY (SAN):")
    lines.append(_format_move_history(san_moves))
    lines.append("")
    lines.append("EVENT HISTORY — RECENT TIMEOUT / SKIPPED-TURN EVENTS (NOT chess moves):")
    timeout_hist_lines = _format_timeout_event_history(context.get("timeout_events") or [])
    if timeout_hist_lines:
        lines.extend(timeout_hist_lines[1:])
    else:
        lines.append("No timeout/skip events in this game.")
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
    lines.append(
        f"YOUR MOVE TIMER: {_fmt_seconds(clock.get('remaining_move'))}"
        + (" (started at the moment this prompt was sent)" if clock.get("move_limit") is not None else "")
    )
    lines.append(f"TIMEOUTS THIS GAME — You: {my_timeouts} · Opponent: {opp_timeouts}")
    lines.append("")
    lines.append(f"YOUR LEGAL MOVES (UCI — choose EXACTLY ONE, {len(legal_moves)} options):")
    lines.append(_format_legal_moves(legal_moves))
    lines.append("═══════════════════════════════════════════════════════════════")

    # ---- 4. Time budget (exactly once per turn, frozen for this request) ----
    rem_move = clock.get("remaining_move")
    rem_total = clock.get("remaining_total")
    candidates = [float(x) for x in (rem_move, rem_total) if x is not None]
    effective = min(candidates) if candidates else None
    move_limit = clock.get("move_limit")
    total_limit = clock.get("total_limit")
    lines.append("")
    lines.append("═══════════════════════════════════════════════════════════════")
    lines.append("CHESS ARENA — TURN TIME BUDGET")
    lines.append("YOUR TIME BUDGET FOR THIS MOVE")
    lines.append("═══════════════════════════════════════════════════════════════")
    lines.append("")
    lines.append(f"Player: {side.upper()}")
    lines.append(
        "Total match time remaining: "
        + ("unlimited" if total_limit is None else _fmt_seconds(rem_total) + f" of {format_duration(total_limit)}")
    )
    lines.append(
        "Individual move-time allowance: "
        + ("unlimited" if move_limit is None else _fmt_seconds(rem_move) + f" of {format_duration(move_limit)}")
    )
    if effective is not None:
        lines.append(f"Effective generation deadline: {_fmt_seconds(effective)} remaining (hard deadline starts NOW).")
    else:
        lines.append("Effective generation deadline: unlimited — there is no move-time or match-time deadline. Take the time you need, but do not stall indefinitely.")
    lines.append("The application's authoritative clock manager enforces the deadline independently.")
    if move_limit is not None:
        lines.append(
            f"If you do not submit a legal move before the deadline, your generation will be CUT OFF "
            "and your turn will be SKIPPED. You will receive a fresh timer on your next turn."
        )
    lines.append("EARLY SUBMISSION IS ALLOWED AND ENCOURAGED — the moment you have a valid move, submit it. Do not wait for the deadline.")
    lines.append("There will be NO further time messages during your thinking. You are responsible for your own pace.")
    lines.append("PRIORITY: 1) Analyze the complete current chessboard. 2) Select a genuinely legal move. 3) Submit the move as soon as you are ready. 4) Do not delay the move for explanations, commentary, or optional output.")
    lines.append("═══════════════════════════════════════════════════════════════")

    # ---- 5. Mid-game changes ----
    reasoning_notices = context.get("reasoning_notices") or []
    if reasoning_notices:
        lines.append("")
        for notice in reasoning_notices[-4:]:
            lines.append(str(notice))
    if rule_changes:
        lines.append("")
        lines.append("MID-GAME CHANGES (rule / clock / configuration):")
        for change in rule_changes[-6:]:
            lines.append(f"- {change}")

    # Time warnings are human-UI milestones and are intentionally never
    # injected into the AI prompt.

    # ---- 5. Comments / table talk ----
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

    # ---- 6. Previous matches (first turn only) ----
    previous_matches = context.get("previous_matches") or []
    if previous_matches:
        lines.append("")
        for entry in previous_matches:
            lines.append(str(entry))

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
        lines.append("- The board did not change. You MUST choose a move from the legal move list above.")

    lines.append("")
    lines.append("ABOUT THE GAME HISTORY:")
    lines.append('- "Chess moves" = actual accepted legal moves only; these are the only things that changed the board.')
    lines.append('- "Events" = timeouts, skipped turns, provider/model/API/reasoning changes, rule changes, cancellations, game start/end; events do NOT change the board and are NOT chess moves.')
    lines.append("- If your opponent timed out, their turn was SKIPPED — they did not make a move. Their most recent ACTUAL move is shown above.")
    lines.append("- The board snapshot above is current and authoritative. Trust it over any inference from history or conversation memory.")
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
