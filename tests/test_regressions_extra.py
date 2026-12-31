"""Regression tests for timeout-skip move numbering, frozen chat context and illegal+timeout notice."""
from __future__ import annotations

import asyncio
import json

from chess_arena.providers.base import ProviderConfig
from conftest import HangingProvider, ScriptedProvider, ai_config, make_controller, wait_until


def provider_for(model: str, responses=None, **kwargs):
    return ScriptedProvider(
        ProviderConfig(provider="custom", model=model, base_url="http://mock.local/v1"),
        responses,
        **kwargs,
    )


async def test_human_chat_does_not_cancel_or_restart_active_generation(tmp_path, fake_clock):
    black = HangingProvider(ProviderConfig(provider="custom", model="black-model", base_url="http://mock.local/v1"))
    ctrl = make_controller(tmp_path, fake_clock, {"black-model": black})
    try:
        await ctrl.new_game({"kind": "human"}, ai_config("black-model"), {"total_limit": None, "move_limit": 60})
        await ctrl.start()
        await ctrl.play_human_move("e2e4")
        await wait_until(lambda: black.started.is_set())
        assert ctrl.active_request is not None
        req_id = ctrl.active_request.request_id
        await ctrl.add_human_chat("nice move")
        await asyncio.sleep(0.05)
        assert black.cancelled == 0
        assert len(black.requests) == 1
        assert ctrl.active_request is not None and ctrl.active_request.request_id == req_id
        assert ctrl.chat[-1]["text"] == "nice move"
        assert ctrl.state == "running"
        # The comment is delivered in the next turn context, not by restarting generation.
        assert "nice move" in ctrl.chat[-1]["text"]
    finally:
        await ctrl.shutdown()


async def test_move_numbering_after_black_timeout_skip(tmp_path, fake_clock):
    white = provider_for(
        "white-model",
        ['{"move":"a2a3"}', '{"move":"a3a4"}', '{"move":"b2b3"}', '{"move":"b3b4"}', '{"move":"c2c3"}'],
    )
    black = provider_for(
        "black-model",
        ['{"move":"h7h6"}', '{"move":"h6h5"}', '{"move":"g7g6"}', '{"move":"g6g5"}'],
    )
    ctrl = make_controller(tmp_path, fake_clock, {"white-model": white, "black-model": black})
    try:
        await ctrl.new_game(ai_config("white-model"), ai_config("black-model"), {"total_limit": None, "move_limit": 60})
        await ctrl.start()
        await wait_until(lambda: len(ctrl.history) == 7)
        assert ctrl.active_side == "black"
        assert ctrl.current_move_number == 4
        # Black's move 4 times out -> turn skipped, no fake move.
        fake_clock.advance(61)
        await ctrl._on_tick()
        assert ctrl.timeout_count["black"] == 1
        assert ctrl.current_move_number == 5
        await wait_until(lambda: len(ctrl.history) == 8)
        last = ctrl.history[-1]
        assert last.color == "white" and last.san == "c3"
        assert last.move_number == 5  # White's next move after Black's skipped move 4
        chess_lines = [
            json.loads(line)
            for line in (tmp_path / "logs" / "chess_history.jsonl").read_text().splitlines()
            if line.strip()
        ]
        assert [x["san"] for x in chess_lines] == ["a3", "h6", "a4", "h5", "b3", "g6", "b4", "c3"]
        assert chess_lines[-1]["move_number"] == 5
        assert all(x["side"] != "black" or x["move_number"] != 4 for x in chess_lines)
        timeout_events = [e for e in ctrl.timeout_events if e.get("player") == "black"]
        assert timeout_events and timeout_events[-1]["move_number"] == 4
        # Black's next prompt reports the real next chess move number.
        await wait_until(lambda: len(black.requests) >= 4)
        assert "NEXT CHESS MOVE NUMBER (accounts for skipped turns): 5" in black.requests[-1].user_prompt
        # No fabricated Black move exists in history or PGN.
        assert len(ctrl.history) == 8
        pgn = ctrl.pgn_string()
        assert "5. c3" in pgn
        assert "4... c3" not in pgn
    finally:
        await ctrl.shutdown()


async def test_illegal_move_then_timer_expiry_includes_illegal_notice(tmp_path, fake_clock):
    async def hang(_req):
        await asyncio.Event().wait()

    white = provider_for("white-model", ['{"move":"e2e5"}', hang, '{"move":"e2e4"}'])
    black = provider_for("black-model", ['{"move":"e7e5"}'])
    ctrl = make_controller(tmp_path, fake_clock, {"white-model": white, "black-model": black})
    try:
        await ctrl.new_game(ai_config("white-model"), ai_config("black-model"), {"total_limit": None, "move_limit": 60})
        await ctrl.start()
        await wait_until(lambda: any(e["type"] == "ILLEGAL_MOVE" for e in ctrl.events))
        assert ctrl.active_request is not None
        fake_clock.advance(61)
        await ctrl._on_tick()
        assert ctrl.timeout_count["white"] == 1
        assert ctrl.active_side == "black"
        timeout_payload = [e for e in ctrl.timeout_events if e.get("player") == "white"][-1]
        assert timeout_payload.get("last_illegal_response")
        await wait_until(lambda: len(ctrl.history) == 1)
        await wait_until(lambda: len(white.requests) >= 3)
        prompt = white.requests[-1].user_prompt
        assert "YOUR TIMEOUT NOTICE — READ THIS FIRST" in prompt
        assert "was ILLEGAL and was rejected by the move validator" in prompt
        assert "e2e5" in prompt
        assert "The timer then expired. Your turn was skipped." in prompt
    finally:
        await ctrl.shutdown()
