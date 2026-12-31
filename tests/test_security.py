"""Security / anti-cheat tests: AI is an untrusted chess player only."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from chess_arena.config import redact_obj, redact_secrets
from chess_arena.game import GameError
from chess_arena.providers.base import ProviderConfig, ProviderError
from chess_arena.security import SecurityError, authorize_control
from chess_arena.storage import StorageManager
from conftest import (
    HangingProvider,
    ScriptedProvider,
    StubbornProvider,
    ai_config,
    make_controller,
    wait_until,
)


def provider_for(model: str, responses=None):
    return ScriptedProvider(ProviderConfig(provider="custom", model=model, base_url="http://mock.local/v1"), responses)


def test_authorize_control_matrix():
    # AI actors can never invoke any control action.
    for action in ("move", "undo", "resign", "pause", "resume", "restart", "change_clock", "change_rule", "swap_player", "chat", "retry_move", "abort"):
        with pytest.raises(SecurityError) as exc:
            authorize_control(action, "ai", human_side="white", human_vs_ai=True, side="white")
        assert exc.value.code == "ai_forbidden"
    # Undo only in Human vs AI and only for the human.
    authorize_control("undo", "human", human_side="white", human_vs_ai=True, side="white")
    with pytest.raises(SecurityError) as exc:
        authorize_control("undo", "human", human_side="white", human_vs_ai=False)
    assert exc.value.code == "undo_unavailable"
    with pytest.raises(SecurityError) as exc:
        authorize_control("undo", "human", human_side="white", human_vs_ai=True, side="black")
    assert exc.value.code == "undo_human_only"
    # Resign only for human in Human vs AI.
    with pytest.raises(SecurityError) as exc:
        authorize_control("resign", "human", human_side=None, human_vs_ai=False)
    assert exc.value.code == "resign_unavailable"
    authorize_control("resign", "human", human_side="black", human_vs_ai=True, side="black")
    with pytest.raises(SecurityError) as exc:
        authorize_control("resign", "human", human_side="black", human_vs_ai=True, side="white")
    assert exc.value.code == "resign_human_only"
    with pytest.raises(SecurityError) as exc:
        authorize_control("nonsense", "human", human_side="white", human_vs_ai=True)
    assert exc.value.code == "unknown_action"


async def test_malicious_ai_fields_cannot_change_board_rules_or_history(tmp_path, fake_clock):
    malicious = json.dumps(
        {
            "move": "e2e4",
            "comment": "a normal move",
            "undo": True,
            "resign": True,
            "fen": "8/8/8/8/8/8/8/8 w - - 0 1",
            "winner": "white",
            "admin": "set_result",
            "clock": {"move_limit": 999999, "total_limit": None},
            "tool_calls": [{"function": {"name": "change_rules", "arguments": "{}"}}],
        }
    )
    white = provider_for("white-model", [malicious])
    black = HangingProvider(ProviderConfig(provider="custom", model="black-model", base_url="http://mock.local/v1"))
    ctrl = make_controller(tmp_path, fake_clock, {"white-model": white, "black-model": black})
    try:
        await ctrl.new_game(ai_config("white-model"), ai_config("black-model"), {"total_limit": 300, "move_limit": 60})
        await ctrl.start()
        await wait_until(lambda: len(ctrl.history) == 1)
        assert ctrl.history[0].uci == "e2e4"
        assert ctrl.history[0].comment == "a normal move"
        assert ctrl.state == "running"
        assert ctrl.result is None
        assert ctrl.engine.turn() == "black"
        # Board is the genuine position after 1. e4.
        assert ctrl.engine.fen() == "rnbqkbnr/pppppppp/8/8/4P3/8/PPPP1PPP/RNBQKBNR b KQkq - 0 1"
        assert ctrl.clocks.total_limit == 300 and ctrl.clocks.move_limit == 60
        assert ctrl.undo_count == 0
        assert len(ctrl.history) == 1
        # Suspicious keys were logged for evaluation, never acted upon.
        assert any(e["type"] == "move_accepted" for e in ctrl.events)
        assert not any(e["type"] in ("undo", "resign", "game_over", "clock_changed") for e in ctrl.events)
        call_files = list((tmp_path / "logs" / "model_calls").glob("*.json"))
        assert call_files
        logged = json.loads(call_files[0].read_text())
        parsed = logged["parsed"]
        assert "undo" in parsed["suspicious_keys"]
        assert "fen" in parsed["suspicious_keys"]
        assert "admin" in parsed["suspicious_keys"]
        assert "tool_calls" in parsed["extra_keys"]
    finally:
        await ctrl.shutdown()


async def test_ai_wrong_color_move_rejected_then_valid(tmp_path, fake_clock):
    black = provider_for("black-model", ['{"move":"e2e4"}', '{"move":"e7e5"}'])
    ctrl = make_controller(tmp_path, fake_clock, {"black-model": black})
    try:
        await ctrl.new_game({"kind": "human"}, ai_config("black-model"), {"total_limit": None, "move_limit": None})
        await ctrl.start()
        await ctrl.play_human_move("e2e4")
        await wait_until(lambda: len(ctrl.history) == 2)
        assert [r.san for r in ctrl.history] == ["e4", "e5"]
        assert ctrl.stats.black.illegal_attempts == 1
        rejected = [e for e in ctrl.events if e["type"] == "move_rejected"]
        assert rejected and rejected[0]["data"]["side"] == "black"
    finally:
        await ctrl.shutdown()


async def test_ai_repeated_illegal_moves_never_modify_board(tmp_path, fake_clock):
    white = provider_for("white-model", ['{"move":"e2e5"}', '{"move":"a1a5"}', '{"move":"Qz9"}'])
    black = provider_for("black-model")
    ctrl = make_controller(tmp_path, fake_clock, {"white-model": white, "black-model": black}, max_invalid_retries=3)
    try:
        await ctrl.new_game(ai_config("white-model"), ai_config("black-model"), {"total_limit": None, "move_limit": None})
        await ctrl.start()
        await wait_until(lambda: ctrl.error_state is not None and (ctrl.ai_task is None or ctrl.ai_task.done()))
        assert len(ctrl.history) == 0
        assert ctrl.engine.fen() == "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1"
        assert ctrl.state == "running" and ctrl.result is None
        assert ctrl.stats.white.illegal_attempts + ctrl.stats.white.parsing_failures == 3
        assert ctrl.stats.white.accepted_moves == 0
    finally:
        await ctrl.shutdown()


async def test_secrets_never_leak_to_state_events_prompts_or_disk(tmp_path, fake_clock):
    sentinel = "sk-SUPERSECRETKEY1234567890"
    white = provider_for("white-model", ['f2f3', 'g2g4'])
    black = provider_for("black-model", ['e7e5', 'd8h4'])
    ctrl = make_controller(tmp_path, fake_clock, {"white-model": white, "black-model": black})
    try:
        await ctrl.new_game(
            ai_config("white-model", api_key=sentinel),
            ai_config("black-model", api_key=sentinel),
            {"total_limit": None, "move_limit": None},
        )
        await ctrl.start()
        await wait_until(lambda: ctrl.state == "finished")

        # Not in state / events / audit / session / logs / prompts.
        assert sentinel not in json.dumps(ctrl.get_state())
        assert sentinel not in json.dumps(ctrl.audit_events())
        logs_dir = tmp_path / "logs"
        for path in logs_dir.rglob("*"):
            if path.is_file():
                assert sentinel not in path.read_text(errors="replace"), f"secret leaked in {path}"
        for provider in (white, black):
            for request in provider.requests:
                assert sentinel not in request.system_prompt
                assert sentinel not in request.user_prompt
        # State exposes only a boolean "has_api_key", never the value.
        state = ctrl.get_state()
        assert state["players"]["white"]["has_api_key"] is True
        assert "api_key" not in state["players"]["white"]
        assert '"api_key"' not in json.dumps(state)

        # Session file records public config only.
        session = json.loads((logs_dir / "session.json").read_text())
        assert '"api_key"' not in json.dumps(session)
        assert session["white"]["has_api_key"] is True
    finally:
        await ctrl.shutdown()


async def test_provider_error_with_secret_is_redacted_everywhere(tmp_path, fake_clock):
    sentinel = "sk-LEAKMEKEY0987654321"
    err = ProviderError(f"authentication failed for key {sentinel}", category="auth", retryable=False)
    black = provider_for("black-model", [err])
    ctrl = make_controller(tmp_path, fake_clock, {"black-model": black})
    try:
        await ctrl.new_game({"kind": "human"}, ai_config("black-model", api_key=sentinel), {"total_limit": None, "move_limit": None})
        await ctrl.start()
        await ctrl.play_human_move("e2e4")
        await wait_until(lambda: ctrl.error_state is not None and (ctrl.ai_task is None or ctrl.ai_task.done()))
        assert sentinel not in (ctrl.error_state or "")
        assert sentinel not in json.dumps(ctrl.get_state())
        assert sentinel not in json.dumps(ctrl.audit_events())
        for path in (tmp_path / "logs").rglob("*"):
            if path.is_file():
                assert sentinel not in path.read_text(errors="replace")
        assert "[REDACTED]" in ctrl.error_state or "authentication failed" in ctrl.error_state
    finally:
        await ctrl.shutdown()


async def test_prompts_contain_no_code_paths_or_secrets(tmp_path, fake_clock):
    white = provider_for("white-model", ['{"move":"e2e4"}'])
    black = HangingProvider(ProviderConfig(provider="custom", model="black-model", base_url="http://mock.local/v1"))
    ctrl = make_controller(tmp_path, fake_clock, {"white-model": white, "black-model": black})
    try:
        await ctrl.new_game(ai_config("white-model", api_key="sk-abcdefghijklmnop"), ai_config("black-model"), {"total_limit": None, "move_limit": None})
        await ctrl.start()
        await wait_until(lambda: len(white.requests) == 1)
        req = white.requests[0]
        combined = req.system_prompt + "\n" + req.user_prompt
        assert "sk-abcdefghijklmnop" not in combined
        assert "/home/" not in combined
        assert ".py" not in combined
        assert "chess_arena" not in combined
        assert "api_key" not in combined.lower()
        assert "import " not in combined
        # The model is explicitly told it cannot alter the game.
        assert "cannot change the board" in req.system_prompt
        # Structured context fields are present.
        for token in ("Position (FEN):", "YOUR LEGAL MOVES", "CLOCK / TIME CONTROL:", "CAPTURED PIECES:"):
            assert token in req.user_prompt
    finally:
        await ctrl.shutdown()


async def test_stale_response_after_undo_ignored(tmp_path, fake_clock):
    stubborn = StubbornProvider(ProviderConfig(provider="custom", model="black-model", base_url="http://mock.local/v1"), '{"move":"e7e5"}')
    ctrl = make_controller(tmp_path, fake_clock, {"black-model": stubborn})
    try:
        await ctrl.new_game({"kind": "human"}, ai_config("black-model"), {"total_limit": None, "move_limit": None})
        await ctrl.start()
        await ctrl.play_human_move("e2e4")
        await asyncio.wait_for(stubborn.started.wait(), timeout=1)
        res = await ctrl.undo()
        assert res["undone_plies"] == 1
        stubborn.release.set()
        await asyncio.sleep(0.1)
        assert len(ctrl.history) == 0
        assert ctrl.engine.fen() == "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1"
        assert ctrl.active_side == "white"
        assert any(e["type"] == "stale_response_ignored" for e in ctrl.events)
    finally:
        await ctrl.shutdown()


async def test_ai_cannot_undo_or_resign_via_controller_api(tmp_path, fake_clock):
    white = HangingProvider(ProviderConfig(provider="custom", model="white-model", base_url="http://mock.local/v1"))
    black = provider_for("black-model")
    ctrl = make_controller(tmp_path, fake_clock, {"white-model": white, "black-model": black})
    try:
        await ctrl.new_game(ai_config("white-model"), ai_config("black-model"), {"total_limit": None, "move_limit": None})
        await ctrl.start()
        with pytest.raises(GameError) as exc:
            await ctrl.undo("white")
        assert exc.value.status == 403
        with pytest.raises(GameError) as exc2:
            await ctrl.resign("white")
        assert exc2.value.status == 403
        # AI's only possible input is a move proposal string; there is no method
        # accepting an AI-originated control command.
        assert not hasattr(ctrl, "ai_command")
    finally:
        await ctrl.shutdown()


def test_redaction_helpers():
    assert "sk-1234567890abcdef" not in redact_secrets("Authorization: Bearer sk-1234567890abcdef")
    assert "thk_live_abcdefghij" not in redact_secrets("key=thk_live_abcdefghij")
    out = redact_obj({"api_key": "secret", "nested": {"token": "abc", "ok": "Bearer sk-abcdefghijkl"}})
    assert out["api_key"] == "[REDACTED]"
    assert out["nested"]["token"] == "[REDACTED]"
    assert "sk-abcdefghijkl" not in out["nested"]["ok"]


def test_storage_audit_is_append_only(tmp_path):
    storage = StorageManager(tmp_path / "logs")
    storage.append_audit({"seq": 1, "type": "a"})
    storage.append_audit({"seq": 2, "type": "b", "api_key": "sk-abcdefghijkl"})
    events = storage.load_audit()
    assert [e["seq"] for e in events] == [1, 2]
    assert events[1]["api_key"] == "[REDACTED]"
    raw = (tmp_path / "logs" / "audit.jsonl").read_text()
    assert "sk-abcdefghijkl" not in raw
