"""Game controller tests: AI orchestration, undo, clocks, dynamic rules."""
from __future__ import annotations

import asyncio
import json

import pytest

from chess_arena.game import GameController, GameError
from chess_arena.providers.base import ProviderConfig, ProviderError
from chess_arena.reasoning import ReasoningCapabilities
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
    return ScriptedProvider(ProviderConfig(provider="custom", model=model, base_url="http://mock.local/v1"), responses, **kwargs)


async def hang(req):
    await asyncio.Event().wait()


# --------------------------------------------------------------------- AI vs AI
async def test_ai_vs_ai_fools_mate_complete(tmp_path, fake_clock):
    white = provider_for("white-model", ['f2f3', 'g2g4'])
    black = provider_for("black-model", ['e7e5', 'd8h4'])
    ctrl = make_controller(tmp_path, fake_clock, {"white-model": white, "black-model": black})
    try:
        await ctrl.new_game(ai_config("white-model"), ai_config("black-model"), {"total_limit": None, "move_limit": None})
        assert ctrl.mode == "ai_vs_ai" and ctrl.state == "ready"
        await ctrl.start()
        await wait_until(lambda: ctrl.state == "finished")
        assert ctrl.result["winner"] == "black"
        assert ctrl.result["reason"] == "checkmate"
        assert ctrl.result["pgn_result"] == "0-1"
        assert len(ctrl.history) == 4
        assert [r.san for r in ctrl.history] == ["f3", "e5", "g4", "Qh4#"]
        assert ctrl.stats.white.accepted_moves == 2
        assert ctrl.stats.black.accepted_moves == 2
        assert ctrl.stats.white.prompt_tokens == 22
        assert ctrl.stats.white.completion_tokens == 14
        assert ctrl.stats.white.avg_response_ms == pytest.approx(12.5)
        assert ctrl.stats.white.total_thinking_ms == pytest.approx(25.0)
        pgn = ctrl.pgn_string()
        assert "1. f3 e5 2. g4 Qh4#" in pgn
        assert '[Result "0-1"]' in pgn
        state = ctrl.get_state()
        assert state["result"]["result_text"].startswith("Black")
        assert state["legal_moves"] == []
        # AI vs AI: undo and resign are unavailable.
        with pytest.raises(GameError) as exc:
            await ctrl.undo()
        assert exc.value.code == "undo_unavailable"
        with pytest.raises(GameError) as exc2:
            await ctrl.resign("white")
        assert exc2.value.status == 403
    finally:
        await ctrl.shutdown()


async def test_ai_illegal_move_is_rejected_and_retried(tmp_path, fake_clock):
    white = provider_for("white-model")
    black = provider_for("black-model", ['{"move":"e7e4"}', '{"move":"e7e5"}'])
    ctrl = make_controller(tmp_path, fake_clock, {"white-model": white, "black-model": black})
    try:
        await ctrl.new_game({"kind": "human", "display_name": "Human"}, ai_config("black-model"), {"total_limit": None, "move_limit": None})
        await ctrl.start()
        await ctrl.play_human_move("e2e4")
        await wait_until(lambda: len(ctrl.history) == 2 and ctrl.active_side == "white")
        assert [r.san for r in ctrl.history] == ["e4", "e5"]
        assert ctrl.stats.black.illegal_attempts == 1
        assert ctrl.stats.black.retries >= 1
        assert ctrl.stats.black.accepted_moves == 1
        assert len(black.requests) == 2
        retry_prompt = black.requests[1].user_prompt
        assert "YOUR PREVIOUS RESPONSE WAS REJECTED" in retry_prompt
        assert "illegal move" in retry_prompt.lower()
        assert "e7e5" in retry_prompt
        rejected = [e for e in ctrl.events if e["type"] == "move_rejected"]
        assert len(rejected) == 1
        assert rejected[0]["data"]["error_kind"] == "illegal"
        assert rejected[0]["data"]["side"] == "black"
        assert ctrl.engine.fen() != ctrl.history[0].fen_before  # board advanced normally
    finally:
        await ctrl.shutdown()


async def test_ai_parse_failure_retried(tmp_path, fake_clock):
    black = provider_for("black-model", ["I refuse to output JSON", '{"move":"e7e5"}'])
    ctrl = make_controller(tmp_path, fake_clock, {"black-model": black})
    try:
        await ctrl.new_game({"kind": "human"}, ai_config("black-model"), {"total_limit": None, "move_limit": None})
        await ctrl.start()
        await ctrl.play_human_move("e2e4")
        await wait_until(lambda: len(ctrl.history) == 2)
        assert ctrl.stats.black.parsing_failures == 1
        assert ctrl.stats.black.accepted_moves == 1
        assert len(black.requests) == 2
        assert "could not find a move" in black.requests[1].user_prompt
    finally:
        await ctrl.shutdown()


async def test_ai_provider_error_retry_then_success(tmp_path, fake_clock):
    err = ProviderError("temporary upstream failure", category="server", retryable=True)
    black = provider_for("black-model", [err, '{"move":"e7e5"}'])
    ctrl = make_controller(tmp_path, fake_clock, {"black-model": black})
    try:
        await ctrl.new_game({"kind": "human"}, ai_config("black-model"), {"total_limit": None, "move_limit": None})
        await ctrl.start()
        await ctrl.play_human_move("e2e4")
        await wait_until(lambda: len(ctrl.history) == 2)
        assert ctrl.stats.black.provider_errors == 1
        assert ctrl.stats.black.retries >= 1
        assert [r.san for r in ctrl.history] == ["e4", "e5"]
        events = [e["type"] for e in ctrl.events]
        assert "provider_error" in events
        assert ctrl.error_state is None
    finally:
        await ctrl.shutdown()


async def test_unlimited_ai_failure_is_actionable_not_forfeit(tmp_path, fake_clock):
    err = ProviderError("auth rejected", category="auth", retryable=False)
    black = provider_for("black-model", [err])
    ctrl = make_controller(tmp_path, fake_clock, {"black-model": black})
    try:
        await ctrl.new_game({"kind": "human"}, ai_config("black-model"), {"total_limit": None, "move_limit": None})
        await ctrl.start()
        await ctrl.play_human_move("e2e4")
        await wait_until(lambda: ctrl.error_state is not None and (ctrl.ai_task is None or ctrl.ai_task.done()))
        assert ctrl.state == "running"  # no fabricated forfeit
        assert len(ctrl.history) == 1  # board intact
        assert ctrl.result is None
        assert ctrl.get_state()["can_retry_ai"] is True
        assert any(e["type"] == "ai_error" for e in ctrl.events)
        # Pause/resume must not silently retry a failed AI; the error state persists.
        await ctrl.pause()
        await ctrl.resume()
        await asyncio.sleep(0.05)
        assert ctrl.error_state is not None
        assert len(black.requests) == 1
        # Retry succeeds after the provider recovers.
        black.responses.append('{"move":"e7e5"}')
        await ctrl.retry_move()
        await wait_until(lambda: len(ctrl.history) == 2)
        assert ctrl.error_state is None
        assert [r.san for r in ctrl.history] == ["e4", "e5"]
        assert any(e["type"] == "ai_retry_requested" for e in ctrl.events)
    finally:
        await ctrl.shutdown()


async def test_limited_move_time_provider_failure_eventually_times_out(tmp_path, fake_clock):
    err = ProviderError("server down", category="server", retryable=True)
    black = provider_for("black-model", [err, err, err, err, err])
    ctrl = make_controller(tmp_path, fake_clock, {"black-model": black})
    try:
        await ctrl.new_game({"kind": "human"}, ai_config("black-model"), {"total_limit": None, "move_limit": 60})
        await ctrl.start()
        await ctrl.play_human_move("e2e4")
        await wait_until(lambda: ctrl.error_state is not None and (ctrl.ai_task is None or ctrl.ai_task.done()))
        assert ctrl.state == "running"  # clock still runs until deadline
        fake_clock.advance(61)
        await ctrl._on_tick()
        # Move-time expiry skips Black's turn; it never ends the match.
        assert ctrl.state == "running"
        assert ctrl.result is None
        assert ctrl.active_side == "white"
        assert ctrl.timeout_count == {"white": 0, "black": 1}
        assert ctrl.stats.black.timeouts == 1
        assert len(ctrl.history) == 1
        assert any(
            e["type"] == "MOVE_TIMEOUT" and e["data"]["action_taken"] == "TURN_SKIPPED"
            for e in ctrl.events
        )
    finally:
        await ctrl.shutdown()


async def test_hanging_ai_times_out_on_move_deadline(tmp_path, fake_clock):
    black = HangingProvider(ProviderConfig(provider="custom", model="black-model", base_url="http://mock.local/v1"))
    ctrl = make_controller(tmp_path, fake_clock, {"black-model": black})
    try:
        await ctrl.new_game({"kind": "human"}, ai_config("black-model"), {"total_limit": None, "move_limit": 60})
        await ctrl.start()
        await ctrl.play_human_move("e2e4")
        await asyncio.wait_for(black.started.wait(), timeout=1)
        fake_clock.advance(59)
        await ctrl._on_tick()
        assert ctrl.state == "running"
        fake_clock.advance(2)
        await ctrl._on_tick()
        assert ctrl.state == "running"
        assert ctrl.result is None
        assert ctrl.active_side == "white"
        assert ctrl.timeout_count["black"] == 1
        assert ctrl.stats.black.timeouts == 1
        assert len(ctrl.history) == 1  # no fabricated move
        assert ctrl.clocks.remaining_move() == 60  # fresh timer for White
        await wait_until(lambda: black.cancelled >= 1)
    finally:
        await ctrl.shutdown()


# ------------------------------------------------------------------ Human vs AI
async def test_human_vs_ai_move_and_multiple_undo(tmp_path, fake_clock):
    black = provider_for("black-model", ['{"move":"e7e5"}', '{"move":"e7e5"}', '{"move":"d7d5"}'])
    ctrl = make_controller(tmp_path, fake_clock, {"black-model": black})
    try:
        await ctrl.new_game({"kind": "human", "display_name": "Human"}, ai_config("black-model"), {"total_limit": 300, "move_limit": 60})
        assert ctrl.mode == "human_vs_ai" and ctrl.human_side == "white"
        await ctrl.start()
        assert ctrl.active_side == "white"
        await ctrl.play_human_move("e2e4")
        assert ctrl.active_side == "black"
        await wait_until(lambda: len(ctrl.history) == 2 and ctrl.active_side == "white")
        assert [r.san for r in ctrl.history] == ["e4", "e5"]
        fen_after_two = ctrl.engine.fen()

        # Undo a full human+AI pair; move clock restarts fresh, total is not refunded.
        fake_clock.advance(30)
        assert ctrl.clocks.remaining_total() == 270
        res = await ctrl.undo()
        assert res["undone_plies"] == 2
        assert res["undone_moves"] == ["e4", "e5"]
        assert len(ctrl.history) == 0
        assert ctrl.engine.fen() == "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1"
        assert ctrl.active_side == "white"
        assert ctrl.clocks.remaining_total() == 270  # not refunded
        assert ctrl.clocks.remaining_move() == 60  # fresh move clock for new turn
        assert ctrl.undo_count == 1
        undo_events = [e for e in ctrl.events if e["type"] == "undo"]
        assert len(undo_events) == 1
        assert undo_events[0]["data"]["clock_note"]

        # Play two full rounds, then undo twice back to the start.
        await ctrl.play_human_move("e2e4")
        await wait_until(lambda: len(ctrl.history) == 2 and ctrl.active_side == "white")
        await ctrl.play_human_move("d2d4")
        await wait_until(lambda: len(ctrl.history) == 4 and ctrl.active_side == "white")
        assert [r.san for r in ctrl.history] == ["e4", "e5", "d4", "d5"]
        fen_after_four = ctrl.engine.fen()
        assert fen_after_four != fen_after_two

        res = await ctrl.undo()
        assert res["undone_plies"] == 2
        assert [r.san for r in ctrl.history] == ["e4", "e5"]
        assert ctrl.engine.fen() == fen_after_two
        res = await ctrl.undo()
        assert res["undone_plies"] == 2
        assert len(ctrl.history) == 0
        assert ctrl.undo_count == 3
        with pytest.raises(GameError) as exc:
            await ctrl.undo()
        assert exc.value.code == "nothing_to_undo"
    finally:
        await ctrl.shutdown()


async def test_undo_while_ai_thinking_cancels_request(tmp_path, fake_clock):
    black = HangingProvider(ProviderConfig(provider="custom", model="black-model", base_url="http://mock.local/v1"))
    ctrl = make_controller(tmp_path, fake_clock, {"black-model": black})
    try:
        await ctrl.new_game({"kind": "human"}, ai_config("black-model"), {"total_limit": None, "move_limit": None})
        await ctrl.start()
        await ctrl.play_human_move("e2e4")
        await asyncio.wait_for(black.started.wait(), timeout=1)
        assert ctrl.active_side == "black"
        res = await ctrl.undo()
        assert res["undone_plies"] == 1
        assert len(ctrl.history) == 0
        assert ctrl.active_side == "white"
        assert ctrl.error_state is None
        await wait_until(lambda: black.cancelled >= 1)
        await asyncio.sleep(0.05)
        assert ctrl.engine.fen() == "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1"
        assert len(ctrl.history) == 0
    finally:
        await ctrl.shutdown()


async def test_human_illegal_and_wrong_turn_moves_rejected(tmp_path, fake_clock):
    black = provider_for("black-model", ['{"move":"e7e5"}'])
    ctrl = make_controller(tmp_path, fake_clock, {"black-model": black})
    try:
        await ctrl.new_game({"kind": "human"}, ai_config("black-model"), {"total_limit": None, "move_limit": None})
        await ctrl.start()
        fen = ctrl.engine.fen()
        with pytest.raises(GameError) as exc:
            await ctrl.play_human_move("e2e5")
        assert exc.value.code == "illegal_move" and exc.value.status == 400
        with pytest.raises(GameError) as exc2:
            await ctrl.play_human_move("e7e5")  # black piece on white's turn
        assert exc2.value.code == "illegal_move"
        assert ctrl.engine.fen() == fen
        assert len(ctrl.history) == 0
        # Rejected attempts are recorded.
        assert any(e["type"] == "move_rejected" for e in ctrl.events)
        # Legal move then wrong-turn attempt.
        await ctrl.play_human_move("e2e4")
        with pytest.raises(GameError) as exc3:
            await ctrl.play_human_move("d2d4")  # AI's turn now
        assert exc3.value.code in ("not_your_turn", "illegal_move")
        await wait_until(lambda: len(ctrl.history) == 2)
    finally:
        await ctrl.shutdown()


async def test_human_move_forbidden_in_ai_vs_ai(tmp_path, fake_clock):
    white = HangingProvider(ProviderConfig(provider="custom", model="white-model", base_url="http://mock.local/v1"))
    black = provider_for("black-model")
    ctrl = make_controller(tmp_path, fake_clock, {"white-model": white, "black-model": black})
    try:
        await ctrl.new_game(ai_config("white-model"), ai_config("black-model"), {"total_limit": None, "move_limit": None})
        await ctrl.start()
        with pytest.raises(GameError) as exc:
            await ctrl.play_human_move("e2e4")
        assert exc.value.status == 403
    finally:
        await ctrl.shutdown()


async def test_human_timeout_loses_on_time(tmp_path, fake_clock):
    black = provider_for("black-model")
    ctrl = make_controller(tmp_path, fake_clock, {"black-model": black})
    try:
        await ctrl.new_game({"kind": "human"}, ai_config("black-model"), {"total_limit": None, "move_limit": 30})
        await ctrl.start()
        fake_clock.advance(31)
        await ctrl._on_tick()
        assert ctrl.state == "running"
        assert ctrl.result is None
        assert ctrl.active_side == "black"
        assert ctrl.timeout_count["white"] == 1
        assert ctrl.stats.white.timeouts == 1
        assert len(ctrl.history) == 0
        assert ctrl.clocks.remaining_move() == 30
    finally:
        await ctrl.shutdown()


async def test_resign_and_undo_reopens_finished_game(tmp_path, fake_clock):
    black = provider_for("black-model", ['{"move":"e7e5"}'])
    ctrl = make_controller(tmp_path, fake_clock, {"black-model": black})
    try:
        await ctrl.new_game({"kind": "human"}, ai_config("black-model"), {"total_limit": None, "move_limit": None})
        await ctrl.start()
        await ctrl.play_human_move("e2e4")
        await wait_until(lambda: len(ctrl.history) == 2)
        await ctrl.resign("white")
        assert ctrl.state == "finished"
        assert ctrl.result["winner"] == "black"
        assert ctrl.result["reason"] == "resign"
        assert ctrl.get_state()["can_undo"] is True
        # Undo after finish reopens the game and removes the human's last move + reply.
        res = await ctrl.undo()
        assert res["undone_plies"] == 2
        assert ctrl.state == "running"
        assert ctrl.result is None
        assert len(ctrl.history) == 0
        assert ctrl.active_side == "white"
    finally:
        await ctrl.shutdown()


# ------------------------------------------------------------------- total time
async def test_total_time_expiry_capture_count_win(tmp_path, fake_clock):
    black = provider_for("black-model", ['{"move":"d7d5"}', hang])
    ctrl = make_controller(tmp_path, fake_clock, {"black-model": black})
    try:
        await ctrl.new_game({"kind": "human"}, ai_config("black-model"), {"total_limit": 100, "move_limit": None})
        await ctrl.start()
        await ctrl.play_human_move("e2e4")
        await wait_until(lambda: len(ctrl.history) == 2 and ctrl.active_side == "white")
        await ctrl.play_human_move("e4d5")  # white captures one pawn
        await wait_until(lambda: ctrl.active_request is not None and ctrl.active_side == "black")
        assert ctrl.stats.white.captures == 1
        fake_clock.advance(101)
        await ctrl._on_tick()
        assert ctrl.state == "finished"
        assert ctrl.result["winner"] == "white"
        assert ctrl.result["reason"] == "timeout_total_capture"
        assert ctrl.result["captured"]["white_count"] == 1
        assert ctrl.result["captured"]["black_count"] == 0
        assert "White: 1, Black: 0" in ctrl.result["detail"]
        timeout_events = [e for e in ctrl.events if e["type"] == "timeout"]
        assert timeout_events[-1]["data"]["channel"] == "total"
    finally:
        await ctrl.shutdown()


async def test_total_time_expiry_equal_captures_is_draw(tmp_path, fake_clock):
    black = provider_for("black-model", ['{"move":"e7e5"}', hang])
    ctrl = make_controller(tmp_path, fake_clock, {"black-model": black})
    try:
        await ctrl.new_game({"kind": "human"}, ai_config("black-model"), {"total_limit": 100, "move_limit": None})
        await ctrl.start()
        await ctrl.play_human_move("e2e4")
        await wait_until(lambda: len(ctrl.history) == 2 and ctrl.active_side == "white")
        await ctrl.play_human_move("g1f3")
        await wait_until(lambda: ctrl.active_request is not None and ctrl.active_side == "black")
        fake_clock.advance(101)
        await ctrl._on_tick()
        assert ctrl.state == "finished"
        assert ctrl.result["winner"] is None
        assert ctrl.result["reason"] == "timeout_total_capture"
        assert ctrl.result["is_draw"] is True
    finally:
        await ctrl.shutdown()


# ------------------------------------------------------------- dynamic clocks
async def test_dynamic_total_increase_preserves_elapsed_and_resubmits_ai(tmp_path, fake_clock):
    white = HangingFirstProvider(
        ProviderConfig(provider="custom", model="white-model", base_url="http://mock.local/v1"),
        ['{"move":"e2e4"}', hang],
    )
    black = provider_for("black-model", ['{"move":"e7e5"}', hang])
    ctrl = make_controller(tmp_path, fake_clock, {"white-model": white, "black-model": black})
    try:
        await ctrl.new_game(ai_config("white-model"), ai_config("black-model"), {"total_limit": 1800, "move_limit": None})
        await ctrl.start()
        await asyncio.wait_for(white.first_started.wait(), timeout=1)
        fake_clock.advance(1200)  # 20 minutes elapsed of 30 minute limit
        state = await ctrl.update_clock(3600, None)
        assert state["clock"]["remaining_total"] == pytest.approx(2400)
        assert state["clock"]["elapsed_total"] == pytest.approx(1200)
        await wait_until(lambda: len(ctrl.history) >= 1)
        assert len(white.requests) >= 2
        prompt = white.requests[1].user_prompt
        assert "total time limit changed from 30m to 1h" in prompt
        assert "remaining total time is now 40m" in prompt
        assert "NOTICE: Your previous in-flight response was cancelled" in prompt
        assert any("total time limit changed from 30m to 1h" in rc for rc in ctrl.rule_changes)
        changed = [e for e in ctrl.events if e["type"] == "clock_changed"]
        assert changed and changed[-1]["data"]["elapsed_total_preserved"] == pytest.approx(1200)
        assert ctrl.history[0].san == "e4"
    finally:
        await ctrl.shutdown()


async def test_dynamic_total_decrease_already_expired_ends_match_immediately(tmp_path, fake_clock):
    white = HangingProvider(ProviderConfig(provider="custom", model="white-model", base_url="http://mock.local/v1"))
    black = HangingProvider(ProviderConfig(provider="custom", model="black-model", base_url="http://mock.local/v1"))
    ctrl = make_controller(tmp_path, fake_clock, {"white-model": white, "black-model": black})
    try:
        await ctrl.new_game(ai_config("white-model"), ai_config("black-model"), {"total_limit": 100, "move_limit": None})
        await ctrl.start()
        fake_clock.advance(150)
        state = await ctrl.update_clock(120, None)
        assert state["state"] == "finished"
        assert state["result"]["reason"] == "timeout_total_capture"
        assert state["result"]["winner"] is None
    finally:
        await ctrl.shutdown()


async def test_changing_move_time_below_elapsed_times_out_immediately(tmp_path, fake_clock):
    white = HangingProvider(ProviderConfig(provider="custom", model="white-model", base_url="http://mock.local/v1"))
    black = provider_for("black-model", ['{"move":"e7e5"}'])
    ctrl = make_controller(tmp_path, fake_clock, {"white-model": white, "black-model": black})
    try:
        await ctrl.new_game(ai_config("white-model"), ai_config("black-model"), {"total_limit": None, "move_limit": 60})
        await ctrl.start()
        await asyncio.wait_for(white.started.wait(), timeout=1)
        fake_clock.advance(40)
        state = await ctrl.update_clock(None, 30)
        assert state["state"] == "running" and state["result"] is None
        assert state["active_side"] == "black"
        assert ctrl.timeout_count["white"] == 1
        assert ctrl.stats.white.timeouts == 1
        await wait_until(lambda: len(ctrl.history) == 1)
        assert ctrl.history[0].san == "e5"
    finally:
        await ctrl.shutdown()


async def test_one_fourth_rule_enforced_on_new_game_and_update(tmp_path, fake_clock):
    white = HangingProvider(ProviderConfig(provider="custom", model="white-model", base_url="http://mock.local/v1"))
    black = provider_for("black-model")
    ctrl = make_controller(tmp_path, fake_clock, {"white-model": white, "black-model": black})
    try:
        with pytest.raises(GameError) as exc:
            await ctrl.new_game(ai_config("white-model"), ai_config("black-model"), {"total_limit": 600, "move_limit": 151})
        assert exc.value.code == "invalid_config" and exc.value.status == 422
        assert "one fourth" in exc.value.message

        await ctrl.new_game(ai_config("white-model"), ai_config("black-model"), {"total_limit": 600, "move_limit": 150})
        await ctrl.start()
        with pytest.raises(GameError) as exc2:
            await ctrl.update_clock(600, 151)
        assert exc2.value.code == "invalid_config"
        assert ctrl.clocks.move_limit == 150  # unchanged on rejected update
    finally:
        await ctrl.shutdown()


async def test_switch_clock_modes_mid_game(tmp_path, fake_clock):
    black = provider_for("black-model", ['{"move":"e7e5"}'])
    ctrl = make_controller(tmp_path, fake_clock, {"black-model": black})
    try:
        await ctrl.new_game({"kind": "human"}, ai_config("black-model"), {"total_limit": None, "move_limit": None})
        await ctrl.start()
        await ctrl.play_human_move("e2e4")
        await wait_until(lambda: len(ctrl.history) == 2 and ctrl.active_side == "white")
        state = await ctrl.update_clock(600, 150)
        assert state["clock"]["mode"] == 4
        assert state["clock"]["remaining_total"] == pytest.approx(600)
        assert state["clock"]["remaining_move"] == pytest.approx(150)
        state = await ctrl.update_clock(None, None)
        assert state["clock"]["mode"] == 1
        assert state["clock"]["remaining_total"] is None
        assert state["clock"]["remaining_move"] is None
        assert state["state"] == "running"
        assert len(ctrl.rule_changes) == 2
    finally:
        await ctrl.shutdown()


async def test_invalid_new_game_config_keeps_existing_match_intact(tmp_path, fake_clock):
    white = HangingProvider(ProviderConfig(provider="custom", model="white-model", base_url="http://mock.local/v1"))
    black = provider_for("black-model")
    ctrl = make_controller(tmp_path, fake_clock, {"white-model": white, "black-model": black})
    try:
        await ctrl.new_game(ai_config("white-model"), ai_config("black-model"), {"total_limit": None, "move_limit": None})
        await ctrl.start()
        await asyncio.wait_for(white.started.wait(), timeout=1)
        original_id = ctrl.match_id
        # Invalid replacement configuration must not tear down the running match.
        with pytest.raises(GameError):
            await ctrl.new_game({"kind": "human"}, {"kind": "human"}, {})
        assert ctrl.state == "running"
        assert ctrl.match_id == original_id
        assert ctrl.ai_task is not None and not ctrl.ai_task.done()
        with pytest.raises(GameError):
            await ctrl.new_game(
                ai_config("white-model"), ai_config("black-model"), {"total_limit": 600, "move_limit": 200}
            )
        assert ctrl.state == "running" and ctrl.match_id == original_id
    finally:
        await ctrl.shutdown()


# ------------------------------------------------- reasoning effort mid-game
async def test_change_reasoning_effort_mid_game_resubmits_in_flight(tmp_path, fake_clock):
    white = HangingFirstProvider(
        ProviderConfig(provider="custom", model="white-model", base_url="http://mock.local/v1"),
        ['{"move":"e2e4"}'],
    )
    black = provider_for("black-model", ['{"move":"e7e5"}'])
    ctrl = make_controller(tmp_path, fake_clock, {"white-model": white, "black-model": black})
    try:
        await ctrl.new_game(
            ai_config("white-model", reasoning_effort="low"),
            ai_config("black-model"),
            {"total_limit": None, "move_limit": None},
        )
        await ctrl.start()
        await asyncio.wait_for(white.first_started.wait(), timeout=1)
        state = await ctrl.update_reasoning("white", "high")
        assert state["players"]["white"]["reasoning_effort"] == "high"
        assert state["stats"]["white"]["reasoning_effort"] == "high"
        await wait_until(lambda: len(ctrl.history) >= 1)
        assert len(white.requests) >= 2
        assert white.requests[1].reasoning_effort == "high"
        assert "Reasoning effort change: White switched from low to high" in white.requests[1].user_prompt
        assert any(e["type"] == "reasoning_changed" for e in ctrl.events)
        with pytest.raises(GameError) as exc:
            await ctrl.update_reasoning("white", "max")  # caps only allow low/medium/high
        assert exc.value.code == "invalid_config" and exc.value.status == 422
        assert ctrl.configs["white"].reasoning_effort == "high"
    finally:
        await ctrl.shutdown()


# ------------------------------------------------------- reviews & match memory
async def test_reviews_after_game_and_previous_match_memory(tmp_path, fake_clock):
    white = provider_for(
        "white-model",
        [
            '{"move":"f2f3","chat":"good luck"}',
            '{"move":"g2g4"}',
            "White final review: I blundered on move 2. Good game.",
            '{"move":"e2e4"}',
        ],
    )
    black = provider_for(
        "black-model",
        [
            '{"move":"e7e5"}',
            '{"move":"d8h4"}',
            "Black final review: Thanks for the game, you played well.",
            '{"move":"e7e5"}',
        ],
    )
    ctrl = make_controller(tmp_path, fake_clock, {"white-model": white, "black-model": black})
    try:
        await ctrl.new_game(ai_config("white-model"), ai_config("black-model"), {"total_limit": None, "move_limit": None})
        await ctrl.start()
        await wait_until(lambda: ctrl.state == "finished")
        await wait_until(lambda: len(ctrl.reviews) == 2)
        assert ctrl.reviews[0]["side"] == "white" and "blundered" in ctrl.reviews[0]["text"]
        assert ctrl.reviews[1]["side"] == "black" and "Thanks" in ctrl.reviews[1]["text"]
        assert len(white.requests) == 3 and len(black.requests) == 3
        review_prompt_black = black.requests[2].user_prompt
        assert "FINAL REVIEW REQUEST" in review_prompt_black
        assert "Your opponent's final review" in review_prompt_black and "blundered" in review_prompt_black
        state = ctrl.get_state()
        assert len(state["reviews"]) == 2
        assert state["history_count"] >= 1
        assert any(e["type"] == "review" for e in ctrl.events)
        saved = ctrl.storage.load_match_history()
        last = saved[-1]
        assert last["result"]["reason"] == "checkmate" and last["moves"] == ["f3", "e5", "g4", "Qh4#"]
        assert len(last["reviews"]) == 2

        # New game: first prompt of both AIs includes the previous match summary.
        await ctrl.new_game(ai_config("white-model"), ai_config("black-model"), {"total_limit": None, "move_limit": None})
        await ctrl.start()
        await wait_until(lambda: len(white.requests) >= 4)
        mem_prompt = white.requests[3].user_prompt
        assert "PREVIOUS MATCH MEMORY" in mem_prompt
        assert "wins by checkmate" in mem_prompt
        assert "f3 e5 g4 Qh4#" in mem_prompt
        assert "White final review" in mem_prompt
        assert "Outcome for you: you LOST" in mem_prompt
        await wait_until(lambda: len(black.requests) >= 4)
        assert "PREVIOUS MATCH MEMORY" in black.requests[3].user_prompt
        assert "Outcome for you: you WON" in black.requests[3].user_prompt
    finally:
        await ctrl.shutdown()


async def test_human_vs_ai_final_review_visible(tmp_path, fake_clock):
    black = provider_for(
        "black-model",
        ['{"move":"e7e5"}', "Thanks for playing — you resigned too early."],
    )
    ctrl = make_controller(tmp_path, fake_clock, {"black-model": black})
    try:
        await ctrl.new_game({"kind": "human"}, ai_config("black-model"), {"total_limit": None, "move_limit": None})
        await ctrl.start()
        await ctrl.play_human_move("e2e4")
        await wait_until(lambda: len(ctrl.history) == 2)
        await ctrl.resign("white")
        await wait_until(lambda: len(ctrl.reviews) == 1)
        assert ctrl.reviews[0]["side"] == "black" and "resigned" in ctrl.reviews[0]["text"]
        state = ctrl.get_state()
        assert state["reviews"][0]["model"] == "black-model"
        assert len(black.requests) == 2
        assert "FINAL REVIEW REQUEST" in black.requests[1].user_prompt
        assert any(e["type"] == "review" for e in ctrl.events)
    finally:
        await ctrl.shutdown()


# ---------------------------------------------------------------- table talk
async def test_ai_chat_recorded_visible_and_in_next_prompt(tmp_path, fake_clock):
    white = provider_for(
        "white-model",
        ['{"move":"e2e4","chat":"good luck"}', '{"move":"g1f3","chat":"nice move"}'],
    )
    black = provider_for("black-model", ['{"move":"e7e5","chat":"you too"}'])
    ctrl = make_controller(tmp_path, fake_clock, {"white-model": white, "black-model": black})
    try:
        await ctrl.new_game(ai_config("white-model"), ai_config("black-model"), {"total_limit": None, "move_limit": None})
        await ctrl.start()
        await wait_until(lambda: len(ctrl.chat) >= 3)
        assert [m["text"] for m in ctrl.chat] == ["good luck", "you too", "nice move"]
        assert ctrl.chat[0]["side"] == "white" and ctrl.chat[1]["side"] == "black"
        assert "10 words" in black.requests[0].system_prompt.lower()
        prompt_b = black.requests[0].user_prompt
        assert "TABLE TALK" in prompt_b and "White: good luck" in prompt_b
        prompt_w2 = white.requests[1].user_prompt
        assert "Black: you too" in prompt_w2
        state = ctrl.get_state()
        assert [m["text"] for m in state["chat"]] == ["good luck", "you too", "nice move"]
        assert len([e for e in ctrl.events if e["type"] == "chat"]) == 3
    finally:
        await ctrl.shutdown()


async def test_human_chat_validation_and_ai_notification(tmp_path, fake_clock):
    black = provider_for("black-model", ['{"move":"e7e5"}'])
    ctrl = make_controller(tmp_path, fake_clock, {"black-model": black})
    try:
        await ctrl.new_game({"kind": "human"}, ai_config("black-model"), {"total_limit": None, "move_limit": None})
        await ctrl.start()
        with pytest.raises(GameError) as exc_h:
            await ctrl.update_reasoning("white", "high")
        assert exc_h.value.status == 409
        await ctrl.play_human_move("e2e4")
        await wait_until(lambda: len(ctrl.history) == 2 and ctrl.active_side == "white")
        with pytest.raises(GameError) as exc:
            await ctrl.add_human_chat("one two three four five six seven eight nine ten eleven")
        assert exc.value.code == "invalid_config" and exc.value.status == 422
        assert ctrl.chat == []
        state = await ctrl.add_human_chat("nice move")
        assert state["chat"][-1]["side"] == "human" and state["chat"][-1]["text"] == "nice move"
        assert state["chat"][-1]["author"] == "Human"
        await ctrl.play_human_move("g1f3")
        await wait_until(lambda: len(black.requests) >= 2)
        prompt = black.requests[1].user_prompt
        assert "TABLE TALK" in prompt and "Human: nice move" in prompt
        assert any(e["type"] == "chat" for e in ctrl.events)
    finally:
        await ctrl.shutdown()


# ------------------------------------------------------- mid-game player swap
async def test_swap_player_mid_game_cancels_inflight_and_uses_new_model(tmp_path, fake_clock):
    black_hang = HangingProvider(ProviderConfig(provider="custom", model="black-model", base_url="http://mock.local/v1"))
    black2 = provider_for("black2-model", ['{"move":"e7e5","comment":"Swapped in."}'])
    ctrl = make_controller(tmp_path, fake_clock, {"black-model": black_hang, "black2-model": black2})
    try:
        await ctrl.new_game({"kind": "human"}, ai_config("black-model"), {"total_limit": None, "move_limit": None})
        await ctrl.start()
        await ctrl.play_human_move("e2e4")
        await asyncio.wait_for(black_hang.started.wait(), timeout=1)
        state = await ctrl.swap_player(
            "black",
            {"provider": "custom", "base_url": "http://mock.local/v1", "model": "black2-model", "reasoning_effort": "auto", "api_key": ""},
        )
        assert state["players"]["black"]["model"] == "black2-model"
        assert state["players"]["black"]["provider"] == "custom"
        await wait_until(lambda: len(ctrl.history) == 2)
        assert [r.san for r in ctrl.history] == ["e4", "e5"]
        assert ctrl.stats.black.model == "black2-model"
        assert ctrl.stats.black.accepted_moves == 1
        await wait_until(lambda: black_hang.cancelled >= 1)
        assert len(black2.requests) == 1
        prompt = black2.requests[0].user_prompt
        assert "player configuration changed mid-match" in prompt
        assert "NOTICE: Your previous in-flight response was cancelled" in prompt
        assert any("Player config change: Black switched from" in rc for rc in ctrl.rule_changes)
        assert any(e["type"] == "player_changed" for e in ctrl.events)
        # Board history is untouched by the swap itself (only the new move was appended).
        assert ctrl.history[0].san == "e4" and ctrl.history[0].actor == "human"
    finally:
        await ctrl.shutdown()


async def test_swap_player_accepts_partial_updates_and_switches_provider_type(tmp_path, fake_clock):
    black = provider_for("black-model", ['{"move":"e7e5"}'])
    black_colab = ScriptedProvider(
        ProviderConfig(provider="colab", model="colab-model", base_url="https://tunnel.example"),
        ['{"move":"e7e5"}'],
        models=["colab-model"],
    )
    ctrl = make_controller(tmp_path, fake_clock, {"black-model": black, "colab-model": black_colab})
    try:
        await ctrl.new_game({"kind": "human"}, ai_config("black-model", api_key="sk-old-key-12345678"), {"total_limit": None, "move_limit": None})
        await ctrl.start()
        # Switch provider type: API-like custom -> colab tunnel; old API key must not leak to the new provider.
        state = await ctrl.swap_player(
            "black",
            {"provider": "colab", "base_url": "https://tunnel.example", "model": "colab-model", "reasoning_effort": "auto"},
        )
        assert state["players"]["black"]["provider"] == "colab"
        assert state["players"]["black"]["model"] == "colab-model"
        assert ctrl.configs["black"].api_key == ""
        assert ctrl.providers["black"] is black_colab
        # Partial update: only change reasoning effort; model/base/key stay.
        state2 = await ctrl.swap_player("black", {"reasoning_effort": "high"})
        assert state2["players"]["black"]["reasoning_effort"] == "high"
        assert state2["players"]["black"]["model"] == "colab-model"
        await ctrl.play_human_move("e2e4")
        await wait_until(lambda: len(ctrl.history) == 2)
        assert [r.san for r in ctrl.history] == ["e4", "e5"]
    finally:
        await ctrl.shutdown()


async def test_swap_player_invalid_keeps_old_provider(tmp_path, fake_clock):
    black = provider_for("black-model", ['{"move":"e7e5"}'])
    ctrl = make_controller(tmp_path, fake_clock, {"black-model": black})
    try:
        await ctrl.new_game({"kind": "human"}, ai_config("black-model"), {"total_limit": None, "move_limit": None})
        await ctrl.start()
        with pytest.raises(GameError) as exc:
            await ctrl.swap_player(
                "black",
                {"provider": "custom", "base_url": "http://mock.local/v1", "model": "missing-model", "reasoning_effort": "auto"},
            )
        assert exc.value.code == "invalid_config"
        assert ctrl.configs["black"].model == "black-model"
        assert ctrl.providers["black"] is black
        assert ctrl.state == "running"
        with pytest.raises(GameError) as exc2:
            await ctrl.swap_player("white", {"provider": "custom", "base_url": "http://mock.local/v1", "model": "x"})
        assert exc2.value.status == 409
    finally:
        await ctrl.shutdown()


# ------------------------------------------------------------- pause / resume
async def test_pause_resume_freezes_clock_and_restarts_ai(tmp_path, fake_clock):
    white = HangingFirstProvider(
        ProviderConfig(provider="custom", model="white-model", base_url="http://mock.local/v1"),
        ['{"move":"e2e4"}', hang],
    )
    black = provider_for("black-model", ['{"move":"e7e5"}', hang])
    ctrl = make_controller(tmp_path, fake_clock, {"white-model": white, "black-model": black})
    try:
        await ctrl.new_game(ai_config("white-model"), ai_config("black-model"), {"total_limit": 300, "move_limit": 60})
        await ctrl.start()
        await asyncio.wait_for(white.first_started.wait(), timeout=1)
        fake_clock.advance(10)
        state = await ctrl.pause()
        assert state["state"] == "paused"
        assert ctrl.clocks.paused
        assert ctrl.active_request is None
        fake_clock.advance(100)
        assert ctrl.clocks.elapsed_total() == pytest.approx(10)
        assert ctrl.clocks.remaining_total() == pytest.approx(290)
        state = await ctrl.resume()
        assert state["state"] == "running"
        await wait_until(lambda: len(ctrl.history) >= 2)
        assert white.calls >= 2
        assert [r.san for r in ctrl.history[:2]] == ["e4", "e5"]
        assert ctrl.clocks.elapsed_total() == pytest.approx(10)
        assert any(e["type"] == "game_paused" for e in ctrl.events)
        assert any(e["type"] == "game_resumed" for e in ctrl.events)
    finally:
        await ctrl.shutdown()


# --------------------------------------------------------------- stale response
async def test_late_response_after_pause_is_ignored(tmp_path, fake_clock):
    stubborn = StubbornProvider(ProviderConfig(provider="custom", model="white-model", base_url="http://mock.local/v1"), '{"move":"e2e4"}')
    black = provider_for("black-model")
    ctrl = make_controller(tmp_path, fake_clock, {"white-model": stubborn, "black-model": black})
    try:
        await ctrl.new_game(ai_config("white-model"), ai_config("black-model"), {"total_limit": None, "move_limit": None})
        await ctrl.start()
        await asyncio.wait_for(stubborn.started.wait(), timeout=1)
        await ctrl.pause()
        # The stubborn provider ignores cancellation and returns a late response.
        stubborn.release.set()
        await asyncio.sleep(0.1)
        assert len(ctrl.history) == 0
        assert ctrl.engine.fen() == "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1"
        assert ctrl.state == "paused"
        assert any(e["type"] == "stale_response_ignored" for e in ctrl.events)
    finally:
        await ctrl.shutdown()


# ------------------------------------------------- human-only warning milestones (new1)
async def test_time_warning_does_not_interrupt_ai_generation_or_prompt(tmp_path, fake_clock):
    white = HangingProvider(ProviderConfig(provider="custom", model="white-model", base_url="http://mock.local/v1"))
    black = provider_for("black-model")
    ctrl = make_controller(tmp_path, fake_clock, {"white-model": white, "black-model": black})
    try:
        await ctrl.new_game(ai_config("white-model"), ai_config("black-model"), {"total_limit": None, "move_limit": 120})
        await ctrl.start()
        await asyncio.wait_for(white.started.wait(), timeout=1)
        initial_prompt = white.requests[0].user_prompt
        assert initial_prompt.count("YOUR TIME BUDGET FOR THIS MOVE") == 1
        # Cross the 60s and 30s human milestones while generation is active.
        fake_clock.advance(60)  # 60s remain -> 60s milestone
        await ctrl._on_tick()
        fake_clock.advance(30)  # 30s remain -> 30s milestone
        await ctrl._on_tick()
        await asyncio.sleep(0.05)
        # No cancellation, no resubmit, no extra prompt, one budget block only.
        assert len(white.requests) == 1
        assert ctrl.active_request is not None and not ctrl.active_request.task.done()
        assert ctrl.ai_task is not None and not ctrl.ai_task.done()
        assert "TIME WARNING" not in white.requests[0].user_prompt
        assert white.requests[0].user_prompt == initial_prompt
        warn_events = [e for e in ctrl.events if e["type"] == "time_warning"]
        assert [e["data"]["threshold_seconds"] for e in warn_events] == [60.0, 30.0]
        assert all(e["data"]["event"] == "TIME_WARNING" for e in warn_events)
        assert all(e["data"].get("event_id") for e in warn_events)
        # Exactly once per milestone (tick again below threshold -> no duplicates).
        fake_clock.advance(5)
        await ctrl._on_tick()
        assert len([e for e in ctrl.events if e["type"] == "time_warning"]) == 2
    finally:
        await ctrl.shutdown()


async def test_stall_warning_in_unlimited_mode_does_not_forfeit(tmp_path, fake_clock):
    white = HangingProvider(ProviderConfig(provider="custom", model="white-model", base_url="http://mock.local/v1"))
    black = provider_for("black-model")
    ctrl = make_controller(
        tmp_path,
        fake_clock,
        {"white-model": white, "black-model": black},
        stall_warn_seconds=50,
    )
    try:
        await ctrl.new_game(ai_config("white-model"), ai_config("black-model"), {"total_limit": None, "move_limit": None})
        await ctrl.start()
        await asyncio.wait_for(white.started.wait(), timeout=1)
        fake_clock.advance(60)
        await ctrl._on_tick()
        assert ctrl.state == "running"
        assert ctrl.result is None
        assert ctrl.error_state is None
        assert any(e["type"] == "stall_warning" for e in ctrl.events)
    finally:
        await ctrl.shutdown()
