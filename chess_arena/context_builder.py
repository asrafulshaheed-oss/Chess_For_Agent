"""Centralized authoritative board snapshot and AI turn-context construction.

Every AI prompt is built from one atomic read of the live ``chess.Board``:
FEN, the 8x8 ASCII board, the structured piece inventory, the 64-square map,
legal moves, and the board hash are all derived from that single FEN snapshot.
The context combines the separate chess-move history (actual accepted moves)
and application event history (timeouts/skips/changes) without ever merging
them into one ambiguous sequence.
"""
from __future__ import annotations

import datetime as _dt
import hashlib
import json
from dataclasses import asdict, dataclass
from typing import Any

import chess

FILES = "abcdefgh"
RANKS = "12345678"
PIECE_TYPE_KEYS = {
    chess.KING: "king",
    chess.QUEEN: "queen",
    chess.ROOK: "rooks",
    chess.BISHOP: "bishops",
    chess.KNIGHT: "knights",
    chess.PAWN: "pawns",
}
PIECE_NAME_TO_TYPE = {
    "pawn": chess.PAWN,
    "knight": chess.KNIGHT,
    "bishop": chess.BISHOP,
    "rook": chess.ROOK,
    "queen": chess.QUEEN,
    "king": chess.KING,
}


class BoardContextError(RuntimeError):
    """Raised when a board snapshot cannot be made internally consistent."""


@dataclass(frozen=True)
class BoardSnapshot:
    match_id: str
    board_version: int
    snapshot_timestamp: str
    fen: str
    ascii_board: str
    pieces: dict[str, dict[str, list[str]]]
    square_map: dict[str, str]
    side_to_move: str
    in_check: dict[str, bool]
    game_status: str
    castling: dict[str, list[str]]
    castling_xfen: str
    en_passant: str | None
    halfmove_clock: int
    fullmove_number: int
    legal_moves: list[str]
    board_hash: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _now_iso() -> str:
    return _dt.datetime.now(_dt.timezone.utc).isoformat()


def _ascii_from_rows(rows: list[str]) -> str:
    border = "  " + "+---" * 8 + "+"
    lines = [border]
    for rank_label, row in zip("87654321", rows):
        lines.append(f"{rank_label} " + "".join(f"| {ch} " for ch in row) + "|")
        lines.append(border)
    lines.append("    " + "   ".join(FILES))
    return "\n".join(lines)


def _render_ascii_from_piece_map(piece_map: dict[int, chess.Piece]) -> str:
    rows: list[str] = []
    for rank in range(7, -1, -1):
        cells = []
        for file_idx in range(8):
            sq = chess.square(file_idx, rank)
            piece = piece_map.get(sq)
            cells.append(piece.symbol() if piece is not None else ".")
        rows.append("".join(cells))
    return _ascii_from_rows(rows)


def _piece_square_map(board: chess.Board) -> dict[str, str]:
    out: dict[str, str] = {}
    for rank in range(7, -1, -1):
        for file_idx in range(8):
            sq = chess.square(file_idx, rank)
            name = chess.square_name(sq)
            piece = board.piece_at(sq)
            if piece is None:
                out[name] = "empty"
            else:
                color = "white" if piece.color == chess.WHITE else "black"
                out[name] = f"{color}_{PIECE_TYPE_KEYS[piece.piece_type].rstrip('s')}"
    return out


def _piece_inventory(board: chess.Board) -> dict[str, dict[str, list[str]]]:
    inv: dict[str, dict[str, list[str]]] = {
        "white": {k: [] for k in ("king", "queen", "rooks", "bishops", "knights", "pawns")},
        "black": {k: [] for k in ("king", "queen", "rooks", "bishops", "knights", "pawns")},
    }
    for sq in sorted(board.piece_map()):
        piece = board.piece_map()[sq]
        color = "white" if piece.color == chess.WHITE else "black"
        inv[color][PIECE_TYPE_KEYS[piece.piece_type]].append(chess.square_name(sq))
    return inv


def _king_in_check(board: chess.Board, color: chess.Color) -> bool:
    king_sq = board.king(color)
    if king_sq is None:
        return False
    return bool(board.is_attacked_by(not color, king_sq))


def snapshot_board(
    board: chess.Board,
    *,
    match_id: str = "",
    board_version: int = 0,
    snapshot_timestamp: str | None = None,
) -> BoardSnapshot:
    """Create one immutable board snapshot from an atomic FEN read."""
    fen = board.fen()
    # All representations below are derived from this exact FEN snapshot so
    # they cannot disagree even if the live board were touched concurrently.
    snap = chess.Board(fen)
    pieces = _piece_inventory(snap)
    square_map = _piece_square_map(snap)
    ascii_board = _render_ascii_from_piece_map(snap.piece_map())
    side_to_move = "white" if snap.turn == chess.WHITE else "black"
    in_check = {
        "white": _king_in_check(snap, chess.WHITE),
        "black": _king_in_check(snap, chess.BLACK),
    }
    if snap.is_checkmate():
        status = "checkmate"
    elif snap.is_stalemate():
        status = "stalemate"
    elif snap.is_insufficient_material():
        status = "insufficient_material"
    elif snap.is_check():
        status = "check"
    else:
        status = "in_progress"
    castling = {
        "white": [c for c in ("K", "Q") if snap.has_castling_rights(chess.WHITE) and c in snap.castling_xfen()],
        "black": [c for c in ("k", "q") if snap.has_castling_rights(chess.BLACK) and c in snap.castling_xfen()],
    }
    # Use explicit right letters so partial rights (only K or only Q) show exactly.
    xfen = snap.castling_xfen()
    castling = {
        "white": [c for c in ("K", "Q") if c in xfen],
        "black": [c for c in ("k", "q") if c in xfen],
    }
    return BoardSnapshot(
        match_id=str(match_id or ""),
        board_version=int(board_version or 0),
        snapshot_timestamp=snapshot_timestamp or _now_iso(),
        fen=fen,
        ascii_board=ascii_board,
        pieces=pieces,
        square_map=square_map,
        side_to_move=side_to_move,
        in_check=in_check,
        game_status=status,
        castling=castling,
        castling_xfen=xfen,
        en_passant=chess.square_name(snap.ep_square) if snap.ep_square is not None else None,
        halfmove_clock=int(snap.halfmove_clock),
        fullmove_number=int(snap.fullmove_number),
        legal_moves=sorted(m.uci() for m in snap.legal_moves),
        board_hash="sha256:" + hashlib.sha256(fen.encode("utf-8")).hexdigest(),
    )


def validate_board_snapshot(snapshot: BoardSnapshot | dict[str, Any], board: chess.Board) -> list[str]:
    """Return a list of consistency errors (empty means valid)."""
    snap = snapshot.to_dict() if isinstance(snapshot, BoardSnapshot) else dict(snapshot or {})
    errors: list[str] = []
    expected_fen = board.fen()
    if snap.get("fen") != expected_fen:
        errors.append("FEN does not match the authoritative board")
        return errors
    snap_board = chess.Board(expected_fen)
    expected_piece_map = snap_board.piece_map()
    pieces = snap.get("pieces") or {}
    square_map = snap.get("square_map") or {}
    # 64-square map checks.
    all_squares = {chess.square_name(chess.square(f, r)) for r in range(8) for f in range(8)}
    if len(square_map) != 64 or set(square_map.keys()) != all_squares:
        errors.append("square_map must contain all 64 squares exactly once")
    # Reconstruct pieces from inventory and from square_map independently.
    inv_map: dict[int, str] = {}
    inv_errors = False
    for color_name, color in (("white", chess.WHITE), ("black", chess.BLACK)):
        color_pieces = pieces.get(color_name) if isinstance(pieces, dict) else None
        if not isinstance(color_pieces, dict):
            errors.append(f"pieces.{color_name} missing")
            inv_errors = True
            continue
        for key in ("king", "queen", "rooks", "bishops", "knights", "pawns"):
            squares = color_pieces.get(key)
            if not isinstance(squares, list):
                errors.append(f"pieces.{color_name}.{key} must be a list")
                inv_errors = True
                continue
            singular = key[:-1] if key.endswith("s") else key
            try:
                piece_type = PIECE_NAME_TO_TYPE[singular]
            except KeyError:
                errors.append(f"pieces.{color_name}.{key} has unknown type")
                continue
            for sq_name in squares:
                try:
                    sq = chess.parse_square(str(sq_name))
                except ValueError:
                    errors.append(f"invalid square {sq_name!r} in pieces.{color_name}.{key}")
                    continue
                if sq in inv_map:
                    errors.append(f"square {sq_name} listed more than once in piece inventory")
                expected_piece = chess.Piece(piece_type, color)
                inv_map[sq] = expected_piece.symbol()
                map_value = square_map.get(str(sq_name))
                if map_value != f"{color_name}_{singular}":
                    errors.append(f"piece {sq_name} mismatch between inventory and square_map")
    if not inv_errors:
        for k in ("white", "black"):
            if not pieces.get(k, {}).get("king"):
                # Both kings should exist in any legal chess position.
                if expected_piece_map and any(p.piece_type == chess.KING and (p.color == chess.WHITE) == (k == "white") for p in expected_piece_map.values()):
                    errors.append(f"{k} king missing from piece inventory")
        if inv_map != {sq: p.symbol() for sq, p in expected_piece_map.items()}:
            errors.append("piece inventory does not match the authoritative board")
    # square_map -> board reconstruction.
    map_reconstructed: dict[int, str] = {}
    for sq_name, val in square_map.items():
        if val == "empty":
            continue
        parts = str(val).split("_", 1)
        if len(parts) != 2 or parts[0] not in ("white", "black") or parts[1] not in PIECE_NAME_TO_TYPE:
            errors.append(f"invalid square_map value at {sq_name}: {val!r}")
            continue
        try:
            sq = chess.parse_square(str(sq_name))
        except ValueError:
            errors.append(f"invalid square key {sq_name!r}")
            continue
        map_reconstructed[sq] = chess.Piece(PIECE_NAME_TO_TYPE[parts[1]], chess.WHITE if parts[0] == "white" else chess.BLACK).symbol()
    if map_reconstructed != {sq: p.symbol() for sq, p in expected_piece_map.items()}:
        errors.append("square_map does not match the authoritative board")
    # ASCII board must render the same placement.
    expected_ascii = _render_ascii_from_piece_map(expected_piece_map)
    if snap.get("ascii_board") != expected_ascii:
        errors.append("ASCII board does not match the authoritative board")
    if snap.get("side_to_move") != ("white" if snap_board.turn == chess.WHITE else "black"):
        errors.append("side_to_move mismatch")
    expected_checks = {
        "white": _king_in_check(snap_board, chess.WHITE),
        "black": _king_in_check(snap_board, chess.BLACK),
    }
    if snap.get("in_check") != expected_checks:
        errors.append("check status mismatch")
    if snap.get("castling_xfen") != snap_board.castling_xfen():
        errors.append("castling rights mismatch")
    expected_castling = {
        "white": [c for c in ("K", "Q") if c in snap_board.castling_xfen()],
        "black": [c for c in ("k", "q") if c in snap_board.castling_xfen()],
    }
    if snap.get("castling") != expected_castling:
        errors.append("castling rights mapping mismatch")
    expected_ep = chess.square_name(snap_board.ep_square) if snap_board.ep_square is not None else None
    if snap.get("en_passant") != expected_ep:
        errors.append("en passant target mismatch")
    if snap.get("halfmove_clock") != snap_board.halfmove_clock:
        errors.append("halfmove clock mismatch")
    if snap.get("fullmove_number") != snap_board.fullmove_number:
        errors.append("fullmove number mismatch")
    expected_legal = sorted(m.uci() for m in snap_board.legal_moves)
    if snap.get("legal_moves") != expected_legal:
        errors.append("legal moves do not match the authoritative board")
    expected_hash = "sha256:" + hashlib.sha256(expected_fen.encode("utf-8")).hexdigest()
    if snap.get("board_hash") != expected_hash:
        errors.append("board_hash mismatch")
    return errors


def build_verified_snapshot(
    board: chess.Board,
    *,
    match_id: str = "",
    board_version: int = 0,
    snapshot_timestamp: str | None = None,
) -> BoardSnapshot:
    """Build and validate a snapshot, retrying once from authoritative state."""
    errors: list[str] = []
    for _attempt in range(2):
        snap = snapshot_board(
            board,
            match_id=match_id,
            board_version=board_version,
            snapshot_timestamp=snapshot_timestamp,
        )
        errors = validate_board_snapshot(snap, board)
        if not errors:
            return snap
    raise BoardContextError("; ".join(errors) or "unknown board snapshot inconsistency")


def move_summary(record: Any) -> dict[str, Any] | None:
    """Summarize one accepted MoveRecord from chess history for prompts/UI."""
    if record is None:
        return None
    fen_before = str(getattr(record, "fen_before", "") or "")
    parts = fen_before.split()
    fen_move_number = int(parts[5]) if len(parts) > 5 and parts[5].isdigit() else 0
    recorded_move_number = int(getattr(record, "move_number", 0) or 0)
    move_number = recorded_move_number or fen_move_number
    uci = str(getattr(record, "uci", "") or "")
    return {
        "color": getattr(record, "color", ""),
        "side": getattr(record, "color", ""),
        "move_id": getattr(record, "move_id", None),
        "move_number": move_number,
        "ply": getattr(record, "ply", 0),
        "uci": uci,
        "san": getattr(record, "san", ""),
        "from": uci[:2] if len(uci) >= 4 else "",
        "to": uci[2:4] if len(uci) >= 4 else "",
        "promotion": uci[4] if len(uci) > 4 else None,
        "captured": getattr(record, "captured", None),
        "captured_color": getattr(record, "captured_color", None),
        "is_check": bool(getattr(record, "is_check", False)),
        "is_checkmate": bool(getattr(record, "is_checkmate", False)),
        "resulting_board_version": getattr(record, "board_version_after", getattr(record, "board_version", 0)),
        "previous_board_version": getattr(record, "board_version_before", 0),
        "timestamp": getattr(record, "timestamp", 0.0),
    }


def build_turn_context(
    snapshot: BoardSnapshot,
    *,
    side: str,
    history: list[Any],
    timeout_count: dict[str, int],
    timeout_events: list[dict[str, Any]],
    pending_timeout_events: list[dict[str, Any]],
    timeout_notices: list[str],
    captured: dict[str, Any],
    clock: dict[str, Any],
    legal_moves: list[str] | None = None,
    **extra: Any,
) -> dict[str, Any]:
    """Assemble the single authoritative player-specific turn context."""
    side_name = "white" if side == "white" else "black"
    other_name = "black" if side_name == "white" else "white"

    def last_for(color: str) -> dict[str, Any] | None:
        for rec in reversed(history):
            if getattr(rec, "color", None) == color:
                return move_summary(rec)
        return None

    latest = move_summary(history[-1]) if history else None
    last_white = last_for("white")
    last_black = last_for("black")
    my_last = last_white if side_name == "white" else last_black
    opp_last = last_black if side_name == "white" else last_white
    recent_moves = [move_summary(rec) for rec in history[-12:]]
    # Keep compact, sanitized timeout event records from application history.
    recent_timeouts: list[dict[str, Any]] = []
    for ev in (timeout_events or [])[-8:]:
        if not isinstance(ev, dict):
            continue
        data = ev.get("data") if isinstance(ev.get("data"), dict) else ev
        recent_timeouts.append(
            {
                "event_type": str(data.get("event") or data.get("event_type") or "MOVE_TIMEOUT"),
                "player": str(data.get("player") or data.get("side") or ""),
                "player_type": str(data.get("player_type") or "ai"),
                "turn_id": data.get("turn_id"),
                "move_number": data.get("move_number"),
                "move_time_limit_seconds": data.get("move_time_limit_seconds"),
                "elapsed_seconds": data.get("elapsed_seconds"),
                "reason": data.get("reason") or "No valid legal move was submitted before the deadline.",
                "chess_move_executed": False,
                "board_changed": False,
                "next_player": data.get("next_player"),
                "timeout_count_for_player": data.get("timeout_count_for_player"),
                "timestamp": data.get("timestamp"),
                "message": data.get("message") or "",
            }
        )
    snapshot_dict = snapshot.to_dict()
    context: dict[str, Any] = {
        "side": side_name,
        "opponent_side": other_name,
        "fen": snapshot.fen,
        "board_hash": snapshot.board_hash,
        "board_snapshot": snapshot_dict,
        "ascii_board": snapshot.ascii_board,
        "pieces": snapshot.pieces,
        "square_map": snapshot.square_map,
        "side_to_move": snapshot.side_to_move,
        "in_check": bool(snapshot.in_check.get(side_name, False)),
        "opponent_in_check": bool(snapshot.in_check.get(other_name, False)),
        "check_status": dict(snapshot.in_check),
        "game_status": snapshot.game_status,
        "castling": dict(snapshot.castling),
        "castling_xfen": snapshot.castling_xfen,
        "en_passant": snapshot.en_passant,
        "halfmove_clock": snapshot.halfmove_clock,
        "fullmove_number": snapshot.fullmove_number,
        "legal_moves": list(legal_moves if legal_moves is not None else snapshot.legal_moves),
        "move_history": [getattr(rec, "san", "") for rec in history],
        "recent_moves": recent_moves,
        "last_accepted_chess_move": latest,
        "latest_move": latest,
        "last_accepted_move_by_white": last_white,
        "last_accepted_move_by_black": last_black,
        "previous_move_by_current_player": my_last,
        "previous_move_by_opponent": opp_last,
        "latest_chess_move": latest,
        "your_last_move": my_last,
        "opponent_last_move": opp_last,
        "captured": captured,
        "timeout_count": dict(timeout_count),
        "timeout_counts": dict(timeout_count),
        "timeout_events": recent_timeouts,
        "pending_timeout_events": [dict(e) for e in (pending_timeout_events or [])[-6:]],
        "timeout_notices": list(timeout_notices or []),
        "clock": clock,
    }
    context.update(extra)
    return context
