"""Authoritative chess rules engine built on python-chess.

The engine is the single source of truth for positions, legal moves, move
history, captures, terminal states, FEN and PGN.  Nothing outside this module
is allowed to mutate the board.
"""
from __future__ import annotations

import datetime as _dt
import re
from dataclasses import dataclass, field
from typing import Any

import chess
import chess.pgn

STARTING_FEN = chess.STARTING_FEN

# Strict UCI move format required by the anti-cheat pipeline.  The final
# normalised move proposed by an AI must match this before it ever reaches
# python-chess.
STRICT_UCI_RE = re.compile(r"^[a-h][1-8][a-h][1-8][qrbn]?$")


def is_strict_uci(value: Any) -> bool:
    return isinstance(value, str) and bool(STRICT_UCI_RE.fullmatch(value))


@dataclass(frozen=True)
class GameOutcome:
    """Result of inspecting a position."""

    over: bool
    winner: str | None = None  # "white" | "black" | None
    reason: str | None = None  # e.g. "checkmate", "stalemate", "ongoing"
    detail: str = ""

    @property
    def is_draw(self) -> bool:
        return self.over and self.winner is None

    def to_dict(self) -> dict[str, Any]:
        return {
            "over": self.over,
            "winner": self.winner,
            "reason": self.reason,
            "detail": self.detail,
            "is_draw": self.is_draw,
        }


@dataclass
class MoveRecord:
    """Immutable record of one accepted move."""

    ply: int
    color: str  # "white" | "black"
    uci: str
    san: str
    fen_before: str
    fen_after: str
    captured: str | None = None  # piece symbol captured, e.g. "p", "N"
    captured_color: str | None = None
    is_check: bool = False
    is_checkmate: bool = False
    actor: str = "ai"  # "ai" | "human"
    comment: str = ""
    latency_ms: float | None = None
    reasoning_effort: str | None = None
    turn_id: str | None = None
    warnings: list[str] = field(default_factory=list)
    timestamp: float = 0.0
    # Chess-history metadata (actual accepted legal moves only).
    move_id: str = ""
    match_id: str = ""
    move_number: int = 0
    from_square: str = ""
    to_square: str = ""
    promotion: str | None = None
    board_version_before: int = 0
    board_version_after: int = 0
    duration_ms: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "ply": self.ply,
            "move_id": self.move_id,
            "match_id": self.match_id,
            "move_number": self.move_number,
            "color": self.color,
            "side": self.color,
            "uci": self.uci,
            "san": self.san,
            "from": self.from_square or self.uci[:2],
            "to": self.to_square or self.uci[2:4],
            "promotion": self.promotion,
            "fen_before": self.fen_before,
            "fen_after": self.fen_after,
            "captured": self.captured,
            "captured_color": self.captured_color,
            "is_check": self.is_check,
            "is_checkmate": self.is_checkmate,
            "actor": self.actor,
            "comment": self.comment,
            "latency_ms": self.latency_ms,
            "duration_ms": self.duration_ms,
            "reasoning_effort": self.reasoning_effort,
            "turn_id": self.turn_id,
            "warnings": list(self.warnings),
            "previous_board_version": self.board_version_before,
            "resulting_board_version": self.board_version_after,
            "timestamp": self.timestamp,
        }


@dataclass
class ValidationResult:
    ok: bool
    move: chess.Move | None = None
    error: str | None = None
    error_kind: str | None = None  # "bad_format" | "illegal"

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "uci": self.move.uci() if self.move else None,
            "error": self.error,
            "error_kind": self.error_kind,
        }


def color_name(color: chess.Color) -> str:
    return "white" if color == chess.WHITE else "black"


def other_color(side: str) -> str:
    return "black" if side == "white" else "white"


def side_to_color(side: str) -> chess.Color:
    return chess.WHITE if side == "white" else chess.BLACK


def parse_side(side: str) -> str:
    s = (side or "").strip().lower()
    if s not in ("white", "black"):
        raise ValueError(f"invalid side: {side!r}")
    return s


class ChessEngine:
    """Thin, strict wrapper around ``chess.Board``."""

    def __init__(self, fen: str = STARTING_FEN) -> None:
        self._initial_fen = fen
        self.board = chess.Board(fen)

    # ------------------------------------------------------------------ state
    def reset(self) -> None:
        self.board = chess.Board(self._initial_fen)

    def fen(self) -> str:
        return self.board.fen()

    def turn(self) -> str:
        return color_name(self.board.turn)

    def fullmove_number(self) -> int:
        return self.board.fullmove_number

    def halfmove_clock(self) -> int:
        return self.board.halfmove_clock

    def in_check(self) -> bool:
        return self.board.is_check()

    def legal_moves(self) -> list[chess.Move]:
        return list(self.board.legal_moves)

    def legal_moves_uci(self) -> list[str]:
        return sorted(m.uci() for m in self.board.legal_moves)

    def piece_map(self) -> dict[str, str]:
        """Map square name -> piece symbol (e.g. ``{"e1": "K"}``)."""
        out: dict[str, str] = {}
        for sq, piece in self.board.piece_map().items():
            out[chess.square_name(sq)] = piece.symbol()
        return out

    def piece_count(self) -> int:
        return chess.popcount(self.board.occupied)

    # -------------------------------------------------------------- validation
    def validate_move(self, move_text: str, side: str | None = None) -> ValidationResult:
        """Validate a UCI move string against the current legal moves.

        Never coerces an illegal move into another move.  SAN is accepted as an
        exact alternate notation only when it parses unambiguously to a legal
        move (AI prompts always list UCI moves).
        """
        if not isinstance(move_text, str):
            return ValidationResult(False, error="move must be a string", error_kind="bad_format")
        raw = move_text.strip()
        if not raw:
            return ValidationResult(False, error="empty move", error_kind="bad_format")
        if len(raw) > 24:
            return ValidationResult(False, error="move string too long", error_kind="bad_format")
        if side is not None and parse_side(side) != self.turn():
            return ValidationResult(
                False,
                error=f"it is {self.turn()}'s turn, not {side}'s",
                error_kind="illegal",
            )
        norm = raw.lower().replace(" ", "")
        # Normalise common promotion spellings such as e7e8=Q.
        if "=" in norm:
            norm = norm.replace("=", "")
        try:
            move = chess.Move.from_uci(norm)
        except ValueError:
            move = None
        if move is not None:
            if move in self.board.legal_moves:
                return ValidationResult(True, move=move)
            if move.promotion is None and self.board.piece_at(move.from_square) is not None:
                # Give a precise error for missing promotion suffix.
                piece = self.board.piece_at(move.from_square)
                if (
                    piece is not None
                    and piece.piece_type == chess.PAWN
                    and chess.square_rank(move.to_square) in (0, 7)
                    and any(
                        m.from_square == move.from_square and m.to_square == move.to_square
                        for m in self.board.legal_moves
                    )
                ):
                    return ValidationResult(
                        False,
                        error=(
                            f"illegal move {raw!r}: promotion piece required "
                            f"(use e.g. {chess.square_name(move.from_square)}"
                            f"{chess.square_name(move.to_square)}q)"
                        ),
                        error_kind="illegal",
                    )
            return ValidationResult(
                False,
                error=f"illegal move {raw!r}: not a legal move in the current position",
                error_kind="illegal",
            )
        # SAN fallback (e.g. "Nf3", "O-O", "exd5").
        san_try = raw
        try:
            move = self.board.parse_san(san_try)
        except (ValueError, chess.InvalidMoveError, chess.IllegalMoveError, chess.AmbiguousMoveError):
            move = None
        if move is not None and move in self.board.legal_moves:
            return ValidationResult(True, move=move)
        return ValidationResult(
            False,
            error=f"invalid move format {raw!r}: expected UCI like e2e4",
            error_kind="bad_format",
        )

    def validate_uci_strict(self, uci: str) -> ValidationResult:
        """Validate UCI only (used for human moves coming from the UI)."""
        if not isinstance(uci, str):
            return ValidationResult(False, error="move must be a string", error_kind="bad_format")
        norm = uci.strip().lower().replace(" ", "")
        if "=" in norm:
            norm = norm.replace("=", "")
        try:
            move = chess.Move.from_uci(norm)
        except ValueError:
            return ValidationResult(False, error=f"invalid UCI move {uci!r}", error_kind="bad_format")
        if move not in self.board.legal_moves:
            return ValidationResult(
                False,
                error=f"illegal move {uci!r}",
                error_kind="illegal",
            )
        return ValidationResult(True, move=move)

    # ------------------------------------------------------------------ apply
    # ANTI-CHEAT INVARIANT: the only two calls to ``board.push`` in the entire
    # package live in this class -- ``apply_move`` (the trusted validator /
    # applier for accepted moves) and ``rebuild_from_records`` (deterministic
    # replay during restore/integrity verification).  No adapter, HTTP route or
    # frontend helper ever receives the board object or mutates it.
    def _captured_piece(self, move: chess.Move) -> chess.Piece | None:
        if self.board.is_en_passant(move):
            ep_sq = chess.square(chess.square_file(move.to_square), chess.square_rank(move.from_square))
            return self.board.piece_at(ep_sq)
        return self.board.piece_at(move.to_square)

    def validate_move_strict(self, uci: Any, side: str | None = None) -> ValidationResult:
        """Strict single-path validator: regex -> Move.from_uci -> legal set.

        Unlike ``validate_move`` this never accepts SAN fallback; it is the
        pipeline required for AI move proposals.  It does not mutate the board.
        """
        if not isinstance(uci, str):
            return ValidationResult(False, error="move must be a string", error_kind="bad_format")
        raw = uci.strip()
        if side is not None and parse_side(side) != self.turn():
            return ValidationResult(False, error=f"it is {self.turn()}'s turn, not {side}'s", error_kind="illegal")
        if not is_strict_uci(raw):
            return ValidationResult(
                False,
                error=f"invalid move format {raw!r}: expected strict UCI like e2e4",
                error_kind="bad_format",
            )
        try:
            move = chess.Move.from_uci(raw)
        except ValueError:
            return ValidationResult(False, error=f"invalid UCI move {raw!r}", error_kind="bad_format")
        if move not in self.board.legal_moves:
            return ValidationResult(
                False,
                error=f"illegal move {raw!r}: not a legal move in the current position",
                error_kind="illegal",
            )
        return ValidationResult(True, move=move)

    def apply_move(
        self,
        move: chess.Move,
        *,
        actor: str = "ai",
        comment: str = "",
        latency_ms: float | None = None,
        reasoning_effort: str | None = None,
        turn_id: str | None = None,
        warnings: list[str] | None = None,
        timestamp: float = 0.0,
        ply: int | None = None,
        move_number: int | None = None,
    ) -> MoveRecord:
        """Validate and apply one legal move; returns its immutable record.

        Pipeline (the only path that mutates the authoritative board):
          move in legal_moves -> snapshot FEN -> board.push -> verify FEN changed.
        """
        uci = move.uci()
        if not is_strict_uci(uci):
            raise ValueError(f"refusing to apply non-UCI move {uci!r}")
        if move not in self.board.legal_moves:
            raise ValueError(f"refusing to apply illegal move {uci}")
        fen_before = self.board.fen()
        mover = self.turn()
        move_number_value = int(move_number) if move_number is not None else int(self.board.fullmove_number)
        san = self.board.san(move)
        captured_piece = self._captured_piece(move)
        self.board.push(move)
        fen_after = self.board.fen()
        if fen_after == fen_before:
            # A chess move must always change the authoritative position.
            raise ValueError(f"move {uci} did not change the board position")
        record = MoveRecord(
            ply=ply if ply is not None else self.board.ply(),
            color=mover,
            uci=uci,
            san=san,
            fen_before=fen_before,
            fen_after=fen_after,
            captured=captured_piece.symbol() if captured_piece else None,
            captured_color=color_name(captured_piece.color) if captured_piece else None,
            is_check=self.board.is_check(),
            is_checkmate=self.board.is_checkmate(),
            actor=actor,
            comment=comment,
            latency_ms=latency_ms,
            reasoning_effort=reasoning_effort,
            turn_id=turn_id,
            warnings=list(warnings or []),
            timestamp=timestamp,
            move_number=move_number_value,
            from_square=uci[:2],
            to_square=uci[2:4],
            promotion=uci[4] if len(uci) > 4 else None,
        )
        return record

    # ------------------------------------------------------- timeout turn skip
    def skip_turn(self, side: str | None = None) -> dict[str, Any]:
        """Apply the custom Chess Arena move-timeout turn skip to the board.

        This is NOT a chess move: pieces, captured counts, castling rights,
        halfmove/fullmove counters and move history are all preserved.  We flip
        the side to move and clear the en-passant square because the entitled
        turn expired without being used.  The timeout skip is recorded in the
        application event log, never in move history or PGN.
        """
        before = self.board.fen()
        if side is not None and parse_side(side) != self.turn():
            raise ValueError(f"cannot skip {side}'s turn while it is {self.turn()}'s turn")
        skipped = self.turn()
        self.board.turn = not self.board.turn
        self.board.ep_square = None
        after = self.board.fen()
        return {
            "skipped_side": skipped,
            "next_side": self.turn(),
            "fen_before": before,
            "fen_after": after,
            "en_passant_cleared": "-" in after.split(" ")[3],
        }

    @staticmethod
    def _apply_position_log_to_board(board: chess.Board, position_log: list[dict[str, Any]]) -> None:
        """Replay authoritative moves and application skip events in order.

        Skips are the custom Chess Arena rule: flip side to move and clear the
        en-passant square without moving any piece.  Kept inside engine.py so
        ``board.push`` remains confined to the trusted engine module.
        """
        for item in position_log:
            kind = item.get("kind")
            if kind == "move":
                move = chess.Move.from_uci(str(item.get("uci") or ""))
                if move not in board.legal_moves:
                    raise ValueError(f"position log contains illegal move {item.get('uci')}")
                board.push(move)
            elif kind == "skip":
                side = item.get("side")
                if side is not None and parse_side(str(side)) != color_name(board.turn):
                    raise ValueError(f"skip event side {side} does not match side to move")
                board.turn = not board.turn
                board.ep_square = None
            else:
                raise ValueError(f"unknown position log entry kind {kind!r}")

    @classmethod
    def replay_position_log(cls, position_log: list[dict[str, Any]], initial_fen: str = STARTING_FEN) -> str:
        """Recompute the authoritative expected FEN from moves + skip events."""
        board = chess.Board(initial_fen)
        cls._apply_position_log_to_board(board, position_log)
        return board.fen()

    def rebuild_from_position_log(self, position_log: list[dict[str, Any]]) -> None:
        """Restore the board from authoritative moves + skip events."""
        board = chess.Board(self._initial_fen)
        self._apply_position_log_to_board(board, position_log)
        self.board = board

    @staticmethod
    def replay_fen(records: list[MoveRecord], initial_fen: str = STARTING_FEN) -> str:
        """Recompute the expected FEN from accepted move history alone."""
        board = chess.Board(initial_fen)
        for rec in records:
            move = chess.Move.from_uci(rec.uci)
            if move not in board.legal_moves:
                raise ValueError(f"history contains illegal move {rec.uci}")
            board.push(move)
        return board.fen()

    def rebuild_from_records(self, records: list[MoveRecord]) -> None:
        """Restore the board by replaying accepted moves from the initial FEN.

        Replaying (instead of loading a FEN) preserves repetition history,
        castling rights and en-passant state exactly as they were.
        """
        board = chess.Board(self._initial_fen)
        for rec in records:
            move = chess.Move.from_uci(rec.uci)
            if move not in board.legal_moves:
                raise ValueError(f"history contains illegal move {rec.uci}")
            board.push(move)
        self.board = board

    # ---------------------------------------------------------------- outcome
    def outcome(self) -> GameOutcome:
        b = self.board
        if b.is_checkmate():
            winner = "black" if b.turn == chess.WHITE else "white"
            return GameOutcome(True, winner=winner, reason="checkmate", detail="Checkmate")
        if b.is_stalemate():
            return GameOutcome(True, winner=None, reason="stalemate", detail="Stalemate")
        if b.is_insufficient_material():
            return GameOutcome(True, winner=None, reason="insufficient_material", detail="Insufficient material")
        if b.is_seventyfive_moves():
            return GameOutcome(True, winner=None, reason="seventyfive_moves", detail="75-move rule")
        if b.is_fivefold_repetition():
            return GameOutcome(True, winner=None, reason="fivefold_repetition", detail="Fivefold repetition")
        if b.is_fifty_moves():
            return GameOutcome(True, winner=None, reason="fifty_moves", detail="Fifty-move rule")
        if b.is_repetition(3):
            return GameOutcome(True, winner=None, reason="threefold_repetition", detail="Threefold repetition")
        return GameOutcome(False, reason="ongoing", detail="Game in progress")

    # --------------------------------------------------------------- captures
    @staticmethod
    def capture_ledger(records: list[MoveRecord]) -> dict[str, Any]:
        """Return captured piece lists and counts from accepted move records."""
        by_white: list[str] = []
        by_black: list[str] = []
        for rec in records:
            if rec.captured:
                if rec.color == "white":
                    by_white.append(rec.captured)
                else:
                    by_black.append(rec.captured)
        return {
            "white": by_white,
            "black": by_black,
            "white_count": len(by_white),
            "black_count": len(by_black),
        }

    # -------------------------------------------------------------- FEN / PGN
    def export_pgn(
        self,
        records: list[MoveRecord],
        *,
        white: str = "White",
        black: str = "Black",
        result: str | None = None,
    ) -> str:
        """Build a PGN string from the accepted move records."""
        game = chess.pgn.Game()
        game.headers["Event"] = "Chess Arena Match"
        game.headers["Site"] = "Chess Arena"
        game.headers["Date"] = _dt.date.today().strftime("%Y.%m.%d")
        game.headers["White"] = white or "White"
        game.headers["Black"] = black or "Black"
        if self._initial_fen != STARTING_FEN:
            game.setup(self._initial_fen)
        if result is None:
            outcome = self.outcome()
            if not outcome.over:
                result = "*"
            elif outcome.winner == "white":
                result = "1-0"
            elif outcome.winner == "black":
                result = "0-1"
            else:
                result = "1/2-1/2"
        game.headers["Result"] = result
        # Under the custom timeout-skip rule a player may move twice in a row
        # (opponent skipped) or a move may be absent.  Standard python-chess
        # variation writing would silently mislabel the side of later moves,
        # so use explicit move-number/colour movetext in that case while still
        # emitting ONLY genuinely accepted moves (never a fake skip move).
        standard_alternation = all(
            rec.color == ("white" if idx % 2 == 0 else "black")
            for idx, rec in enumerate(records)
        )
        if not standard_alternation:
            header_lines = [
                f'[Event "{game.headers["Event"]}"]',
                f'[Site "{game.headers["Site"]}"]',
                f'[Date "{game.headers["Date"]}"]',
                f'[White "{game.headers["White"]}"]',
                f'[Black "{game.headers["Black"]}"]',
            ]
            if self._initial_fen != STARTING_FEN:
                header_lines.append(f'[SetUp "1"]')
                header_lines.append(f'[FEN "{self._initial_fen}"]')
            header_lines.append(f'[Result "{result}"]')
            tokens: list[str] = []
            prev: MoveRecord | None = None
            for rec in records:
                num = rec.move_number or 1
                if rec.color == "white":
                    tokens.append(f"{num}. {rec.san}")
                elif prev is not None and prev.color == "white" and (prev.move_number or 1) == num:
                    tokens.append(rec.san)
                else:
                    tokens.append(f"{num}... {rec.san}")
                if rec.comment:
                    tokens.append("{" + rec.comment.replace("}", ")") + "}")
                prev = rec
            tokens.append(result)
            return "\n".join(header_lines) + "\n\n" + " ".join(tokens) + "\n"
        node: chess.pgn.GameNode = game
        for rec in records:
            move = chess.Move.from_uci(rec.uci)
            node = node.add_variation(move)
            if rec.comment:
                node.comment = rec.comment
        return str(game)

    def export_moves_san(self, records: list[MoveRecord]) -> list[str]:
        return [rec.san for rec in records]
