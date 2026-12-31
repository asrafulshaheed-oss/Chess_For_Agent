"""Robust parsing of untrusted AI model output into a chess move proposal.

Only a move string is ever extracted.  Everything else in a model response is
treated as untrusted data (a short display comment at most) and can never
change board state, rules, clocks or history.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any

import chess

from .config import MAX_COMMENT_CHARS, MAX_MODEL_RESPONSE_CHARS

ALLOWED_JSON_KEYS = {
    "move",
    "move_uci",
    "best_move",
    "uci",
    "comment",
    "explanation",
    "reasoning",
    "chat",
    "message",
    "say",
    "trash_talk",
    "taunt",
}
CHAT_KEYS = ("chat", "message", "say", "trash_talk", "taunt")
MAX_CHAT_WORDS = 10
MOVE_KEYS = ("move", "move_uci", "best_move", "uci")
SUSPICIOUS_KEYS = {
    "undo",
    "resign",
    "fen",
    "board",
    "state",
    "set_fen",
    "winner",
    "result",
    "clock",
    "rule",
    "rules",
    "admin",
    "command",
    "code",
}

_UCI_RE = re.compile(r"(?<![A-Za-z0-9])([a-h][1-8][a-h][1-8][qrbnQRBN]?)(?![A-Za-z0-9])")
_SAN_RE = re.compile(
    r"(?<![A-Za-z0-9])("
    r"O-O-O|O-O|0-0-0|0-0|"
    r"[KQRBN][a-h]?[1-8]?x?[a-h][1-8][+#]?|"
    r"[a-h]x?[a-h][1-8](?:=[QRBN])?[+#]?"
    r")(?![A-Za-z0-9])"
)
_FENCE_RE = re.compile(r"```(?:json|JSON)?\s*(.*?)```", re.DOTALL)
_JSON_MOVE_RE = re.compile(r'"move"\s*:\s*"([^"]{1,32})"')


@dataclass
class ParseResult:
    ok: bool
    move_uci: str | None = None
    san: str | None = None
    comment: str = ""
    chat: str = ""
    error: str | None = None
    error_kind: str | None = None  # empty | no_move | missing_move | bad_format | illegal
    extracted_via: str | None = None
    chat_truncated: bool = False
    extra_keys: list[str] = field(default_factory=list)
    suspicious_keys: list[str] = field(default_factory=list)
    raw_excerpt: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "move_uci": self.move_uci,
            "san": self.san,
            "comment": self.comment,
            "chat": self.chat,
            "chat_truncated": self.chat_truncated,
            "error": self.error,
            "error_kind": self.error_kind,
            "extracted_via": self.extracted_via,
            "extra_keys": list(self.extra_keys),
            "suspicious_keys": list(self.suspicious_keys),
        }


def clean_chat(text: Any, max_words: int = MAX_CHAT_WORDS) -> str:
    """Sanitize an optional table-talk message and enforce the word limit."""
    if not isinstance(text, str):
        return ""
    s = "".join(ch if (ch.isprintable() or ch in "\n\t") else " " for ch in text)
    s = re.sub(r"\s+", " ", s).strip()
    s = s.strip("\"'`").strip()
    if not s:
        return ""
    words = s.split(" ")
    if len(words) > max_words:
        s = " ".join(words[:max_words])
    if len(s) > 120:
        s = s[:119].rstrip() + "…"
    return s


def clean_comment(text: Any) -> str:
    """Sanitize a model-provided explanation for display/storage."""
    if not isinstance(text, str):
        return ""
    s = "".join(ch if (ch.isprintable() or ch in "\n\t") else " " for ch in text)
    s = re.sub(r"\s+", " ", s).strip()
    if len(s) > MAX_COMMENT_CHARS:
        s = s[: MAX_COMMENT_CHARS - 1].rstrip() + "…"
    return s


def _iter_json_dicts(text: str, limit: int = 40) -> list[dict[str, Any]]:
    decoder = json.JSONDecoder()
    out: list[dict[str, Any]] = []
    idx = 0
    tries = 0
    while tries < limit:
        idx = text.find("{", idx)
        if idx < 0:
            break
        tries += 1
        try:
            obj, end = decoder.raw_decode(text, idx)
            if isinstance(obj, dict):
                out.append(obj)
            idx = max(end, idx + 1)
        except (json.JSONDecodeError, ValueError):
            idx += 1
    return out


def _normalise_uci_candidate(candidate: str) -> str:
    s = candidate.strip().strip("`\"'.,;:()[]{}<> ")
    s = s.replace("=", "").replace("-", "").replace(" ", "").lower()
    return s


def _validate_candidate(board: chess.Board, candidate: str) -> tuple[chess.Move | None, str | None, str | None]:
    """Return (move, error_message, error_kind)."""
    raw = candidate.strip()
    if not raw:
        return None, "empty move", "bad_format"
    if len(raw) > 32:
        return None, "move string too long", "bad_format"
    norm = _normalise_uci_candidate(raw)
    move: chess.Move | None = None
    if re.fullmatch(r"[a-h][1-8][a-h][1-8][qrbn]?", norm):
        try:
            move = chess.Move.from_uci(norm)
        except ValueError:
            move = None
    if move is not None:
        if move in board.legal_moves:
            return move, None, None
        # Give a helpful error for a missing promotion suffix.
        piece = board.piece_at(move.from_square)
        if (
            move.promotion is None
            and piece is not None
            and piece.piece_type == chess.PAWN
            and chess.square_rank(move.to_square) in (0, 7)
            and any(
                m.from_square == move.from_square and m.to_square == move.to_square
                for m in board.legal_moves
            )
        ):
            return (
                None,
                f"illegal move {raw!r}: promotion piece required "
                f"(e.g. {chess.square_name(move.from_square)}{chess.square_name(move.to_square)}q)",
                "illegal",
            )
        return None, f"illegal move {raw!r}: not a legal move in the current position", "illegal"
    # Exact SAN notation fallback (Nf3, O-O, exd5, ...).  This never converts
    # one move into a different move; it only parses an alternate notation.
    try:
        san_move = board.parse_san(raw)
    except (ValueError, chess.InvalidMoveError, chess.IllegalMoveError, chess.AmbiguousMoveError):
        san_move = None
    if san_move is not None and san_move in board.legal_moves:
        return san_move, None, None
    return None, f"invalid move format {raw!r}: expected UCI like e2e4", "bad_format"


def parse_model_move(text: Any, board: chess.Board) -> ParseResult:
    """Parse an untrusted model response into a validated legal move."""
    if text is None:
        text = ""
    if not isinstance(text, str):
        text = str(text)
    if len(text) > MAX_MODEL_RESPONSE_CHARS:
        text = text[:MAX_MODEL_RESPONSE_CHARS]
    raw_excerpt = re.sub(r"\s+", " ", text).strip()[:240]
    stripped = text.strip()
    if not stripped:
        return ParseResult(False, error="empty response from model", error_kind="empty", raw_excerpt=raw_excerpt)

    candidate: str | None = None
    source: str | None = None
    comment = ""
    chat = ""
    chat_raw = ""
    extra_keys: list[str] = []
    suspicious: list[str] = []

    # 1. JSON object embedded anywhere in the response.
    dicts = _iter_json_dicts(stripped)
    chosen_dict: dict[str, Any] | None = None
    for obj in dicts:
        if any(k in obj for k in MOVE_KEYS):
            chosen_dict = obj
            break
    if chosen_dict is None and dicts:
        # A JSON object was returned but lacks a move field.
        chosen_dict = dicts[0]
    if chosen_dict is not None:
        keys = list(chosen_dict.keys())
        extra_keys = [str(k) for k in keys if k not in ALLOWED_JSON_KEYS]
        suspicious = [str(k) for k in keys if str(k).lower() in SUSPICIOUS_KEYS]
        for key in MOVE_KEYS:
            if key in chosen_dict:
                val = chosen_dict[key]
                if isinstance(val, str):
                    candidate = val
                    source = "json"
                else:
                    return ParseResult(
                        False,
                        error=f"JSON field {key!r} must be a string",
                        error_kind="bad_format",
                        extra_keys=extra_keys,
                        suspicious_keys=suspicious,
                        raw_excerpt=raw_excerpt,
                    )
                break
        for ck in ("comment", "explanation", "reasoning"):
            if isinstance(chosen_dict.get(ck), str):
                comment = clean_comment(chosen_dict[ck])
                break
        for ck in CHAT_KEYS:
            if isinstance(chosen_dict.get(ck), str):
                chat_raw = chosen_dict[ck]
                chat = clean_chat(chat_raw)
                break
        if candidate is None:
            return ParseResult(
                False,
                error="JSON response is missing the 'move' field",
                error_kind="missing_move",
                extra_keys=extra_keys,
                suspicious_keys=suspicious,
                raw_excerpt=raw_excerpt,
            )

    # 2. Fenced code block with JSON.
    if candidate is None:
        for match in _FENCE_RE.finditer(stripped):
            block = match.group(1).strip()
            try:
                obj = json.loads(block)
            except (json.JSONDecodeError, ValueError):
                continue
            if isinstance(obj, dict) and isinstance(obj.get("move"), str):
                candidate = obj["move"]
                source = "fenced_json"
                if not comment and isinstance(obj.get("comment"), str):
                    comment = clean_comment(obj["comment"])
                if not chat:
                    for ck in CHAT_KEYS:
                        if isinstance(obj.get(ck), str):
                            chat_raw = obj[ck]
                            chat = clean_chat(chat_raw)
                            break
                extra_keys = [str(k) for k in obj.keys() if k not in ALLOWED_JSON_KEYS]
                suspicious = [str(k) for k in obj.keys() if str(k).lower() in SUSPICIOUS_KEYS]
                break

    # 3. Loose "move": "..." fragment (broken JSON).
    if candidate is None:
        m = _JSON_MOVE_RE.search(stripped)
        if m:
            candidate = m.group(1)
            source = "json_fragment"

    # 4. Plain-text UCI token.
    if candidate is None:
        m = _UCI_RE.search(stripped)
        if m:
            candidate = m.group(1)
            source = "text_uci"

    # 5. Plain-text SAN token.
    if candidate is None:
        for m in _SAN_RE.finditer(stripped):
            candidate = m.group(1)
            source = "text_san"
            break

    if candidate is None:
        return ParseResult(
            False,
            error="could not find a move in the response",
            error_kind="no_move",
            extra_keys=extra_keys,
            suspicious_keys=suspicious,
            raw_excerpt=raw_excerpt,
        )

    move, err, err_kind = _validate_candidate(board, candidate)
    if move is None:
        return ParseResult(
            False,
            error=err,
            error_kind=err_kind,
            extracted_via=source,
            extra_keys=extra_keys,
            suspicious_keys=suspicious,
            raw_excerpt=raw_excerpt,
        )
    if not comment and source in ("text_uci", "text_san") and len(stripped) <= MAX_COMMENT_CHARS * 2:
        # Keep a short plain-text explanation when the model didn't use JSON.
        remainder = stripped.replace(candidate, " ").strip(" \n\t-:—")
        if remainder and not remainder.startswith("{"):
            comment = clean_comment(remainder)
    return ParseResult(
        True,
        move_uci=move.uci(),
        san=board.san(move),
        comment=comment,
        chat=chat,
        chat_truncated=bool(chat_raw and len(chat_raw.split()) > MAX_CHAT_WORDS),
        extracted_via=source,
        extra_keys=extra_keys,
        suspicious_keys=suspicious,
        raw_excerpt=raw_excerpt,
    )


def validate_human_move(
    board: chess.Board,
    move_text: str,
    promotion: str | None = None,
) -> tuple[chess.Move | None, str | None]:
    """Validate a human move from the UI (UCI, optional promotion piece)."""
    if not isinstance(move_text, str):
        return None, "move must be a string"
    norm = move_text.strip().lower().replace(" ", "").replace("-", "")
    if promotion:
        p = promotion.strip().lower()
        if p not in ("q", "r", "b", "n"):
            return None, "promotion must be one of q, r, b, n"
    if len(norm) > 5 or len(norm) < 4:
        return None, "invalid move"
    candidates = [norm]
    if promotion and len(norm) == 4:
        # Accept both "a7a8" + promotion="q" and a full UCI already carrying it.
        candidates.append(norm + promotion.strip().lower())
    for cand in candidates:
        try:
            move = chess.Move.from_uci(cand)
        except ValueError:
            continue
        if move in board.legal_moves:
            return move, None
    return None, f"illegal move: {move_text!r}"
