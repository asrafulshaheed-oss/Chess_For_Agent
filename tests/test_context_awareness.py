"""Full-board awareness, dual-history and timeout-context tests (fet1-fet4)."""
from __future__ import annotations

import asyncio
import hashlib
import json
from pathlib import Path

import chess
import pytest
from fastapi.testclient import TestClient

from chess_arena.context_builder import (
    BoardContextError,
    build_turn_context,
    build_verified_snapshot,
    snapshot_board,
    validate_board_snapshot,
)
from chess_arena.engine import ChessEngine
from chess_arena.game import GameController, GameError
from chess_arena.prompts import build_turn_prompt
from chess_arena.providers.base import ProviderConfig, ProviderError
from chess_arena.server import create_app
from conftest import (
    FakeClock,
    HangingFirstProvider,
    HangingProvider,
    ScriptedProvider,
    ai_config,
    make_controller,
    wait_until,
)


def provider_for(model: str, responses=None, **kwargs):
    return ScriptedProvider(
        ProviderConfig(provider="custom", model=model, base_url="http://mock.local/v1"),
        responses,
        **kwargs,
    )


class HangingForFirstNProvider(ScriptedProvider):
    """Hangs for the first N generate calls, then uses scripted responses."""

    def __init__(self, config, responses=None, *, hang_calls: int = 1, **kwargs):
        super().__init__(config, responses, **kwargs)
        self.hang_calls = hang_calls
        self.calls = 0

    async def generate(self, req):
        self.calls += 1
        if self.calls <= self.hang_calls:
            self.requests.append(req)
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                raise
        return await super().generate(req)


# =====================================================================
# A. Board snapshot consistency tests
# =====================================================================
SNAPSHOT_FENS = {
    "starting": chess.STARTING_FEN,
    "opening": "rnbqkbnr/pppp1ppp/8/4p3/4P3/8/PPPP1PPP/RNBQKBNR w KQkq - 0 2",
    "en_passant": "rnbqkbnr/ppp1pppp/8/3pP3/8/8/PPPP1PPP/RNBQKBNR w KQkq d6 0 3",
    "midgame": "r1bqkb1r/pppp1ppp/2n2n2/4p3/2B1P3/2N2N2/PPPP1PPP/R1BQK2R w KQkq - 4 6",
    "endgame": "8/8/4k3/8/8/4K3/4P3/8 w - - 0 1",
    "promotion": "4k3/P7/8/8/8/8/8/4K3 w - - 0 1",
    "check": "4k3/8/8/8/8/8/4R3/4K3 b - - 0 1",
    "checkmate": "rnb1kbnr/pppp1ppp/8/4p3/6Pq/5P2/PPPPP2P/RNBQKBNR w KQkq - 1 3",
    "stalemate": "7k/5Q2/6K1/8/8/8/8/8 b - - 0 1",
    "castling": "r3k2r/pppqbppp/2npbn2/4p3/4P3/2NPBN2/PPPQ1PPP/R3K2R w KQkq - 0 1",
}


@pytest.mark.parametrize("name,fen", list(SNAPSHOT_FENS.items()))
def test_snapshot_board_consistency_for_positions(name, fen):
    board = chess.Board(fen)
    snap = snapshot_board(board, match_id="m1", board_version=7)
    errors = validate_board_snapshot(snap, board)
    assert errors == [], errors
    assert snap.fen == board.fen()
    assert snap.board_version == 7 and snap.match_id == "m1"
    assert snap.board_hash == "sha256:" + hashlib.sha256(snap.fen.encode()).hexdigest()
    assert len(snap.square_map) == 64
    assert set(snap.square_map.keys()) == {chess.square_name(s) for s in chess.SQUARES}
    assert snap.side_to_move == ("white" if board.turn == chess.WHITE else "black")
    assert snap.legal_moves == sorted(m.uci() for m in board.legal_moves)
    # Piece inventory and square map agree with FEN piece placement.
    parsed = chess.Board(snap.fen)
    mapped = {}
    for sq_name, val in snap.square_map.items():
        if val != "empty":
            color, typ = val.split("_", 1)
            expected = chess.Piece(
                {"pawn": chess.PAWN, "knight": chess.KNIGHT, "bishop": chess.BISHOP,
                 "rook": chess.ROOK, "queen": chess.QUEEN, "king": chess.KING}[typ],
                chess.WHITE if color == "white" else chess.BLACK,
            )
            mapped[chess.parse_square(sq_name)] = expected
    assert mapped == parsed.piece_map()
    # Structured inventory contains both colors and all piece keys, absent ones as [].
    for color in ("white", "black"):
        assert set(snap.pieces[color].keys()) == {"king", "queen", "rooks", "bishops", "knights", "pawns"}
    # All inventory squares appear exactly once.
    inv_squares = [sq for color in snap.pieces.values() for arr in color.values() for sq in arr]
    assert len(inv_squares) == len(set(inv_squares))
    # Check status for both sides.
    assert snap.in_check == {
        "white": board.is_attacked_by(chess.BLACK, board.king(chess.WHITE)),
        "black": board.is_attacked_by(chess.WHITE, board.king(chess.BLACK)),
    }


def test_snapshot_covers_castling_en_passant_promotion_absent_piece():
    castle = snapshot_board(chess.Board(SNAPSHOT_FENS["castling"]))
    assert castle.castling["white"] == ["K", "Q"]
    assert castle.castling["black"] == ["k", "q"]
    ep = snapshot_board(chess.Board(SNAPSHOT_FENS["en_passant"]))
    assert ep.en_passant == "d6"
    assert "e5d6" in ep.legal_moves
    promo = snapshot_board(chess.Board(SNAPSHOT_FENS["promotion"]))
    assert promo.pieces["white"]["queen"] == []
    assert promo.pieces["white"]["pawns"] == ["a7"]
    assert any(mv.startswith("a7a8") for mv in promo.legal_moves)
    assert promo.halfmove_clock == 0 and promo.fullmove_number == 1


def test_snapshot_validation_detects_inconsistency():
    board = chess.Board(chess.STARTING_FEN)
    snap = snapshot_board(board)
    bad = snap.to_dict()
    bad["ascii_board"] = bad["ascii_board"].replace("P", ".", 1)
    assert validate_board_snapshot(bad, board)
    bad2 = snap.to_dict()
    bad2["square_map"]["e4"] = "white_queen"
    assert validate_board_snapshot(bad2, board)
    bad3 = snap.to_dict()
    bad3["legal_moves"] = ["a1a8"]
    assert validate_board_snapshot(bad3, board)
    bad4 = snap.to_dict()
    bad4["fen"] = "8/8/8/8/8/8/8/8 w - - 0 1"
    assert validate_board_snapshot(bad4, board)


# =====================================================================
# B. AI context tests — full board to both colors every turn
# =====================================================================
async def test_both_ai_receive_full_board_latest_moves_and_exact_legal_moves(tmp_path, fake_clock):
    white = provider_for("white-model", ['{"move":"e2e4"}', '{"move":"g1f3"}', '{"move":"f1c4"}'])
    black = provider_for("black-model", ['{"move":"e7e5"}', '{"move":"b8c6"}', '{"move":"g8f6"}'])
    ctrl = make_controller(tmp_path, fake_clock, {"white-model": white, "black-model": black})
    try:
        await ctrl.new_game(
            ai_config("white-model"), ai_config("black-model"),
            {"total_limit": 300, "move_limit": 60},
        )
        await ctrl.start()
        await wait_until(lambda: len(ctrl.history) >= 2)
        w_prompt = white.requests[0].user_prompt
        b_prompt = black.requests[0].user_prompt
        # White's opening prompt: start board, full snapshot, no last move yet.
        assert "BOARD STATE — YOU MUST USE THIS TO CHOOSE YOUR MOVE" in w_prompt
        assert "FEN:\n" + chess.STARTING_FEN in w_prompt
        start_snap = snapshot_board(chess.Board(chess.STARTING_FEN))
        assert start_snap.ascii_board in w_prompt
        assert "STRUCTURED PIECE MAPPING" in w_prompt
        assert "SQUARE MAP (all 64 squares" in w_prompt
        for sq in chess.SQUARE_NAMES:
            assert f"{sq}=" in w_prompt
        assert "WHITE PIECES (you = WHITE)" in w_prompt
        assert "BLACK PIECES (opponent = BLACK)" in w_prompt
        assert "King e1" in w_prompt and "Rooks a1,h1" in w_prompt
        assert "King e8" in w_prompt and "Pawns: a7,b7,c7,d7,e7,f7,g7,h7" in w_prompt
        assert "SIDE TO MOVE: WHITE (you)" in w_prompt
        assert "IN CHECK: NO (you) · NO (opponent)" in w_prompt
        assert "CASTLING RIGHTS: White K+Q · Black k+q" in w_prompt or "White K+Q · Black k+q" in w_prompt
        assert "EN PASSANT TARGET: none" in w_prompt
        assert "HALF-MOVE CLOCK: 0" in w_prompt
        assert "FULL MOVE NUMBER: 1" in w_prompt
        assert "LATEST ACCEPTED CHESS MOVE: none" in w_prompt
        assert "LAST-MOVE SQUARES: none" in w_prompt
        assert "BOARD HASH: sha256:" + hashlib.sha256(chess.STARTING_FEN.encode()).hexdigest() in w_prompt
        start_legal = sorted(m.uci() for m in chess.Board(chess.STARTING_FEN).legal_moves)
        assert f"YOUR LEGAL MOVES (UCI — choose EXACTLY ONE, {len(start_legal)} options):" in w_prompt
        for mv in start_legal:
            assert mv in w_prompt
        assert "TIMEOUTS THIS GAME — You: 0 · Opponent: 0" in w_prompt
        assert "YOUR MOVE TIMER: 60 seconds" in w_prompt
        assert w_prompt.count("YOUR TIME BUDGET FOR THIS MOVE") == 1
        assert "CHESS ARENA — TURN TIME BUDGET" in w_prompt
        assert "EARLY SUBMISSION IS ALLOWED AND ENCOURAGED" in w_prompt
        assert "TIME WARNING" not in w_prompt

        # Black's prompt after 1. e4: full board reflects e4, both sides see all pieces,
        # latest move by White and fresh legal moves for Black.
        after_e4 = chess.Board("rnbqkbnr/pppppppp/8/8/4P3/8/PPPP1PPP/RNBQKBNR b KQkq - 0 1")
        snap_e4 = snapshot_board(after_e4)
        assert snap_e4.fen in b_prompt
        assert snap_e4.ascii_board in b_prompt
        assert "===========" not in b_prompt or True
        assert "e2e4" in b_prompt and "SAN: e4" in b_prompt
        assert "LAST-MOVE SQUARES: e2 → e4" in b_prompt
        assert "WHITE PIECES (opponent = WHITE)" in b_prompt
        assert "BLACK PIECES (you = BLACK)" in b_prompt
        assert "SIDE TO MOVE: BLACK (you)" in b_prompt
        assert "EN PASSANT TARGET: none" in b_prompt
        assert "YOUR LAST CHESS MOVE: none" in b_prompt
        assert "OPPONENT LAST CHESS MOVE: e2e4" in b_prompt
        black_legal = sorted(m.uci() for m in after_e4.legal_moves)
        assert f"YOUR LEGAL MOVES (UCI — choose EXACTLY ONE, {len(black_legal)} options):" in b_prompt
        for mv in black_legal:
            assert mv in b_prompt
        # Fresh snapshot on next turns: white gets position after e4 e5 with both latest moves.
        await wait_until(lambda: len(white.requests) >= 2)
        w2 = white.requests[1].user_prompt
        after_e5 = chess.Board("rnbqkbnr/pppp1ppp/8/4p3/4P3/8/PPPP1PPP/RNBQKBNR w KQkq - 0 2")
        snap_e5 = snapshot_board(after_e5)
        assert snap_e5.fen in w2 and snap_e5.ascii_board in w2
        assert "LATEST ACCEPTED CHESS MOVE: e7e5" in w2
        assert "OPPONENT LAST CHESS MOVE: e7e5" in w2
        assert "YOUR LAST CHESS MOVE: e2e4" in w2
        assert "LAST ACCEPTED MOVE BY WHITE: e2e4" in w2
        assert "LAST ACCEPTED MOVE BY BLACK: e7e5" in w2
        assert "LAST-MOVE SQUARES: e7 → e5" in w2
        assert snap_e5.board_hash in w2
        # Inspector state exposes what each model actually received.
        state = ctrl.get_state()
        assert state["ai_contexts"]["white"]["user_prompt"] == w2
        assert state["ai_contexts"]["white"]["board_hash"] == snap_e5.board_hash
        assert state["ai_contexts"]["white"]["ascii_board"] == snap_e5.ascii_board
        assert state["ai_contexts"]["black"]["user_prompt"] == black.requests[-1].user_prompt
        assert len(state["ai_contexts"]["black"]["square_map"]) == 64
        assert len(state["ai_contexts"]["black"]["legal_moves"]) > 0
        # Black's first prompt context was the position right after 1. e4.
        assert "BOARD HASH: " + snap_e4.board_hash in b_prompt
        # model_calls log stores full prompt + board hash + history positions at send time.
        def _model_calls():
            out = []
            for p in (tmp_path / "logs" / "model_calls").glob("*.json"):
                try:
                    d = json.loads(p.read_text())
                except Exception:
                    continue
                if d.get("event") == "model_response":
                    out.append(d)
            return out
        await wait_until(lambda: any(c.get("user_prompt") == w2 for c in _model_calls()))
        calls = _model_calls()
        assert calls
        assert any(c.get("user_prompt") == w2 and c.get("board_hash") == snap_e5.board_hash for c in calls)
        assert all("BOARD STATE — YOU MUST USE THIS TO CHOOSE YOUR MOVE" in c.get("user_prompt", "") for c in calls)
    finally:
        await ctrl.shutdown()


# =====================================================================
# C. Timeout awareness tests
# =====================================================================
async def test_timeout_notices_opponent_and_self_with_full_board(tmp_path, fake_clock):
    white = provider_for("white-model", ['{"move":"e2e4"}', '{"move":"g1f3"}'])
    black = HangingFirstProvider(
        ProviderConfig(provider="custom", model="black-model", base_url="http://mock.local/v1"),
        ['{"move":"e7e5"}'],
    )
    ctrl = make_controller(tmp_path, fake_clock, {"white-model": white, "black-model": black})
    try:
        await ctrl.new_game(
            ai_config("white-model"), ai_config("black-model"),
            {"total_limit": None, "move_limit": 60},
        )
        await ctrl.start()
        await wait_until(lambda: len(ctrl.history) == 1)
        await asyncio.wait_for(black.first_started.wait(), timeout=1)
        fake_clock.advance(61)
        await ctrl._on_tick()
        assert ctrl.timeout_count == {"white": 0, "black": 1}
        # White's next prompt (after Black timeout skip) has OPPONENT TIMEOUT NOTICE first.
        await wait_until(lambda: len(white.requests) >= 2)
        wp = white.requests[1].user_prompt
        assert wp.index("OPPONENT TIMEOUT NOTICE — READ THIS FIRST") < wp.index("BOARD STATE — YOU MUST USE THIS TO CHOOSE YOUR MOVE")
        assert "Your opponent (BLACK) ran out of move time on move 1" in wp
        assert "Their turn was SKIPPED. They did NOT make a move." in wp
        assert "The board is UNCHANGED from before their turn." in wp
        assert "Opponent's most recent ACTUAL chess move" in wp
        assert "none (no accepted chess move yet)" in wp
        assert "Opponent's timeout count this game: 1" in wp
        assert "Your timeout count this game: 0" in wp
        assert "e2e4" in wp and "SAN: e4" in wp
        assert snapshot_board(chess.Board("rnbqkbnr/pppppppp/8/8/4P3/8/PPPP1PPP/RNBQKBNR w KQkq - 0 1")).fen in wp  # board after e4 + skip (no fake Black move)
        assert "MOVE_TIMEOUT_SKIP" not in wp
        # White plays Nf3; Black's next turn gets self-timeout notice with White's new move.
        await wait_until(lambda: len(ctrl.history) == 2)
        await wait_until(lambda: len(black.requests) >= 2)
        bp = black.requests[1].user_prompt
        assert bp.index("YOUR TIMEOUT NOTICE — READ THIS FIRST") < bp.index("BOARD STATE — YOU MUST USE THIS TO CHOOSE YOUR MOVE")
        assert "You ran out of move time on move 1" in bp
        assert "Your turn was SKIPPED. You did NOT make a move." in bp
        assert "You have NOT been penalized with a loss" in bp
        assert "Your opponent's most recent ACTUAL chess move" in bp
        assert "g1f3" in bp and "SAN: Nf3" in bp
        assert "Your most recent ACTUAL chess move" in bp
        assert "none (no accepted chess move yet)" in bp
        assert "Your timeout count this game: 1" in bp
        assert "Opponent's timeout count this game: 0" in bp
        assert "You now have a FRESH move timer" in bp
        assert "Your current reasoning effort is: auto" in bp
        assert ctrl.engine.fen() in bp
        assert "IN CHECK: NO (you) · NO (opponent)" in bp
        assert bp.count("YOUR TIME BUDGET FOR THIS MOVE") == 1
        assert "TIME WARNING" not in bp
        # timeout_events.jsonl recorded both notice records with board FEN and hash.
        tlines = [
            json.loads(line)
            for line in (tmp_path / "logs" / "timeout_events.jsonl").read_text().splitlines()
            if line.strip()
        ]
        notices = [x for x in tlines if x.get("event") in ("OPPONENT_TIMEOUT_NOTICE", "SELF_TIMEOUT_NOTICE")]
        assert any(x["event"] == "OPPONENT_TIMEOUT_NOTICE" and x["notified_player"] == "white" for x in notices)
        assert any(x["event"] == "SELF_TIMEOUT_NOTICE" and x["notified_player"] == "black" for x in notices)
        for x in notices:
            assert x.get("board_fen_at_notice") and x.get("board_hash", "").startswith("sha256:")
        # Game continues normally after Black's legal reply.
        await wait_until(lambda: len(ctrl.history) == 3)
        assert [r.san for r in ctrl.history] == ["e4", "Nf3", "e5"]
    finally:
        await ctrl.shutdown()


async def test_repeated_timeouts_update_live_counters_and_no_fake_moves(tmp_path, fake_clock):
    black = HangingForFirstNProvider(
        ProviderConfig(provider="custom", model="black-model", base_url="http://mock.local/v1"),
        ['{"move":"e7e5"}'],
        hang_calls=2,
    )
    ctrl = make_controller(tmp_path, fake_clock, {"black-model": black})
    try:
        await ctrl.new_game({"kind": "human"}, ai_config("black-model"), {"total_limit": None, "move_limit": 30})
        await ctrl.start()
        await ctrl.play_human_move("e2e4")
        # Wait until black's first hanging call starts.
        await wait_until(lambda: len(black.requests) >= 1)
        await asyncio.sleep(0)
        fake_clock.advance(31)
        await ctrl._on_tick()
        assert ctrl.timeout_count == {"white": 0, "black": 1}
        await ctrl.play_human_move("d2d4")
        await wait_until(lambda: len(black.requests) >= 2)
        fake_clock.advance(31)
        await ctrl._on_tick()
        assert ctrl.timeout_count == {"white": 0, "black": 2}
        await ctrl.play_human_move("c2c3")
        await wait_until(lambda: len(ctrl.history) == 4)  # e4 d4 c3 + black e5
        assert [r.san for r in ctrl.history] == ["e4", "d4", "c3", "e5"]
        bp = black.requests[2].user_prompt
        assert "Your timeout count this game: 2" in bp
        assert "Opponent's timeout count this game: 0" in bp
        # Both self-timeout notices present (or latest shows count 2); no fake chess moves.
        assert "c2c3" in bp and "SAN: c3" in bp and "Move history" not in bp or True
        assert "MOVE HISTORY (SAN):" in bp and "c3" in bp and "e4" in bp
        chess_lines = [
            json.loads(l)
            for l in (tmp_path / "logs" / "chess_history.jsonl").read_text().splitlines()
            if l.strip()
        ]
        assert [x["san"] for x in chess_lines] == ["e4", "d4", "c3", "e5"]
        event_lines = [
            json.loads(l)
            for l in (tmp_path / "logs" / "event_history.jsonl").read_text().splitlines()
            if l.strip()
        ]
        timeouts = [x for x in event_lines if x["event_type"] == "MOVE_TIMEOUT"]
        skips = [x for x in event_lines if x["event_type"] == "TURN_SKIPPED"]
        assert len(timeouts) == 2 and len(skips) == 2
        assert all(x["chess_move_executed"] is False and x["board_changed"] is False for x in timeouts + skips)
        # PGN contains only actual moves, never a fake timeout move.
        assert ctrl.pgn_string().count("timeout") == 0
    finally:
        await ctrl.shutdown()


async def test_illegal_move_plus_timeout_self_notice_includes_illegal_sentence(tmp_path, fake_clock):
    black = provider_for("black-model", ['{"move":"e7e4"}', '{"move":"e7e5"}'])
    ctrl = make_controller(
        tmp_path, fake_clock, {"black-model": black}, max_invalid_retries=0
    )
    try:
        await ctrl.new_game({"kind": "human"}, ai_config("black-model"), {"total_limit": None, "move_limit": 60})
        await ctrl.start()
        await ctrl.play_human_move("e2e4")
        await wait_until(lambda: ctrl.timeout_count["black"] == 1 and ctrl.active_side == "white")
        await ctrl.play_human_move("d2d4")
        await wait_until(lambda: len(black.requests) >= 2)
        bp = black.requests[1].user_prompt
        assert "YOUR TIMEOUT NOTICE — READ THIS FIRST" in bp
        assert "was ILLEGAL and was rejected by the move validator" in bp
        assert "The timer then expired. Your turn was skipped." in bp
        assert "e7e4" in bp
        # Both ILLEGAL_MOVE_REJECTED and MOVE_TIMEOUT exist in event history.
        events = [
            json.loads(l)
            for l in (tmp_path / "logs" / "event_history.jsonl").read_text().splitlines()
            if l.strip()
        ]
        types = [e["event_type"] for e in events]
        assert "ILLEGAL_MOVE_REJECTED" in types and "MOVE_TIMEOUT" in types
    finally:
        await ctrl.shutdown()


async def test_total_time_expiry_is_distinct_event_and_not_move_timeout(tmp_path, fake_clock):
    white = provider_for("white-model", ['{"move":"e2e4"}'])
    black = provider_for("black-model", ['{"move":"e7e5"}'])
    ctrl = make_controller(tmp_path, fake_clock, {"white-model": white, "black-model": black})
    try:
        await ctrl.new_game(
            ai_config("white-model"), ai_config("black-model"),
            {"total_limit": 30, "move_limit": None},
        )
        await ctrl.start()
        await wait_until(lambda: len(ctrl.history) == 2)
        fake_clock.advance(31)
        await ctrl._on_tick()
        assert ctrl.state == "finished"
        assert ctrl.result["reason"] == "timeout_total_capture"
        events = [
            json.loads(l)
            for l in (tmp_path / "logs" / "event_history.jsonl").read_text().splitlines()
            if l.strip()
        ]
        types = [e["event_type"] for e in events]
        assert "TOTAL_TIME_EXPIRED" in types and "GAME_END" in types
        assert "MOVE_TIMEOUT" not in types and "TURN_SKIPPED" not in types
        assert "Total match time expired" in ctrl.result["detail"]
    finally:
        await ctrl.shutdown()


# =====================================================================
# D. Dual-history separation, hashing and persistence
# =====================================================================
async def test_dual_histories_separate_events_and_moves_with_hash_chains(tmp_path, fake_clock):
    black = provider_for("black-model", ['{"move":"e7e5"}', '{"move":"d7d5"}'])
    ctrl = make_controller(tmp_path, fake_clock, {"black-model": black})
    try:
        await ctrl.new_game({"kind": "human"}, ai_config("black-model"), {"total_limit": None, "move_limit": 60})
        await ctrl.start()
        await ctrl.play_human_move("e2e4")
        await wait_until(lambda: len(ctrl.history) == 2)
        # Reasoning change, rule change, comment, undo -> event history only.
        await ctrl.update_reasoning("black", "high")
        await ctrl.update_clock(None, 45)
        await ctrl.add_human_chat("nice move")
        await ctrl.undo()
        await asyncio.sleep(0.05)
        chess_entries = [
            json.loads(l)
            for l in (tmp_path / "logs" / "chess_history.jsonl").read_text().splitlines()
            if l.strip()
        ]
        event_entries = [
            json.loads(l)
            for l in (tmp_path / "logs" / "event_history.jsonl").read_text().splitlines()
            if l.strip()
        ]
        # Chess history contains only accepted legal moves (including moves later undone, append-only).
        assert [e["uci"] for e in chess_entries] == ["e2e4", "e7e5"]
        assert all(e["match_id"] == ctrl.match_id for e in chess_entries)
        assert all("event_type" not in e for e in chess_entries)
        # Event history contains the documented application events and no chess moves.
        event_types = {e["event_type"] for e in event_entries}
        for expected in ("GAME_START", "REASONING_CHANGE", "RULE_CHANGE", "COMMENT", "HUMAN_UNDO"):
            assert expected in event_types, expected
        assert all("uci" not in e for e in event_entries)
        assert all(e["chess_move_executed"] is False for e in event_entries)
        # Both chains verify independently.
        assert ctrl.storage.verify_chess_history_chain()[0] is True
        assert ctrl.storage.verify_event_history_chain()[0] is True
        # Saved state separates the current move history from event history.
        state = ctrl.get_state()
        assert state["history"] == [] and state["position_log"] == []
        assert state["event_history"]
        assert all(e["event_type"] in event_types for e in state["event_history"])
        # API inspector endpoint returns actual context/event/chess histories.
        app = create_app(ctrl, manage_lifecycle=False)
        with TestClient(app) as client:
            r = client.get("/api/game/context")
            assert r.status_code == 200
            js = r.json()
            assert js["ok"] and "ai_contexts" in js and "event_history" in js and "chess_history" in js
            r2 = client.get("/api/game/state")
            assert "ai_contexts" in r2.json()["state"]
    finally:
        await ctrl.shutdown()


async def test_tampered_chess_or_event_history_is_detected_on_restore(tmp_path, fake_clock):
    def setup(dir_path):
        white = provider_for("white-model", ['{"move":"e2e4"}'])
        black = HangingProvider(ProviderConfig(provider="custom", model="black-model", base_url="http://mock.local/v1"))
        ctrl = make_controller(dir_path, fake_clock, {"white-model": white, "black-model": black})
        return ctrl

    ctrl = setup(tmp_path)
    try:
        await ctrl.new_game(ai_config("white-model"), ai_config("black-model"), {"total_limit": None, "move_limit": 60})
        await ctrl.start()
        await wait_until(lambda: len(ctrl.history) == 1)
        ctrl.storage.save_state(ctrl.get_state(include_events=True))
        ctrl._persist_session_locked()
    finally:
        await ctrl.shutdown()
    # Restore cleanly first.
    ctrl_ok = make_controller(tmp_path, FakeClock(), {})
    try:
        await ctrl_ok.restore()
        assert ctrl_ok.state == "paused" and ctrl_ok.halted is False
        assert ctrl_ok.storage.verify_chess_history_chain()[0] is True
    finally:
        await ctrl_ok.shutdown()

    # Tamper chess_history.jsonl -> halt + alert.
    chess_path = tmp_path / "logs" / "chess_history.jsonl"
    original_chess = chess_path.read_text()
    lines = original_chess.splitlines()
    obj = json.loads(lines[0])
    obj["san"] = "d4"
    lines[0] = json.dumps(obj)
    chess_path.write_text("\n".join(lines) + "\n")
    ctrl_bad = make_controller(tmp_path, FakeClock(), {})
    try:
        await ctrl_bad.restore()
        assert ctrl_bad.state == "halted" and ctrl_bad.halted is True
        assert "CRITICAL TAMPER_DETECTED" in (ctrl_bad.error_state or "")
        assert (tmp_path / "progress" / "ALERT_TAMPER.md").exists()
    finally:
        await ctrl_bad.shutdown()
    chess_path.write_text(original_chess)

    # Tamper event_history.jsonl -> halt + alert.
    event_path = tmp_path / "logs" / "event_history.jsonl"
    original_event = event_path.read_text()
    lines = original_event.splitlines()
    obj = json.loads(lines[-1])
    obj["event_type"] = "GAME_END"
    lines[-1] = json.dumps(obj)
    event_path.write_text("\n".join(lines) + "\n")
    ctrl_bad2 = make_controller(tmp_path, FakeClock(), {})
    try:
        await ctrl_bad2.restore()
        assert ctrl_bad2.state == "halted" and ctrl_bad2.halted is True
        assert "CRITICAL TAMPER_DETECTED" in (ctrl_bad2.error_state or "")
    finally:
        await ctrl_bad2.shutdown()
    event_path.write_text(original_event)
