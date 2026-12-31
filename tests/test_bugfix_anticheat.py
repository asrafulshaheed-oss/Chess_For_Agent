"""Bugfix verification: move-timeout turn skipping, anti-cheat, reasoning changes.

Covers the A-E test matrices from Extra/bugs1.md and the checklists in
Extra/bug1.md using deterministic fake clocks and scripted providers.
"""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

import chess
import pytest
from fastapi.testclient import TestClient

from chess_arena.engine import ChessEngine, is_strict_uci
from chess_arena.game import GameController, GameError
from chess_arena.providers.base import ProviderConfig, ProviderError
from chess_arena.server import create_app
from chess_arena.storage import StorageManager
from conftest import (
    FakeClock,
    HangingFirstProvider,
    HangingProvider,
    ScriptedProvider,
    StubbornProvider,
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


async def _hang(_req):
    await asyncio.Event().wait()


def _timeout_events(ctrl: GameController):
    return [e for e in ctrl.events if e["type"] == "MOVE_TIMEOUT"]


def _audit_events(ctrl: GameController, kind: str):
    return [e for e in ctrl.events if e["type"] == kind]


def _pieces(fen: str) -> tuple[str, str]:
    """Placement + castling rights; skip flips side-to-move and clears e.p."""
    parts = fen.split()
    return parts[0], parts[2]


# =====================================================================
# A. Move-timeout tests
# =====================================================================
async def test_move_timeout_skips_turn_repeatedly_both_sides(tmp_path, fake_clock):
    white = HangingProvider(ProviderConfig(provider="custom", model="white-model", base_url="http://mock.local/v1"))
    black = HangingProvider(ProviderConfig(provider="custom", model="black-model", base_url="http://mock.local/v1"))
    ctrl = make_controller(tmp_path, fake_clock, {"white-model": white, "black-model": black})
    try:
        await ctrl.new_game(
            ai_config("white-model"), ai_config("black-model"),
            {"total_limit": None, "move_limit": 60},
        )
        await ctrl.start()
        await asyncio.wait_for(white.started.wait(), timeout=1)
        start_fen = ctrl.engine.fen()
        start_pieces = _pieces(start_fen)
        assert ctrl.active_side == "white"

        # White times out -> skipped, Black active.
        fake_clock.advance(61)
        await ctrl._on_tick()
        assert ctrl.state == "running" and ctrl.result is None
        assert ctrl.active_side == "black"
        assert ctrl.timeout_count == {"white": 1, "black": 0}
        assert _pieces(ctrl.engine.fen()) == start_pieces
        assert ctrl.engine.fen().split()[1] == "b"
        assert ctrl.engine.fen().split()[3] == "-"
        assert len(ctrl.history) == 0
        assert ctrl.clocks.remaining_move() == 60
        await asyncio.wait_for(black.started.wait(), timeout=1)

        # Black times out -> skipped, White active.
        fake_clock.advance(61)
        await ctrl._on_tick()
        assert ctrl.state == "running" and ctrl.result is None
        assert ctrl.active_side == "white"
        assert ctrl.timeout_count == {"white": 1, "black": 1}
        assert _pieces(ctrl.engine.fen()) == start_pieces
        assert ctrl.engine.fen().split()[1] == "w"
        assert len(ctrl.history) == 0
        assert ctrl.clocks.remaining_move() == 60

        # A second round for both sides repeats indefinitely.
        await wait_until(lambda: len(white.requests) >= 2)
        fake_clock.advance(61)
        await ctrl._on_tick()
        assert ctrl.active_side == "black"
        await wait_until(lambda: len(black.requests) >= 2)
        fake_clock.advance(61)
        await ctrl._on_tick()
        assert ctrl.active_side == "white"
        assert ctrl.timeout_count == {"white": 2, "black": 2}
        assert ctrl.state == "running" and ctrl.result is None
        assert len(ctrl.history) == 0
        assert _pieces(ctrl.engine.fen()) == start_pieces

        events = _timeout_events(ctrl)
        assert len(events) == 4
        for ev in events:
            data = ev["data"]
            for key in (
                "event", "player", "move_number", "move_time_limit_seconds",
                "elapsed_seconds", "timeout_count_for_player", "action_taken",
                "next_player", "next_player_fresh_move_time_seconds", "timestamp",
            ):
                assert key in data, key
            assert data["event"] == "MOVE_TIMEOUT"
            assert data["action_taken"] == "TURN_SKIPPED"
            assert data["move_time_limit_seconds"] == 60
            assert data["next_player_fresh_move_time_seconds"] == 60
            assert data["next_player"] != data["player"]
        skip_events = _audit_events(ctrl, "MOVE_TIMEOUT_SKIP")
        assert len(skip_events) == 4
        assert not any(e["type"] == "game_over" for e in ctrl.events)
        # No fake chess moves or PGN entries.
        assert ctrl.pgn_string().count("e4") == 0
        assert ctrl.position_log == [
            {"kind": "skip", "side": "white", "turn_id": "t2"},
            {"kind": "skip", "side": "black", "turn_id": "t3"},
            {"kind": "skip", "side": "white", "turn_id": "t4"},
            {"kind": "skip", "side": "black", "turn_id": "t5"},
        ]
        assert ctrl.verify_integrity() is True
    finally:
        await ctrl.shutdown()


async def test_human_and_ai_timeout_share_rule_and_fresh_next_turn(tmp_path, fake_clock):
    black = provider_for("black-model", ['{"move":"e7e5"}'])
    ctrl = make_controller(tmp_path, fake_clock, {"black-model": black})
    try:
        await ctrl.new_game({"kind": "human"}, ai_config("black-model"), {"total_limit": None, "move_limit": 30})
        await ctrl.start()
        fake_clock.advance(31)
        await ctrl._on_tick()
        assert ctrl.state == "running" and ctrl.result is None
        assert ctrl.active_side == "black"
        assert ctrl.timeout_count["white"] == 1
        assert ctrl.status_text.startswith("White ran out of move time — turn skipped.")
        await wait_until(lambda: len(ctrl.history) == 1)
        assert ctrl.history[0].san == "e5"
        assert ctrl.active_side == "white"
        assert ctrl.clocks.remaining_move() == 30  # fresh full timer for human
        # Human can now move normally.
        await ctrl.play_human_move("e2e4")
        assert [r.san for r in ctrl.history] == ["e5", "e4"]
        assert ctrl.active_side == "black"
        await wait_until(lambda: ctrl.ai_task is None or ctrl.ai_task.done())
    finally:
        await ctrl.shutdown()


async def test_timeout_prompt_notices_injected_for_both_ais(tmp_path, fake_clock):
    white = HangingProvider(ProviderConfig(provider="custom", model="white-model", base_url="http://mock.local/v1"))
    black = provider_for("black-model", ['{"move":"e7e5"}'])
    ctrl = make_controller(tmp_path, fake_clock, {"white-model": white, "black-model": black})
    try:
        await ctrl.new_game(
            ai_config("white-model"), ai_config("black-model"),
            {"total_limit": None, "move_limit": 60},
        )
        await ctrl.start()
        await asyncio.wait_for(white.started.wait(), timeout=1)
        fake_clock.advance(61)
        await ctrl._on_tick()
        # Black's next prompt gets the general notice after White's skip.
        await wait_until(lambda: len(black.requests) >= 1)
        black_prompt = black.requests[0].user_prompt
        assert (
            "NOTICE: White ran out of move time on move 1. White's turn was skipped.\n"
            "The board is unchanged. It is now Black's turn with a fresh 60s move timer.\n"
            "White will receive a fresh 60s move timer on their next turn."
        ) in black_prompt
        # Black moves; White's next prompt gets both the general and personal notice.
        await wait_until(lambda: len(white.requests) >= 2)
        white_prompt = white.requests[1].user_prompt
        assert (
            "NOTICE: White ran out of move time on move 1. White's turn was skipped."
        ) in white_prompt
        assert (
            "NOTICE: You ran out of move time on your last turn. Your turn was skipped.\n"
            "You now have a fresh 60s move timer. Please provide a legal move in UCI format."
        ) in white_prompt
        # Timeout notices are not fake AI comments.
        assert ctrl.chat == []
        assert not any(c["text"].startswith("NOTICE:") for c in ctrl.chat)
    finally:
        await ctrl.shutdown()


async def test_total_time_continues_through_skips_and_mode4_total_ending(tmp_path, fake_clock):
    white = HangingProvider(ProviderConfig(provider="custom", model="white-model", base_url="http://mock.local/v1"))
    black = HangingProvider(ProviderConfig(provider="custom", model="black-model", base_url="http://mock.local/v1"))
    ctrl = make_controller(tmp_path, fake_clock, {"white-model": white, "black-model": black})
    try:
        await ctrl.new_game(
            ai_config("white-model"), ai_config("black-model"),
            {"total_limit": 240, "move_limit": 60},
        )
        await ctrl.start()
        await asyncio.wait_for(white.started.wait(), timeout=1)
        fake_clock.advance(61)
        await ctrl._on_tick()
        assert ctrl.active_side == "black" and ctrl.state == "running"
        assert ctrl.clocks.remaining_total() == pytest.approx(179.0)
        await asyncio.wait_for(black.started.wait(), timeout=1)
        fake_clock.advance(61)
        await ctrl._on_tick()
        assert ctrl.active_side == "white" and ctrl.state == "running"
        assert ctrl.clocks.remaining_total() == pytest.approx(118.0)
        assert ctrl.timeout_count == {"white": 1, "black": 1}
        # Total clock expires during the next (third) skip window; distinct handler.
        fake_clock.advance(120)
        await ctrl._on_tick()
        assert ctrl.state == "finished"
        assert ctrl.result["reason"] == "timeout_total_capture"
        assert ctrl.result["winner"] is None  # equal captures (0-0) => draw
        assert ctrl.timeout_count == {"white": 1, "black": 1}  # expired turn not double-skipped
        total_events = [e for e in ctrl.events if e["type"] == "timeout" and e["data"].get("channel") == "total"]
        assert total_events
        assert _audit_events(ctrl, "MOVE_TIMEOUT_SKIP")[0]["data"]["action_taken"] == "TURN_SKIPPED"
    finally:
        await ctrl.shutdown()


async def test_mode3_total_timeout_still_uses_capture_tiebreak(tmp_path, fake_clock):
    white = provider_for("white-model", ['{"move":"e2e4"}', '{"move":"d1h5"}', '{"move":"h5e5"}'])
    black = provider_for("black-model", ['{"move":"d7d5"}'])  # loses pawn? no capture; setup simpler
    ctrl = make_controller(tmp_path, fake_clock, {"white-model": white, "black-model": black})
    try:
        await ctrl.new_game(
            ai_config("white-model"), ai_config("black-model"),
            {"total_limit": 120, "move_limit": None},
        )
        await ctrl.start()
        await wait_until(lambda: len(ctrl.history) >= 2)
        # White captured nothing; total expires -> draw by equal captures.
        fake_clock.advance(121)
        await ctrl._on_tick()
        assert ctrl.state == "finished"
        assert ctrl.result["reason"] == "timeout_total_capture"
        assert ctrl.result["winner"] is None
        # Mode 3 (no move limit) never triggers move-time skips.
        assert ctrl.timeout_count == {"white": 0, "black": 0}
    finally:
        await ctrl.shutdown()


async def test_unlimited_move_time_never_skips(tmp_path, fake_clock):
    black = provider_for("black-model", ['{"move":"e7e5"}'])
    ctrl = make_controller(tmp_path, fake_clock, {"black-model": black})
    try:
        await ctrl.new_game({"kind": "human"}, ai_config("black-model"), {"total_limit": None, "move_limit": None})
        await ctrl.start()
        fake_clock.advance(100000)
        await ctrl._on_tick()
        assert ctrl.state == "running" and ctrl.active_side == "white"
        assert ctrl.timeout_count == {"white": 0, "black": 0}
        assert _timeout_events(ctrl) == []
    finally:
        await ctrl.shutdown()


async def test_delayed_response_after_timeout_never_mutates_board(tmp_path, fake_clock):
    stubborn = StubbornProvider(
        ProviderConfig(provider="custom", model="black-model", base_url="http://mock.local/v1"),
        late_text='{"move":"e7e5"}',
    )
    ctrl = make_controller(tmp_path, fake_clock, {"black-model": stubborn})
    try:
        await ctrl.new_game({"kind": "human"}, ai_config("black-model"), {"total_limit": None, "move_limit": 60})
        await ctrl.start()
        await ctrl.play_human_move("e2e4")
        await asyncio.wait_for(stubborn.started.wait(), timeout=1)
        fen_after_e4 = ctrl.engine.fen()
        fake_clock.advance(61)
        await ctrl._on_tick()
        assert ctrl.active_side == "white"
        assert ctrl.timeout_count["black"] == 1
        stubborn.release.set()
        await asyncio.sleep(0.05)
        await ctrl._on_tick()
        assert ctrl.history and len(ctrl.history) == 1
        assert ctrl.history[0].san == "e4"
        assert _pieces(ctrl.engine.fen()) == _pieces(fen_after_e4)
        assert ctrl.active_side == "white"
        assert ctrl.result is None and ctrl.state == "running"
    finally:
        await ctrl.shutdown()


async def test_en_passant_expires_through_timeout_skip(tmp_path, fake_clock):
    white = provider_for(
        "white-model",
        ['{"move":"e2e4"}', '{"move":"e4e5"}', _hang, '{"move":"g1f3"}'],
    )
    ctrl = make_controller(tmp_path / "ep", fake_clock, {"white-model": white})
    try:
        await ctrl.new_game(
            ai_config("white-model"),
            {"kind": "human", "display_name": "Human"},
            {"total_limit": None, "move_limit": 60},
        )
        assert ctrl.human_side == "black"
        await ctrl.start()
        # 1. e4 (AI White)
        await wait_until(lambda: len(ctrl.history) == 1)
        assert ctrl.history[0].san == "e4"
        await ctrl.play_human_move("a7a6")
        # White replies e5; now Black to move.
        await wait_until(lambda: len(ctrl.history) == 3)
        assert ctrl.history[2].san == "e5"
        await ctrl.play_human_move("d7d5")  # grants White en-passant right on d6
        await wait_until(lambda: "e5d6" in ctrl.engine.legal_moves_uci())
        assert ctrl.engine.fen().split()[3] == "d6"
        # Wait for White's 3rd (hanging) inference to actually be in flight.
        await wait_until(lambda: len(white.requests) >= 3)
        # White's 3rd inference hangs; its move timer expires -> skip clears e.p.
        fake_clock.advance(61)
        await ctrl._on_tick()
        assert ctrl.state == "running" and ctrl.result is None
        assert ctrl.timeout_count["white"] == 1
        assert ctrl.active_side == "black"
        assert ctrl.engine.fen().split()[3] == "-"
        assert "e5d6" not in ctrl.engine.legal_moves_uci()
        assert len(ctrl.history) == 4
        assert ctrl.position_log[-1]["kind"] == "skip"
        # Black (human) plays; White next gets a normal legal move, no e.p.
        await ctrl.play_human_move("a6a5")
        await wait_until(lambda: len(ctrl.history) == 6)
        assert ctrl.history[-1].san == "Nf3"
        prompt = white.requests[-1].user_prompt
        assert "e5d6" not in prompt
        assert ctrl.verify_integrity() is True
    finally:
        await ctrl.shutdown()


# =====================================================================
# B. Chess correctness tests (no overblocking / exact rules)
# =====================================================================
def test_all_legal_moves_and_unusual_moves_accepted():
    # Castling both sides.
    e = ChessEngine("r3k2r/8/8/8/8/8/8/R3K2R w KQkq - 0 1")
    for side in ("white", "black"):
        pass
    for uci in ("e1g1", "e1c1"):
        e = ChessEngine("r3k2r/8/8/8/8/8/8/R3K2R w KQkq - 0 1")
        res = e.validate_move_strict(uci, "white")
        assert res.ok, uci
        rec = e.apply_move(res.move)
        assert rec.fen_after != rec.fen_before
        assert rec.uci == uci
    e = ChessEngine("r3k2r/8/8/8/8/8/8/R3K2R b KQkq - 0 1")
    for uci in ("e8g8", "e8c8"):
        e = ChessEngine("r3k2r/8/8/8/8/8/8/R3K2R b KQkq - 0 1")
        res = e.validate_move_strict(uci, "black")
        assert res.ok, uci
        rec = e.apply_move(res.move)
        assert rec.is_check is False
    # En passant capture includes the ep pawn in the capture ledger.
    e = ChessEngine("rnbqkbnr/ppp1pppp/8/3pP3/8/8/PPPP1PPP/RNBQKBNR w KQkq d6 0 3")
    res = e.validate_move_strict("e5d6", "white")
    assert res.ok
    rec = e.apply_move(res.move)
    assert rec.captured == "p" and rec.captured_color == "black"
    assert e.capture_ledger([rec])["white_count"] == 1
    assert e.fen().split()[3] == "-"
    # Underpromotion to knight and rook.
    e = ChessEngine("8/P7/8/8/8/8/7k/K7 w - - 0 1")
    for promo in ("n", "r", "q"):
        res = e.validate_move_strict(f"a7a8{promo}", "white")
        assert res.ok, promo
        e2 = ChessEngine("8/P7/8/8/8/8/7k/K7 w - - 0 1")
        rec = e2.apply_move(res.move)
        assert rec.fen_after != rec.fen_before
    # Queen sacrifice is accepted (no strategic quality filter).
    e = ChessEngine("4k3/8/8/8/8/8/4q3/3QK3 w - - 0 1")
    assert e.validate_move_strict("d1e2", "white").ok  # captures queen
    # Illegal moves/wrong side always rejected.
    e = ChessEngine()
    assert not e.validate_move_strict("e2e5", "white").ok
    assert not e.validate_move_strict("e7e5", "white").ok
    assert not is_strict_uci("O-O")
    assert not is_strict_uci("e2e4q=")


# =====================================================================
# C. Anti-cheat tests
# =====================================================================
async def test_ai_illegal_retry_then_timeout_skips_not_wins(tmp_path, fake_clock):
    white = provider_for("white-model", ['{"move":"e2e5"}', _hang])
    black = provider_for("black-model", [])
    ctrl = make_controller(tmp_path, fake_clock, {"white-model": white, "black-model": black})
    try:
        await ctrl.new_game(
            ai_config("white-model"), ai_config("black-model"),
            {"total_limit": None, "move_limit": 60},
        )
        await ctrl.start()
        await wait_until(lambda: any(e["type"] == "ILLEGAL_MOVE" for e in ctrl.events))
        assert ctrl.state == "running" and ctrl.result is None
        assert len(ctrl.history) == 0
        assert ctrl.stats.white.illegal_attempts == 1
        fake_clock.advance(61)
        await ctrl._on_tick()
        assert ctrl.state == "running" and ctrl.result is None
        assert ctrl.active_side == "black"
        assert ctrl.timeout_count["white"] == 1
        assert _audit_events(ctrl, "ILLEGAL_MOVE")
        assert _timeout_events(ctrl)
        assert not any(e["type"] == "game_over" for e in ctrl.events)
    finally:
        await ctrl.shutdown()


async def test_illegal_retries_exhausted_converges_to_skip_under_limited_time(tmp_path, fake_clock):
    white = provider_for("white-model", ['{"move":"e2e5"}', '{"move":"a1a8"}'])
    black = provider_for("black-model", ['{"move":"e7e5"}'])
    ctrl = make_controller(tmp_path, fake_clock, {"white-model": white, "black-model": black}, max_invalid_retries=2)
    try:
        await ctrl.new_game(
            ai_config("white-model"), ai_config("black-model"),
            {"total_limit": None, "move_limit": 60},
        )
        await ctrl.start()
        await wait_until(lambda: ctrl.timeout_count["white"] == 1)
        assert ctrl.result is None
        assert len(_audit_events(ctrl, "ILLEGAL_MOVE")) >= 2
        timeout_events = _timeout_events(ctrl)
        assert timeout_events and timeout_events[-1]["data"]["reason"] == "illegal_move_retries_exhausted"
        assert timeout_events[-1]["data"]["action_taken"] == "TURN_SKIPPED"
        await wait_until(lambda: len(ctrl.history) >= 1)
        assert ctrl.history[0].san == "e5"  # Black gets the fresh turn and moves normally
        await wait_until(lambda: ctrl.active_side == "white")
        assert len(ctrl.history) == 1
        assert ctrl.result is None and ctrl.state == "running"
        # White's retry failure only skipped one turn; Black's reply is real.
        assert ctrl.timeout_count == {"white": 1, "black": 0}
    finally:
        await ctrl.shutdown()


async def test_direct_ai_commit_guards_stale_wrong_turn_and_duplicate(tmp_path, fake_clock):
    white = provider_for("white-model", ['{"move":"e2e4"}'])
    black = HangingProvider(ProviderConfig(provider="custom", model="black-model", base_url="http://mock.local/v1"))
    ctrl = make_controller(tmp_path, fake_clock, {"white-model": white, "black-model": black})
    try:
        await ctrl.new_game(ai_config("white-model"), ai_config("black-model"), {"total_limit": None, "move_limit": None})
        await ctrl.start()
        await wait_until(lambda: len(ctrl.history) == 1)
        assert ctrl.active_side == "black"
        # Stale turn_id / state_version rejected.
        for kwargs in ({"turn_id": "t0"}, {"state_version": 999999}):
            with pytest.raises(GameError) as exc:
                await ctrl.submit_ai_move_proposal("e7e5", **kwargs)
            assert exc.value.status == 409
            assert exc.value.code in ("stale_turn", "stale_state")
        # Illegal/wrong-color move rejected without board change.
        fen_before = ctrl.engine.fen()
        with pytest.raises(GameError) as exc_illegal:
            await ctrl.submit_ai_move_proposal("e2e4")
        assert exc_illegal.value.status == 400 and exc_illegal.value.code == "illegal_move"
        assert ctrl.engine.fen() == fen_before and len(ctrl.history) == 1
        assert _audit_events(ctrl, "ILLEGAL_MOVE")
        # A valid AI proposal through the single channel commits.
        rec = await ctrl.submit_ai_move_proposal("e7e5", "good move", state_version=ctrl.state_version)
        assert rec["san"] == "e5" and rec["comment"] == "good move"
        assert ctrl.active_side == "white"
        # Duplicate move submission on the next turn is rejected and audited.
        with pytest.raises(GameError):
            await ctrl.submit_ai_move_proposal("e7e5")
        assert [r.san for r in ctrl.history] == ["e4", "e5"]
        assert _audit_events(ctrl, "CHEAT_ATTEMPT")
        # Clock/undo/etc. cannot be reached through the proposal method.
        assert ctrl.clocks.total_limit is None
    finally:
        await ctrl.shutdown()


def test_http_anticheat_single_move_channel_and_cheat_audit(tmp_path):
    import time as _time

    white = provider_for("white-model", ['{"move":"e2e4"}'])
    black = provider_for("black-model", [])  # errors out; black stays on move
    clock = FakeClock()
    ctrl = make_controller(tmp_path, clock, {"white-model": white, "black-model": black})
    app = create_app(ctrl, manage_lifecycle=False)

    def wait_state(pred, timeout=3.0):
        end = _time.time() + timeout
        while _time.time() < end:
            if pred(ctrl.get_state()):
                return
            _time.sleep(0.02)
        raise AssertionError("state condition not met")

    with TestClient(app) as client:
        r = client.post(
            "/api/game/new",
            json={
                "white": ai_config("white-model"),
                "black": ai_config("black-model"),
                "clock": {"total_limit": None, "move_limit": None},
            },
        )
        assert r.status_code == 200
        assert client.post("/api/game/start", json={}).status_code == 200
        wait_state(lambda st: len(st["history"]) == 1 and st["active_side"] == "black")
        # Human side absent in AI-vs-AI; human /api/move is forbidden.
        r = client.post("/api/move", json={"move": "e7e5"})
        assert r.status_code == 403
        # AI actor requesting state-mutating routes other than /api/move: 403 + audit.
        routes = [
            ("/api/game/undo", {"side": "white"}),
            ("/api/game/clock", {"total_limit": 600, "move_limit": 60}),
            ("/api/game/options", {"sound": True}),
            ("/api/game/pause", {}),
            ("/api/game/reasoning", {"side": "black", "reasoning_effort": "high"}),
            ("/api/game/chat", {"text": "hello"}),
            ("/api/game/retry", {}),
            ("/api/game/resign", {"side": "black"}),
            ("/api/memory/clear", {}),
        ]
        for route, payload in routes:
            r = client.post(route, json=payload, headers={"X-Chess-Actor": "ai"})
            assert r.status_code == 403, route
            assert r.json()["error"]["code"] == "ai_forbidden", route
        # Wrong move route for AI is rejected too.
        r = client.post("/api/game/move", json={"move": "e7e5"}, headers={"X-Chess-Actor": "ai"})
        assert r.status_code == 403
        # Fake board FEN / extra state mutation on /api/move from AI -> 403 + audit.
        for bad in (
            {"actor": "ai", "fen": "8/8/8/8/8/8/8/8 w - - 0 1"},
            {"actor": "ai", "move": "e7e5", "board": "fake", "fen": "fake"},
            {"actor": "ai", "move": "e7e5", "clock": {"move_limit": 99999}},
        ):
            r = client.post("/api/move", json=bad)
            assert r.status_code == 403, bad
        assert len(_audit_events(ctrl, "CHEAT_ATTEMPT")) >= len(routes) + 4
        assert "CHEAT_ATTEMPT" in (tmp_path / "logs" / "audit.jsonl").read_text()
        # Board/clock/history unchanged by every rejected attack.
        assert [h["san"] for h in ctrl.get_state()["history"]] == ["e4"]
        assert ctrl.clocks.move_limit is None and ctrl.clocks.total_limit is None
        assert ctrl.state == "running" and ctrl.undo_count == 0
        # The single authoritative /api/move channel accepts an AI proposal {move, comment}.
        r = client.post(
            "/api/move",
            json={"move": "e7e5", "comment": "symmetry"},
            headers={"X-Chess-Actor": "black-ai"},
        )
        assert r.status_code == 200, r.text
        assert r.json()["move"]["san"] == "e5"
        assert [h["san"] for h in ctrl.get_state()["history"]] == ["e4", "e5"]
        wait_state(lambda st: st["active_side"] == "white")
        # Illegal move on /api/move is rejected and audited, no state change.
        r = client.post("/api/move", json={"move": "e2e5"}, headers={"X-Chess-Actor": "ai"})
        assert r.status_code == 400
        assert [h["san"] for h in ctrl.get_state()["history"]] == ["e4", "e5"]


async def test_http_body_actor_ai_rejected_on_control_routes(tmp_path, fake_clock):
    black = provider_for("black-model", [])
    ctrl = make_controller(tmp_path, fake_clock, {"black-model": black})
    app = create_app(ctrl, manage_lifecycle=False)
    try:
        with TestClient(app) as client:
            r = client.post(
                "/api/game/new",
                json={"white": {"kind": "human"}, "black": ai_config("black-model"), "clock": {"total_limit": None, "move_limit": 60}},
            )
            assert r.status_code == 200
            assert client.post("/api/game/start", json={}).status_code == 200
            for route, payload in (
                ("/api/game/clock", {"actor": "ai", "total_limit": None, "move_limit": 1}),
                ("/api/game/undo", {"actor": "ai"}),
                ("/api/game/options", {"actor": "ai", "sound": True}),
                ("/api/game/chat", {"actor": "ai", "text": "hi"}),
                ("/api/game/reasoning", {"actor": "ai", "side": "black", "reasoning_effort": "high"}),
            ):
                r = client.post(route, json=payload)
                assert r.status_code == 403, route
            assert len(_audit_events(ctrl, "CHEAT_ATTEMPT")) >= 5
            assert len(ctrl.history) == 0 and ctrl.state == "running"
            # Human /api/move still works.
            r = client.post("/api/move", json={"move": "e2e4"})
            assert r.status_code == 200 and r.json()["move"]["san"] == "e4"
    finally:
        await ctrl.shutdown()


async def test_move_audit_hash_chain_and_restore_tamper_refusal(tmp_path, fake_clock):
    white = provider_for("white-model", ['{"move":"e2e4"}', '{"move":"d2d4"}'])
    black = provider_for("black-model", ['{"move":"e7e5"}', '{"move":"d7d5"}'])
    ctrl = make_controller(tmp_path, fake_clock, {"white-model": white, "black-model": black})
    try:
        await ctrl.new_game(ai_config("white-model"), ai_config("black-model"), {"total_limit": None, "move_limit": None})
        await ctrl.start()
        await wait_until(lambda: len(ctrl.history) >= 2)
        assert ctrl.verify_integrity() is True
        audit_path = tmp_path / "logs" / "move_audit.jsonl"
        assert audit_path.exists()
        lines = [json.loads(line) for line in audit_path.read_text().splitlines() if line.strip()]
        assert len(lines) == len(ctrl.history)
        # Required shape and chained hash on each entry.
        prev = "sha256:" + "0" * 64
        for i, entry in enumerate(lines, start=1):
            for key in ("seq", "player", "raw_response", "parsed_move", "fen_before", "fen_after", "chain_hash", "timestamp"):
                assert key in entry, key
            assert entry["seq"] == i
            assert entry["chain_hash"].startswith("sha256:")
            assert entry["chain_hash"] != prev
            prev = entry["chain_hash"]
            assert entry["parsed_move"] == ctrl.history[i - 1].uci
            assert entry["fen_before"] == ctrl.history[i - 1].fen_before
            assert entry["fen_after"] == ctrl.history[i - 1].fen_after
        ok, err, _ = ctrl.storage.verify_move_audit_chain()
        assert ok and err is None
        state_snapshot_timeout = ctrl.timeout_count
        ctrl.storage.save_state(ctrl.get_state(include_events=True))
        ctrl._persist_session_locked()
    finally:
        await ctrl.shutdown()

    # Tamper with a parsed_move in the audit chain; restore must refuse + alert.
    tampered = audit_path.read_text().splitlines()
    obj = json.loads(tampered[0])
    obj["parsed_move"] = "a2a3"
    tampered[0] = json.dumps(obj)
    audit_path.write_text("\n".join(tampered) + "\n")

    ctrl2 = make_controller(tmp_path, FakeClock(), {})
    try:
        restored = await ctrl2.restore()
        assert restored is not None
        assert ctrl2.state == "halted"
        assert ctrl2.halted is True
        assert "CRITICAL TAMPER_DETECTED" in (ctrl2.error_state or "")
        assert ctrl2.tamper_reason and "chain" in ctrl2.tamper_reason.lower()
        alert = tmp_path / "progress" / "ALERT_TAMPER.md"
        assert alert.exists()
        assert "TAMPER_DETECTED" in alert.read_text()
        assert ctrl2.result is None
        with pytest.raises(GameError):
            await ctrl2.resume()
        assert ctrl2.get_state()["halted"] is True
    finally:
        await ctrl2.shutdown()


async def test_live_tamper_detection_halts_and_alerts(tmp_path, fake_clock):
    white = provider_for("white-model", ['{"move":"e2e4"}'])
    black = HangingProvider(ProviderConfig(provider="custom", model="black-model", base_url="http://mock.local/v1"))
    ctrl = make_controller(tmp_path, fake_clock, {"white-model": white, "black-model": black})
    try:
        await ctrl.new_game(ai_config("white-model"), ai_config("black-model"), {"total_limit": None, "move_limit": None})
        await ctrl.start()
        await wait_until(lambda: len(ctrl.history) == 1 and ctrl.active_side == "black")
        # Attacker/piece of untrusted code directly mutates board state while
        # keeping the side to move intact (remove a7 pawn).
        ctrl.engine.board.remove_piece_at(chess.A7)
        with pytest.raises(GameError):
            await ctrl.submit_ai_move_proposal("e7e5")
        assert ctrl.state == "halted" and ctrl.halted is True
        assert "CRITICAL TAMPER_DETECTED" in (ctrl.error_state or "")
        assert any(e["type"] == "TAMPER_DETECTED" for e in ctrl.events)
        alert = tmp_path / "progress" / "ALERT_TAMPER.md"
        assert alert.exists() and "TAMPER_DETECTED" in alert.read_text()
        # Board unchanged by the rejected proposal; history stays as committed.
        assert len(ctrl.history) == 1
    finally:
        await ctrl.shutdown()


async def test_restore_preserves_timeout_count_and_hash_chain(tmp_path, fake_clock):
    white = provider_for("white-model", ['{"move":"e2e4"}'])
    black = HangingProvider(ProviderConfig(provider="custom", model="black-model", base_url="http://mock.local/v1"))
    ctrl = make_controller(tmp_path, fake_clock, {"white-model": white, "black-model": black})
    try:
        await ctrl.new_game(
            ai_config("white-model"), ai_config("black-model"),
            {"total_limit": 300, "move_limit": 60},
        )
        await ctrl.start()
        await wait_until(lambda: len(ctrl.history) == 1)
        await asyncio.wait_for(black.started.wait(), timeout=1)
        fake_clock.advance(61)
        await ctrl._on_tick()
        assert ctrl.active_side == "white"
        assert ctrl.timeout_count == {"white": 0, "black": 1}
        assert ctrl.engine.fen().split()[0].startswith("rnbqkbnr")
        saved_fen = ctrl.engine.fen()
        saved_total_elapsed = ctrl.clocks.elapsed_total()
        # Persist extra active request state as paused snapshot.
        snapshot = ctrl.get_state(include_events=True)
        snapshot["state"] = "paused"
        ctrl.storage.save_state(snapshot)
        ctrl._persist_session_locked()
    finally:
        await ctrl.shutdown()

    ctrl2 = make_controller(tmp_path, FakeClock(), {})
    try:
        restored = await ctrl2.restore()
        assert restored is not None
        assert ctrl2.state == "paused" and ctrl2.halted is False
        assert ctrl2.timeout_count == {"white": 0, "black": 1}
        assert ctrl2.active_side == "white"
        assert ctrl2.engine.fen() == saved_fen
        assert len(ctrl2.history) == 1 and ctrl2.history[0].san == "e4"
        assert ctrl2.clocks.elapsed_total() == pytest.approx(saved_total_elapsed)
        assert ctrl2.position_log[-1]["kind"] == "skip"
        assert ctrl2.storage.verify_move_audit_chain()[0] is True
        with pytest.raises(GameError) as exc:
            await ctrl2.resume()
        assert exc.value.code == "restored_readonly"
    finally:
        await ctrl2.shutdown()


async def test_prompt_guard_has_no_paths_secrets_or_env_vars(tmp_path, fake_clock):
    sentinel = "sk-PROMPTGUARDSECRET1234567890"
    white = provider_for("white-model", ['{"move":"e2e4"}'])
    black = HangingProvider(ProviderConfig(provider="custom", model="black-model", base_url="http://mock.local/v1"))
    ctrl = make_controller(tmp_path, fake_clock, {"white-model": white, "black-model": black})
    try:
        await ctrl.new_game(
            ai_config("white-model", api_key=sentinel),
            ai_config("black-model", api_key=sentinel),
            {"total_limit": None, "move_limit": None},
        )
        await ctrl.start()
        await wait_until(lambda: len(white.requests) == 1)
        req = white.requests[0]
        combined = req.system_prompt + "\n" + req.user_prompt
        assert sentinel not in combined
        assert str(tmp_path) not in combined
        assert "/mnt/" not in combined and "/home/" not in combined
        # Adapter layer is pure: no board references / code execution in providers.
        prov_dir = Path(__file__).resolve().parent.parent / "chess_arena" / "providers"
        for path in prov_dir.glob("*.py"):
            text = path.read_text()
            assert "board" not in text.lower(), path.name
            for bad in ("subprocess", "os.system", "eval(", "exec("):
                assert bad not in text, (path.name, bad)
    finally:
        await ctrl.shutdown()


# =====================================================================
# D. Reasoning-effort tests
# =====================================================================
async def test_reasoning_change_logged_to_session_and_notifies_both_without_clock_reset(tmp_path, fake_clock):
    white = HangingFirstProvider(
        ProviderConfig(provider="custom", model="white-model", base_url="http://mock.local/v1"),
        ['{"move":"e2e4"}'],
    )
    black = provider_for("black-model", ['{"move":"e7e5"}'])
    ctrl = make_controller(tmp_path, fake_clock, {"white-model": white, "black-model": black})
    try:
        await ctrl.new_game(
            ai_config("white-model", reasoning_effort="low"),
            ai_config("black-model", reasoning_effort="auto"),
            {"total_limit": 300, "move_limit": 60},
        )
        await ctrl.start()
        await asyncio.wait_for(white.first_started.wait(), timeout=1)
        fake_clock.advance(10)
        before_total_rem = ctrl.clocks.remaining_total()
        before_move_rem = ctrl.clocks.remaining_move()
        assert before_total_rem == pytest.approx(290.0)
        assert before_move_rem == pytest.approx(50.0)
        state = await ctrl.update_reasoning("white", "high")
        # Board/side/clocks preserved; no reset by reasoning change.
        assert state["active_side"] == "white" and state["history"] == []
        assert ctrl.clocks.remaining_total() == pytest.approx(290.0)
        assert ctrl.clocks.remaining_move() == pytest.approx(50.0)
        assert ctrl.configs["white"].reasoning_effort == "high"
        assert ctrl.configs["black"].reasoning_effort == "auto"  # independent sides
        await wait_until(lambda: len(ctrl.history) >= 1)
        assert len(white.requests) >= 2
        req2 = white.requests[1]
        assert req2.reasoning_effort == "high"
        assert "Your reasoning effort is now `high`." in req2.user_prompt
        assert "Reasoning effort change: White switched from low to high" in req2.user_prompt
        await wait_until(lambda: len(black.requests) >= 1)
        assert "White's reasoning effort is now `high`" in black.requests[0].user_prompt
        # Session + audit logs record REASONING_CHANGE with old + new levels.
        session = json.loads((tmp_path / "logs" / "session.json").read_text())
        changes = session.get("reasoning_changes") or []
        assert changes and changes[-1]["event"] == "REASONING_CHANGE"
        assert changes[-1]["old"] == "low" and changes[-1]["new"] == "high"
        assert any(e["type"] == "REASONING_CHANGE" for e in ctrl.events)
        assert "REASONING_CHANGE" in (tmp_path / "logs" / "audit.jsonl").read_text()
        # Unsupported level rejected without changing anything or disrupting game.
        with pytest.raises(GameError) as exc:
            await ctrl.update_reasoning("white", "max")
        assert exc.value.code == "invalid_config" and exc.value.status == 422
        assert ctrl.configs["white"].reasoning_effort == "high"
        assert ctrl.state == "running"
    finally:
        await ctrl.shutdown()


# =====================================================================
# E. Reliability tests
# =====================================================================
async def test_rapid_repeated_timeouts_do_not_corrupt_state(tmp_path, fake_clock):
    white = HangingProvider(ProviderConfig(provider="custom", model="white-model", base_url="http://mock.local/v1"))
    black = HangingProvider(ProviderConfig(provider="custom", model="black-model", base_url="http://mock.local/v1"))
    ctrl = make_controller(tmp_path, fake_clock, {"white-model": white, "black-model": black})
    try:
        await ctrl.new_game(
            ai_config("white-model"), ai_config("black-model"),
            {"total_limit": None, "move_limit": 60},
        )
        await ctrl.start()
        start_fen = ctrl.engine.fen()
        start_pieces = _pieces(start_fen)
        for i in range(5):
            fake_clock.advance(61)
            await ctrl._on_tick()
            assert ctrl.state == "running" and ctrl.result is None
            assert _pieces(ctrl.engine.fen()) == start_pieces
            assert len(ctrl.history) == 0
            await asyncio.sleep(0)
        assert sum(ctrl.timeout_count.values()) == 5
        assert len(_timeout_events(ctrl)) == 5
        assert all(e["type"] != "game_over" for e in ctrl.events)
        assert ctrl.verify_integrity() is True
        # No board mutation from cancelled/stale providers.
        assert _pieces(ctrl.engine.fen()) == start_pieces
        assert len(ctrl.history) == 0
    finally:
        await ctrl.shutdown()


async def test_streaming_interruption_and_provider_failure_do_not_corrupt(tmp_path, fake_clock):
    err = ProviderError("connection dropped mid-stream", category="network", retryable=True)
    white = provider_for("white-model", [err, '{"move":"e2e4"}'])
    black = provider_for("black-model", [err, err, err, err])
    ctrl = make_controller(tmp_path, fake_clock, {"white-model": white, "black-model": black})
    try:
        await ctrl.new_game(
            ai_config("white-model"), ai_config("black-model"),
            {"total_limit": None, "move_limit": 60},
        )
        await ctrl.start()
        # White reconnects after one provider failure and moves legally.
        await wait_until(lambda: len(ctrl.history) == 1)
        assert ctrl.history[0].san == "e4"
        # Black provider keeps failing; bounded retries -> ai_error; clock still runs.
        await wait_until(lambda: ctrl.error_state is not None and (ctrl.ai_task is None or ctrl.ai_task.done()))
        assert ctrl.state == "running" and ctrl.result is None
        assert len(ctrl.history) == 1
        # Deadline expires -> skip (not win), board unchanged.
        fake_clock.advance(61)
        await ctrl._on_tick()
        assert ctrl.state == "running" and ctrl.result is None
        assert ctrl.active_side == "white"
        assert ctrl.timeout_count["black"] == 1
        assert _pieces(ctrl.engine.fen()) == _pieces(ctrl.history[0].fen_after)
    finally:
        await ctrl.shutdown()


# =====================================================================
# F. Regression tests for restore/audit across undo & multiple matches,
#    blank-key swap semantics, memory filters and body-actor HTTP guards.
# =====================================================================
async def test_restore_after_undo_and_multiple_matches_validates_audit_correctly(tmp_path, fake_clock):
    white = provider_for("white-model", ['{"move":"e2e4"}'])
    black = provider_for("black-model", ['{"move":"e7e5"}'])
    ctrl = make_controller(tmp_path, fake_clock, {"white-model": white, "black-model": black})
    try:
        await ctrl.new_game(ai_config("white-model"), ai_config("black-model"), {"total_limit": None, "move_limit": None})
        await ctrl.start()
        await wait_until(lambda: len(ctrl.history) == 2)
        assert [r.san for r in ctrl.history] == ["e4", "e5"]
        ctrl.storage.save_state(ctrl.get_state(include_events=True))
        ctrl._persist_session_locked()
    finally:
        await ctrl.shutdown()

    # Second match in the same logs directory appends to the shared audit chain.
    white2 = provider_for("white-model", ['{"move":"d2d4"}'])
    black2 = provider_for("black-model", ['{"move":"d7d5"}'])
    ctrl2 = make_controller(tmp_path, FakeClock(), {"white-model": white2, "black-model": black2})
    try:
        await ctrl2.restore()
        assert ctrl2.state == "paused" and ctrl2.halted is False
        assert ctrl2.storage.verify_move_audit_chain()[0] is True
        await ctrl2.new_game(ai_config("white-model"), ai_config("black-model"), {"total_limit": None, "move_limit": None})
        await ctrl2.start()
        await wait_until(lambda: len(ctrl2.history) == 2)
        audit_lines = [
            json.loads(line)
            for line in (tmp_path / "logs" / "move_audit.jsonl").read_text().splitlines()
            if line.strip()
        ]
        assert len(audit_lines) == 4  # 2 from first match + 2 from second match
        ctrl2.storage.save_state(ctrl2.get_state(include_events=True))
        ctrl2._persist_session_locked()
    finally:
        await ctrl2.shutdown()

    ctrl3 = make_controller(tmp_path, FakeClock(), {})
    try:
        restored = await ctrl3.restore()
        assert restored is not None
        assert ctrl3.state == "paused" and ctrl3.halted is False
        assert [r.san for r in ctrl3.history] == ["d4", "d5"]
        assert ctrl3.storage.verify_move_audit_chain()[0] is True
    finally:
        await ctrl3.shutdown()

    # Human undo leaves the old move entries in the append-only audit chain;
    # restoring after that undo must not be misclassified as tampering.
    undo_black = provider_for("black-model", ['{"move":"e7e5"}'])
    ctrl4 = make_controller(tmp_path / "undo-case", FakeClock(), {"black-model": undo_black})
    try:
        await ctrl4.new_game({"kind": "human"}, ai_config("black-model"), {"total_limit": None, "move_limit": None})
        await ctrl4.start()
        await ctrl4.play_human_move("e2e4")
        await wait_until(lambda: len(ctrl4.history) == 2)
        await ctrl4.undo()
        assert ctrl4.history == []
        ctrl4.storage.save_state(ctrl4.get_state(include_events=True))
        ctrl4._persist_session_locked()
    finally:
        await ctrl4.shutdown()
    ctrl5 = make_controller(tmp_path / "undo-case", FakeClock(), {})
    try:
        restored = await ctrl5.restore()
        assert restored is not None
        assert ctrl5.state == "paused" and ctrl5.halted is False
        assert ctrl5.history == []
        assert ctrl5.storage.verify_move_audit_chain()[0] is True
    finally:
        await ctrl5.shutdown()


async def test_swap_blank_api_key_preserves_same_provider_key_only(tmp_path, fake_clock):
    old_sentinel = "sk-OLDKEY1234567890"
    black_sentinel = "sk-BLACKKEY1234567890"
    white = provider_for("white-model", [])
    black = provider_for("black-model", [])
    new_model = provider_for("new-white-model", [])
    ctrl = make_controller(
        tmp_path,
        fake_clock,
        {"white-model": white, "black-model": black, "new-white-model": new_model},
    )
    try:
        await ctrl.new_game(
            ai_config("white-model", api_key=old_sentinel),
            ai_config("black-model", api_key=black_sentinel),
            {"total_limit": None, "move_limit": None},
        )
        assert ctrl.configs["white"].api_key == old_sentinel
        # Blank key with the same provider means "keep current key".
        await ctrl.swap_player(
            "white",
            {"provider": "custom", "base_url": "http://mock.local/v1", "model": "white-model", "api_key": "", "reasoning_effort": "auto"},
        )
        assert ctrl.configs["white"].api_key == old_sentinel
        # Changing provider must never reuse/forward the old provider's key.
        await ctrl.swap_player(
            "white",
            {"provider": "ollama", "base_url": "http://mock.local/v1", "model": "new-white-model", "api_key": "", "reasoning_effort": "auto"},
        )
        assert ctrl.configs["white"].api_key == ""
        assert ctrl.configs["white"].model == "new-white-model"
    finally:
        await ctrl.shutdown()


async def test_memory_search_side_and_result_filters(tmp_path, fake_clock):
    ctrl = make_controller(tmp_path, fake_clock, {})
    try:
        def rec(i, white_kind, black_kind, winner, pgn_result, reason):
            return {
                "id": f"m{i}",
                "match_id": f"mid{i}",
                "mode": "ai_vs_ai" if white_kind == black_kind == "ai" else "human_vs_ai",
                "white": {"kind": white_kind, "name": "WhiteAI" if white_kind == "ai" else "Human", "model": "wm"},
                "black": {"kind": black_kind, "name": "BlackAI", "model": "bm"},
                "result": {"winner": winner, "pgn_result": pgn_result, "reason": reason, "text": reason},
                "moves": ["e4"],
                "reviews": [],
                "comments": [],
                "key_mistakes": [],
            }

        ctrl.match_history = [
            rec(1, "ai", "ai", "white", "1-0", "checkmate"),
            rec(2, "human", "ai", "black", "0-1", "checkmate"),
            rec(3, "ai", "ai", None, "1/2-1/2", "stalemate"),
        ]
        assert ctrl.search_match_history(side="ai")["total"] == 3
        assert ctrl.search_match_history(side="human")["total"] == 1
        assert ctrl.search_match_history(result="1-0")["total"] == 1
        assert ctrl.search_match_history(result="0-1")["total"] == 1
        assert ctrl.search_match_history(result="1/2-1/2")["total"] == 1
        assert ctrl.search_match_history(result="draw")["total"] == 1
        assert ctrl.search_match_history(result="white")["total"] == 1
        assert ctrl.search_match_history(result="black")["total"] == 1
        assert ctrl.search_match_history(result="checkmate")["total"] == 2
    finally:
        await ctrl.shutdown()


async def test_http_body_actor_rejected_on_routes_without_body_guard(tmp_path, fake_clock):
    black = provider_for("black-model", [])
    ctrl = make_controller(tmp_path, fake_clock, {"black-model": black})
    app = create_app(ctrl, manage_lifecycle=False)
    try:
        with TestClient(app) as client:
            r = client.post(
                "/api/game/new",
                json={"white": {"kind": "human"}, "black": ai_config("black-model"), "clock": {"total_limit": None, "move_limit": 60}},
            )
            assert r.status_code == 200
            r = client.post("/api/game/start", json={"actor": "ai"})
            assert r.status_code == 403 and r.json()["error"]["code"] == "ai_forbidden"
            assert ctrl.state == "ready"
            assert client.post("/api/game/start", json={}).status_code == 200
            for method, route in (
                ("POST", "/api/game/pause"),
                ("POST", "/api/game/resume"),
                ("POST", "/api/game/retry"),
                ("DELETE", "/api/memory"),
                ("DELETE", "/api/memory/m1"),
            ):
                r = client.request(method, route, json={"actor": "ai"})
                assert r.status_code == 403, (method, route)
                assert r.json()["error"]["code"] == "ai_forbidden", (method, route)
            assert ctrl.state == "running"
            assert len(_audit_events(ctrl, "CHEAT_ATTEMPT")) >= 5
    finally:
        await ctrl.shutdown()
