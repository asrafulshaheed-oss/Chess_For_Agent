"""Chess rules tests — the authoritative engine must be correct."""
from __future__ import annotations

import chess
import pytest

from chess_arena.engine import ChessEngine, STARTING_FEN, other_color


def play(engine: ChessEngine, *ucis: str):
    records = []
    for uci in ucis:
        res = engine.validate_move(uci)
        assert res.ok, f"{uci} should be legal: {res.error}"
        records.append(engine.apply_move(res.move))
    return records


def test_starting_position():
    e = ChessEngine()
    assert e.fen() == STARTING_FEN
    assert e.turn() == "white"
    assert len(e.legal_moves_uci()) == 20
    assert "e2e4" in e.legal_moves_uci()
    assert "e7e5" not in e.legal_moves_uci()
    assert not e.outcome().over


def test_normal_legal_and_illegal_moves():
    e = ChessEngine()
    ok = e.validate_move("e2e4")
    assert ok.ok and ok.move.uci() == "e2e4"
    bad = e.validate_move("e2e5")
    assert not bad.ok and bad.error_kind == "illegal"
    # Board unchanged by validation.
    assert e.fen() == STARTING_FEN
    # Wrong side.
    wrong = e.validate_move("e7e5", side="black")
    assert not wrong.ok and wrong.error_kind == "illegal"
    assert "white's turn" in wrong.error
    # Bad format.
    assert not e.validate_move("hello").ok
    assert not e.validate_move("").ok
    assert e.fen() == STARTING_FEN


def test_san_and_promotion_suffix_normalisation():
    e = ChessEngine()
    res = e.validate_move("Nf3")
    assert res.ok and res.move.uci() == "g1f3"
    promo = ChessEngine("8/P7/8/8/8/8/7k/K7 w - - 0 1")
    res = promo.validate_move("a7a8=Q")
    assert res.ok and res.move.uci() == "a7a8q"


def test_check_and_checkmate_fools_mate():
    e = ChessEngine()
    play(e, "f2f3", "e7e5", "g2g4")
    assert not e.in_check()
    res = e.validate_move("d8h4")
    assert res.ok
    rec = e.apply_move(res.move)
    assert rec.is_checkmate and rec.is_check
    outcome = e.outcome()
    assert outcome.over and outcome.winner == "black" and outcome.reason == "checkmate"


def test_stalemate_is_draw_not_win():
    e = ChessEngine("7k/5Q2/6K1/8/8/8/8/8 b - - 0 1")
    outcome = e.outcome()
    assert outcome.over
    assert outcome.winner is None
    assert outcome.reason == "stalemate"
    assert outcome.is_draw
    assert e.legal_moves_uci() == []


def test_castling_both_sides():
    fen = "r3k2r/pppppppp/8/8/8/8/PPPPPPPP/R3K2R w KQkq - 0 1"
    e = ChessEngine(fen)
    assert "e1g1" in e.legal_moves_uci()
    assert "e1c1" in e.legal_moves_uci()
    # White kingside.
    res = e.validate_move("e1g1")
    assert res.ok
    e.apply_move(res.move)
    assert e.board.piece_at(chess.G1).symbol() == "K"
    assert e.board.piece_at(chess.F1).symbol() == "R"
    assert e.board.piece_at(chess.E1) is None
    assert not e.board.has_kingside_castling_rights(chess.WHITE)
    assert not e.board.has_queenside_castling_rights(chess.WHITE)

    # Black kingside and queenside from fresh position.
    e2 = ChessEngine(fen)
    play(e2, "a2a3", "e8g8")
    assert e2.board.piece_at(chess.G8).symbol() == "k"
    assert e2.board.piece_at(chess.F8).symbol() == "r"
    e3 = ChessEngine(fen)
    play(e3, "a2a3", "e8c8")
    assert e3.board.piece_at(chess.C8).symbol() == "k"
    assert e3.board.piece_at(chess.D8).symbol() == "r"


def test_castling_illegal_through_check_or_rights_missing():
    e = ChessEngine("r3k2r/pppppppp/8/8/8/8/PPPPPPPP/R3K2R w KQkq - 0 1")
    # Move king and back loses castling rights.
    play(e, "e2e4", "a7a6", "e1e2", "a6a5", "e2e1", "a5a4")
    assert "e1g1" not in e.legal_moves_uci()
    # Through check.
    e2 = ChessEngine("4k3/8/8/8/8/8/8/4K2r w K - 0 1")
    # Black rook h1 attacks e1 along rank 1 -> in check, cannot castle.
    assert e2.in_check()
    assert "e1g1" not in e2.legal_moves_uci()


def test_en_passant():
    fen = "rnbqkbnr/ppp1pppp/8/3pP3/8/8/PPPP1PPP/RNBQKBNR w KQkq d6 0 3"
    e = ChessEngine(fen)
    assert "e5d6" in e.legal_moves_uci()
    res = e.validate_move("e5d6")
    assert res.ok
    rec = e.apply_move(res.move)
    assert rec.captured == "p"
    assert rec.captured_color == "black"
    assert e.board.piece_at(chess.D5) is None
    assert e.board.piece_at(chess.D6).symbol() == "P"
    ledger = e.capture_ledger([rec])
    assert ledger["white"] == ["p"] and ledger["white_count"] == 1


def test_en_passant_expires_after_one_move():
    fen = "rnbqkbnr/ppp1pppp/8/3pP3/8/8/PPPP1PPP/RNBQKBNR w KQkq d6 0 3"
    e = ChessEngine(fen)
    play(e, "a2a3", "a7a6")
    assert "e5d6" not in e.legal_moves_uci()


@pytest.mark.parametrize(
    "suffix,piece_type",
    [("q", chess.QUEEN), ("r", chess.ROOK), ("b", chess.BISHOP), ("n", chess.KNIGHT)],
)
def test_all_four_promotions(suffix, piece_type):
    e = ChessEngine("8/P7/8/8/8/8/7k/K7 w - - 0 1")
    uci = "a7a8" + suffix
    assert uci in e.legal_moves_uci()
    res = e.validate_move(uci)
    assert res.ok
    e.apply_move(res.move)
    piece = e.board.piece_at(chess.A8)
    assert piece is not None and piece.piece_type == piece_type and piece.color == chess.WHITE


def test_missing_promotion_suffix_is_rejected():
    e = ChessEngine("8/P7/8/8/8/8/7k/K7 w - - 0 1")
    res = e.validate_move("a7a8")
    assert not res.ok
    assert res.error_kind == "illegal"
    assert "promotion" in res.error.lower()
    assert e.fen() == "8/P7/8/8/8/8/7k/K7 w - - 0 1"


def test_threefold_repetition_claim():
    e = ChessEngine()
    cycle = ["g1f3", "g8f6", "f3g1", "f6g8"]
    play(e, *cycle)
    assert not e.outcome().over
    play(e, *cycle)
    outcome = e.outcome()
    assert outcome.over and outcome.winner is None
    assert outcome.reason == "threefold_repetition"


def test_fivefold_repetition_automatic():
    e = ChessEngine()
    cycle = ["g1f3", "g8f6", "f3g1", "f6g8"]
    play(e, *(cycle * 4))
    outcome = e.outcome()
    assert outcome.over and outcome.winner is None
    assert outcome.reason == "fivefold_repetition"


def test_fifty_move_rule():
    fen = "8/8/4k3/8/8/8/8/R3K3 w Q - 100 80"
    e = ChessEngine(fen)
    assert e.board.is_fifty_moves()
    outcome = e.outcome()
    assert outcome.over and outcome.winner is None
    assert outcome.reason == "fifty_moves"


def test_seventyfive_move_rule():
    fen = "8/8/4k3/8/8/8/8/R3K3 w Q - 150 130"
    e = ChessEngine(fen)
    assert e.board.is_seventyfive_moves()
    outcome = e.outcome()
    assert outcome.over and outcome.winner is None
    assert outcome.reason == "seventyfive_moves"


def test_insufficient_material():
    for fen in (
        "8/8/4k3/8/8/4K3/8/8 w - - 0 1",  # K vs K
        "8/8/4k3/8/8/4K3/8/5N2 w - - 0 1",  # K+N vs K
        "8/8/4k3/8/8/4K3/8/5B2 w - - 0 1",  # K+B vs K
    ):
        e = ChessEngine(fen)
        outcome = e.outcome()
        assert outcome.over and outcome.winner is None
        assert outcome.reason == "insufficient_material"


def test_fen_import_export_roundtrip():
    e = ChessEngine()
    play(e, "e2e4", "c7c5", "g1f3")
    fen = e.fen()
    e2 = ChessEngine(fen)
    assert e2.fen() == fen
    assert e2.turn() == "black"
    assert e2.legal_moves_uci() == e.legal_moves_uci()


def test_pgn_export():
    e = ChessEngine()
    records = play(e, "f2f3", "e7e5", "g2g4", "d8h4")
    pgn = e.export_pgn(records, white="Alice", black="Bob")
    assert '[White "Alice"]' in pgn
    assert '[Black "Bob"]' in pgn
    assert '[Result "0-1"]' in pgn
    assert "1. f3 e5 2. g4 Qh4#" in pgn


def test_capture_ledger_and_rebuild():
    e = ChessEngine()
    records = play(e, "e2e4", "d7d5", "e4d5", "d8d5", "b1c3", "d5a5")
    ledger = e.capture_ledger(records)
    assert ledger["white"] == ["p"]
    assert ledger["black"] == ["P"]
    assert ledger["white_count"] == 1 and ledger["black_count"] == 1
    rebuilt = ChessEngine()
    rebuilt.rebuild_from_records(records)
    assert rebuilt.fen() == e.fen()


def test_other_color():
    assert other_color("white") == "black"
    assert other_color("black") == "white"
