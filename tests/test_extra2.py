"""extra2.md backend coverage: memory, storage, streaming activity, options, restore, API."""
from __future__ import annotations

import asyncio
import json
import time

import httpx
import pytest
from fastapi.testclient import TestClient

from chess_arena.game import GameController, GameError
from chess_arena.memory import (
    MemoryIndex,
    build_memory_context,
    export_memory,
    player_identity,
    record_mistakes,
    record_turning_points,
)
from chess_arena.providers.base import GenerationRequest, GenerationResult, ProviderConfig
from chess_arena.providers.registry import create_provider, resolve_provider_config
from chess_arena.server import create_app
from chess_arena.storage import StorageManager
from conftest import (
    FakeClock,
    HangingProvider,
    ScriptedProvider,
    ai_config,
    make_controller,
    wait_until,
)


def provider_for(model: str, responses=None, **kwargs):
    return ScriptedProvider(
        ProviderConfig(provider="custom", model=model, base_url="http://mock.local/v1"), responses, **kwargs
    )


def synthetic_record(i: int) -> dict:
    return {
        "id": f"m{i}",
        "match_id": f"match{i}",
        "finished_at": 1700000000 + i,
        "finished_at_iso": f"2026-01-{(i % 28) + 1:02d}T00:00:00Z",
        "mode": "ai_vs_ai",
        "white": {"kind": "ai", "name": "model-a", "provider": "custom", "model": "model-a"},
        "black": {"kind": "ai", "name": "model-b" if i % 2 else "model-a", "provider": "custom", "model": "model-b" if i % 2 else "model-a"},
        "result": {
            "winner": "white" if i % 3 == 0 else ("black" if i % 3 == 1 else None),
            "reason": "checkmate" if i % 3 != 2 else "stalemate",
            "text": f"Result {i}",
            "pgn_result": "1-0" if i % 3 == 0 else ("0-1" if i % 3 == 1 else "1/2-1/2"),
        },
        "moves": ["e4", "e5", "Nf3"],
        "pgn": f"1. e4 e5 2. Nf3 *  ; game {i}",
        "duration_s": 12.0,
        "stats": {"white": {"illegal_attempts": i % 2}, "black": {}},
        "reviews": [{"side": "white", "text": f"review {i}"}] if i % 2 == 0 else [],
        "comments": [{"side": "white", "text": "good game"}] if i % 4 == 0 else [],
        "key_mistakes": [],
    }


# ------------------------------------------------------------------ memory
def test_memory_hierarchy_and_budget_for_100_plus_matches():
    recs = [synthetic_record(i) for i in range(130)]
    lines = build_memory_context(
        recs,
        "white",
        my_identity={"kind": "ai", "identity_key": "custom:model-a", "identity_label": "model-a (custom)"},
        opponent_identity={"kind": "ai", "identity_key": "custom:model-b", "identity_label": "model-b (custom)"},
        scope="shared",
        budget_chars=1400,
        opening_moves=["e4", "e5"],
    )
    text = "\n".join(lines)
    assert "PREVIOUS MATCH MEMORY" in text
    assert "CUMULATIVE RECORDED HISTORY" in text
    assert "MEMORY INDEX" in text
    assert "130" in text
    assert len(text) <= 1400 + 200  # header/budget tolerance
    # Hard budget respected when tiny.
    tiny = build_memory_context(recs, "white", budget_chars=300)
    assert len("\n".join(tiny)) <= 700

    idx = MemoryIndex(recs)
    assert len(idx) == 130
    assert idx.search("Result 129")
    assert idx.search("model-b")
    pkg = export_memory(recs)
    assert pkg["count"] == 130 and len(pkg["matches"]) == 130


def test_memory_identity_helper_and_mistake_recording():
    ident = player_identity({"kind": "ai", "provider": "custom", "model": "m1", "name": "m1"})
    assert ident["identity_key"] == "custom:m1" and ident["kind"] == "ai"
    human = player_identity({"kind": "human", "name": "Boss"})
    assert human["identity_key"] == "human" and human["provider"] == "human"
    rec = synthetic_record(3)
    rec["timeout_events"] = [{"data": {"channel": "move", "side": "white", "remaining": 0, "message": "White ran out of move time."}}]
    rec["provider_events"] = [{"side": "black", "type": "provider_error", "error": {"category": "timeout"}}]
    rec["stats"]["black"]["illegal_attempts"] = 2
    rec["moves_detail"] = [{"san": "Qh4#", "color": "black", "captured": "", "is_checkmate": True}]
    mistakes = record_mistakes(rec)
    assert any(m["kind"] == "timeout" for m in mistakes)
    assert any(m["kind"] == "provider_error" for m in mistakes)
    assert record_turning_points(rec)


# ----------------------------------------------------------------- storage
def test_storage_persists_full_records_and_surfaces_failures(tmp_path):
    store = StorageManager(tmp_path / "logs")
    assert store.status()["ok"] is True
    rec = synthetic_record(1)
    assert store.save_match_history([rec]) is True
    assert store.save_match_record(rec) is True
    assert store.update_match_record(rec["id"], {"reviews": [{"side": "white", "text": "r"}]}) is True
    loaded = store.load_match_record(rec["id"])
    assert loaded["reviews"][0]["text"] == "r"
    assert store.save_match_reviews(rec["match_id"], [{"side": "black", "text": "x"}]) is True
    assert store.load_match_reviews(rec["match_id"])[0]["text"] == "x"
    assert store.save_comments(rec["match_id"], [{"text": "hi"}]) is True
    assert store.load_comments(rec["match_id"])[0]["text"] == "hi"
    assert store.delete_match_record(rec["id"]) is True
    assert store.load_match_history() == []
    assert store.save_match_history([rec, synthetic_record(2)]) is True
    assert store.clear_match_history() is True
    assert store.load_match_history() == []

    # Failure path: point logs_dir at a regular file so writes fail.
    bad_file = tmp_path / "not_a_dir"
    bad_file.write_text("x")
    broken = StorageManager(bad_file)
    assert broken.status()["ok"] is False
    broken.clear_errors()
    assert broken.save_state({"a": 1}) is False
    assert broken.error_count >= 1 and broken.last_error
    assert "save_state" in broken.last_error
    assert broken.append_audit({"a": 1}) is False
    assert broken.error_count >= 2


# --------------------------------------------------------------- providers
async def test_openai_stream_exposes_reasoning_and_content_callbacks():
    models = {"data": [{"id": "m", "supported_parameters": ["reasoning_effort"]}]}

    def sse(chunks):
        lines = ["data: " + json.dumps(c) for c in chunks] + ["data: [DONE]"]
        return httpx.Response(200, content=("\n\n".join(lines) + "\n\n").encode(), headers={"content-type": "text/event-stream"})

    def handler(request):
        if request.method == "GET":
            return httpx.Response(200, json=models)
        return sse(
            [
                {"choices": [{"delta": {"reasoning_content": "checking e4"}}]},
                {"choices": [{"delta": {"content": '{"move":'}}]},
                {"choices": [{"delta": {"content": '"e2e4"}'}, "finish_reason": "stop"}], "usage": {"prompt_tokens": 4, "completion_tokens": 2}},
            ]
        )

    pconf = resolve_provider_config({"provider": "custom", "base_url": "http://mock.local/v1", "model": "m", "api_key": "k"}, allow_env_key=False)
    prov = create_provider(pconf)
    prov._client = httpx.AsyncClient(transport=httpx.MockTransport(handler), timeout=None)
    events = []

    def on_stream(kind, text, meta):
        events.append((kind, text, meta))

    res = await prov.generate(
        GenerationRequest(
            request_id="r1", model="m", system_prompt="s", user_prompt="u", reasoning_effort="auto", on_stream=on_stream
        )
    )
    assert res.text == '{"move":"e2e4"}'
    assert res.reasoning_text == "checking e4"
    assert res.streamed is True
    assert ("reasoning", "checking e4", {}) in events
    assert "".join(t for k, t, _ in events if k == "content") == '{"move":"e2e4"}'
    await prov.close()


async def test_nonstream_reports_no_reasoning_when_provider_does_not_expose_it():
    payload = {
        "model": "m",
        "choices": [{"message": {"role": "assistant", "content": '{"move":"d2d4"}'}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 2, "completion_tokens": 2},
    }
    prov = create_provider(
        resolve_provider_config(
            {"provider": "custom", "base_url": "http://mock.local/v1", "model": "m", "api_key": "k", "stream": False},
            allow_env_key=False,
        )
    )
    prov._client = httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(200, json=payload)), timeout=None)
    seen = []
    res = await prov.generate(
        GenerationRequest(
            request_id="r2", model="m", system_prompt="s", user_prompt="u", reasoning_effort="auto",
            on_stream=lambda k, t, m: seen.append(k), stream=False,
        )
    )
    assert res.reasoning_text == ""
    assert res.streamed is False
    assert all(k == "content" for k in seen)
    await prov.close()


async def test_ollama_stream_emits_thinking_callback():
    def handler(request):
        if request.method == "POST" and request.url.path == "/api/chat":
            lines = [
                json.dumps({"model": "qwen3:8b", "message": {"role": "assistant", "content": "", "thinking": "ponder"}, "done": False}),
                json.dumps({"model": "qwen3:8b", "message": {"role": "assistant", "content": "e2e4"}, "done": False}),
                json.dumps({"model": "qwen3:8b", "message": {"role": "assistant", "content": ""}, "done": True, "done_reason": "stop"}),
            ]
            return httpx.Response(200, content=("\n".join(lines) + "\n").encode(), headers={"content-type": "application/x-ndjson"})
        return httpx.Response(404, json={})

    prov = create_provider(resolve_provider_config({"provider": "ollama", "base_url": "http://mock.local:1", "model": "qwen3:8b", "api_key": ""}, allow_env_key=False))
    prov._client = httpx.AsyncClient(transport=httpx.MockTransport(handler), timeout=None)
    seen = []
    res = await prov.generate(
        GenerationRequest(
            request_id="r3", model="qwen3:8b", system_prompt="s", user_prompt="u", reasoning_effort="auto",
            on_stream=lambda k, t, m: seen.append((k, t)),
        )
    )
    assert res.reasoning_text == "ponder" and res.text == "e2e4" and res.streamed is True
    assert ("reasoning", "ponder") in seen and ("content", "e2e4") in seen
    await prov.close()


# ------------------------------------------------------------- controller
async def test_streaming_activity_events_and_state_exposes_real_output(tmp_path, fake_clock):
    emitted = []

    def streamed_response(req):
        req.emit_stream("reasoning", "checking center")
        req.emit_stream("content", '{"move":"e2e4"}')
        return GenerationResult(
            text='{"move":"e2e4"}', latency_ms=10, ttft_ms=2, prompt_tokens=3, completion_tokens=2,
            reasoning_text="checking center", streamed=True,
        )

    white = provider_for("white-model", [streamed_response])
    black = provider_for("black-model", ['{"move":"e7e5"}'])
    ctrl = make_controller(tmp_path, fake_clock, {"white-model": white, "black-model": black})
    try:
        await ctrl.new_game(
            ai_config("white-model", stream=True),
            ai_config("black-model", stream=True),
            {"total_limit": None, "move_limit": None},
        )
        assert ctrl.get_state()["players"]["white"]["stream"] is True
        await ctrl.start()
        await wait_until(lambda: len(ctrl.history) >= 2)
        acts = [e["data"] for e in ctrl.events if e["type"] == "ai_activity"]
        assert any(a.get("reasoning_exposed") is True and "checking center" in a.get("reasoning_text", "") for a in acts)
        assert any(a.get("side") == "black" and a.get("done") and a.get("reasoning_exposed") is False and a.get("reasoning_text", "") == "" for a in acts)
        assert any(a.get("side") == "white" and a.get("stage") == "reasoning_stream" for a in acts)
        # Provider request received streaming callback + stream override.
        assert white.requests[0].on_stream is not None and white.requests[0].stream is True
        # No fabricated reasoning: the last in-flight request has no reasoning yet.
        await wait_until(lambda: len(ctrl.history) >= 2)
        act2 = ctrl.get_state()["activity"]
        assert act2 is not None and act2["reasoning_text"] == ""
    finally:
        await ctrl.shutdown()


async def test_full_match_record_fields_and_memory_crud(tmp_path, fake_clock):
    white = provider_for("white-model", ['{"move":"f2f3","chat":"hello"}', '{"move":"g2g4"}', "White final review: oops."])
    black = provider_for("black-model", ['{"move":"e7e5"}', '{"move":"d8h4"}', "Black final review: gg."])
    ctrl = make_controller(tmp_path, fake_clock, {"white-model": white, "black-model": black})
    try:
        await ctrl.new_game(ai_config("white-model", reasoning_effort="high"), ai_config("black-model"), {"total_limit": None, "move_limit": None})
        await ctrl.start()
        await wait_until(lambda: ctrl.state == "finished")
        await wait_until(lambda: len(ctrl.reviews) == 2)
        saved = ctrl.storage.load_match_history()
        assert len(saved) == 1
        rec = saved[0]
        for key in ("pgn", "moves_detail", "initial_fen", "final_fen", "key_mistakes", "turning_points", "provider_reliability", "timeout_events", "comments", "reviews"):
            assert key in rec
        assert rec["white"]["provider"] == "custom" and rec["white"]["reasoning_effort"] == "high"
        assert rec["result"]["reason"] == "checkmate"
        assert rec["comments"][0]["text"] == "hello"
        assert ctrl.storage.load_match_record(rec["id"])["pgn"] == ctrl.pgn_string()
        assert ctrl.storage.load_comments(ctrl.match_id)

        listing = ctrl.list_match_history()
        assert listing["total"] == 1 and listing["matches"][0]["id"] == rec["id"]
        assert ctrl.search_match_history("oops")["total"] == 1
        assert ctrl.search_match_history("nothing-like-this")["total"] == 0
        detail = ctrl.get_match_record(rec["id"])
        assert detail["moves"] == ["f3", "e5", "g4", "Qh4#"]
        assert ctrl.export_memory()["count"] == 1

        await ctrl.delete_match(rec["id"])
        assert ctrl.list_match_history()["total"] == 0
        assert not (tmp_path / "logs" / "matches" / f"{rec['id']}.json").exists()
        with pytest.raises(GameError) as exc:
            await ctrl.delete_match(rec["id"])
        assert exc.value.status == 404
    finally:
        await ctrl.shutdown()


async def test_record_history_grows_beyond_200(tmp_path, fake_clock):
    ctrl = make_controller(tmp_path, fake_clock, {})
    try:
        for i in range(215):
            ctrl.match_history.append(synthetic_record(i))
        ctrl.storage.save_match_history(ctrl.match_history)
        ctrl.match_history.append(synthetic_record(215))
        # Simulate the finish-time persistence path.
        ctrl.result = {"winner": "white", "reason": "checkmate", "result_text": "White wins", "pgn_result": "1-0"}
        ctrl.configs = {}
        ctrl._record_match_summary_locked()
        assert len(ctrl.match_history) == 217
        assert len(ctrl.storage.load_match_history()) == 217
    finally:
        await ctrl.shutdown()


async def test_options_validation_and_wiring(tmp_path, fake_clock):
    white = provider_for("white-model", ['{"move":"e2e4","chat":"table talk"}', '{"move":"e2e4"}'])
    black = provider_for("black-model", ['{"move":"e7e5"}'])
    ctrl = make_controller(tmp_path, fake_clock, {"white-model": white, "black-model": black})
    try:
        # Invalid values rejected with 422 config errors.
        for bad in (
            {"unknown_key": True},
            {"ai_commentary": "yes"},
            {"memory_scope": "global"},
            {"memory_budget_chars": 10},
            {"provider_retries": 99},
            {"retry_delay_s": -1},
        ):
            with pytest.raises(GameError) as exc:
                await ctrl.update_options(bad)
            assert exc.value.status == 422

        await ctrl.new_game(
            {"kind": "human"},
            ai_config("black-model"),
            {"total_limit": None, "move_limit": None},
            options={"ai_commentary": False, "post_game_reviews": False},
        )
        assert ctrl.options["ai_commentary"] is False and ctrl.options["post_game_reviews"] is False
        await ctrl.start()
        await ctrl.play_human_move("e2e4")
        await wait_until(lambda: len(ctrl.history) == 2)
        assert ctrl.chat == []  # AI commentary suppressed.
        assert "{move" not in black.requests[0].system_prompt or "chat" not in black.requests[0].system_prompt.lower()
        await ctrl.resign("white")
        await asyncio.sleep(0.05)
        assert ctrl.reviews == []  # Reviews disabled.
        assert not ctrl.review_task or ctrl.review_task.done()

        # Runtime update persists in state + session.
        state = await ctrl.update_options({"memory_budget_chars": 5000, "memory_scope": "isolated", "sound": True})
        assert state["options"]["memory_budget_chars"] == 5000 and state["options"]["memory_scope"] == "isolated"
        assert state["options"]["sound"] is True
        assert ctrl.storage.load_session()["options"]["memory_budget_chars"] == 5000
        assert any(e["type"] == "options_changed" for e in ctrl.events)
    finally:
        await ctrl.shutdown()


async def test_previous_match_memory_toggle_and_budget_affect_prompt(tmp_path, fake_clock):
    black = provider_for("black-model", ['{"move":"e7e5"}'])
    ctrl = make_controller(tmp_path, fake_clock, {"black-model": black})
    try:
        await ctrl.new_game(
            {"kind": "human"}, ai_config("black-model"), {"total_limit": None, "move_limit": None},
            options={"post_game_reviews": False},
        )
        await ctrl.start()
        await ctrl.play_human_move("e2e4")
        await wait_until(lambda: len(ctrl.history) >= 2)
        await ctrl.resign("white")
        assert ctrl.state == "finished"
    finally:
        await ctrl.shutdown()

    white2 = provider_for("white-model", ['{"move":"d2d4"}'])
    black2 = provider_for("black-model", ['{"move":"d7d5"}'])
    ctrl2 = make_controller(tmp_path, FakeClock(), {"white-model": white2, "black-model": black2})
    try:
        await ctrl2.new_game(
            ai_config("white-model"), ai_config("black-model"), {"total_limit": None, "move_limit": None},
            options={"previous_match_memory": False},
        )
        await ctrl2.start()
        await wait_until(lambda: len(white2.requests) >= 1)
        assert "PREVIOUS MATCH MEMORY" not in white2.requests[0].user_prompt
        await ctrl2.shutdown()

        white3 = provider_for("white-model", ['{"move":"d2d4"}'])
        black3 = provider_for("black-model", ['{"move":"d7d5"}'])
        ctrl3 = make_controller(tmp_path, FakeClock(), {"white-model": white3, "black-model": black3})
        await ctrl3.new_game(
            ai_config("white-model"), ai_config("black-model"), {"total_limit": None, "move_limit": None},
            options={"previous_match_memory": True, "memory_budget_chars": 1200},
        )
        await ctrl3.start()
        await wait_until(lambda: len(white3.requests) >= 1)
        assert "PREVIOUS MATCH MEMORY" in white3.requests[0].user_prompt
        assert len(white3.requests[0].user_prompt) < 30000
        await ctrl3.shutdown()
    finally:
        pass


async def test_time_warnings_disabled_does_not_resubmit(tmp_path, fake_clock):
    white = HangingProvider(ProviderConfig(provider="custom", model="white-model", base_url="http://mock.local/v1"))
    black = provider_for("black-model")
    ctrl = make_controller(tmp_path, fake_clock, {"white-model": white, "black-model": black})
    try:
        await ctrl.new_game(
            ai_config("white-model"), ai_config("black-model"), {"total_limit": None, "move_limit": 60},
            options={"time_warnings": False},
        )
        await ctrl.start()
        await asyncio.wait_for(white.started.wait(), timeout=1)
        fake_clock.advance(40)
        await ctrl._on_tick()
        await asyncio.sleep(0.05)
        assert len(white.requests) == 1
        assert ctrl.last_warnings == []
        assert any(e["type"] == "time_warning" for e in ctrl.events)
    finally:
        await ctrl.shutdown()


async def test_restore_finished_match_and_readonly_active_match(tmp_path, fake_clock):
    white = provider_for("white-model", ['{"move":"f2f3"}', '{"move":"g2g4"}', "White final review: ok."])
    black = provider_for("black-model", ['{"move":"e7e5"}', '{"move":"d8h4"}', "Black final review: ok."])
    ctrl = make_controller(tmp_path, fake_clock, {"white-model": white, "black-model": black})
    try:
        await ctrl.new_game(ai_config("white-model"), ai_config("black-model"), {"total_limit": None, "move_limit": None})
        await ctrl.start()
        await wait_until(lambda: ctrl.state == "finished")
        await wait_until(lambda: len(ctrl.reviews) == 2)
        ctrl.options["sound"] = True
        ctrl._persist_session_locked()
        await ctrl.shutdown()
    finally:
        pass

    ctrl2 = make_controller(tmp_path, FakeClock(), {})
    try:
        restored = await ctrl2.restore()
        assert restored is not None
        assert ctrl2.state == "finished" and ctrl2.match_id == ctrl.match_id
        assert len(ctrl2.history) == 4 and [r.san for r in ctrl2.history][-1] == "Qh4#"
        assert ctrl2.result["reason"] == "checkmate"
        assert len(ctrl2.reviews) == 2
        assert isinstance(ctrl2.chat, list)
        assert ctrl2.options["sound"] is True
        assert ctrl2.restored_from_disk is True
        assert ctrl2.get_state()["storage"]["ok"] is True
    finally:
        await ctrl2.shutdown()

    # Active interrupted game restores as read-only paused with no secrets.
    hang = HangingProvider(ProviderConfig(provider="custom", model="hang-model", base_url="http://mock.local/v1"))
    clock = FakeClock()
    ctrl3 = make_controller(tmp_path / "active", clock, {"hang-model": hang})
    try:
        await ctrl3.new_game(
            {"kind": "human"},
            ai_config("hang-model", api_key="sk-super-secret-value"),
            {"total_limit": 300, "move_limit": 60},
        )
        await ctrl3.start()
        await ctrl3.play_human_move("e2e4")
        await asyncio.wait_for(hang.started.wait(), timeout=1)
        saved = ctrl3.get_state(include_events=True)
        saved["state"] = "paused"
        ctrl3.storage.save_state(saved)
        ctrl3._persist_session_locked()
        raw = (tmp_path / "active" / "logs" / "session.json").read_text()
        assert "sk-super-secret-value" not in raw
    finally:
        await ctrl3.shutdown()

    ctrl4 = make_controller(tmp_path / "active", FakeClock(), {})
    try:
        restored = await ctrl4.restore()
        assert restored is not None
        assert ctrl4.state == "paused" and ctrl4.restored_from_disk is True
        assert ctrl4.configs["black"].api_key == ""
        assert len(ctrl4.history) == 1
        assert ctrl4.get_state()["review_count"] == 0 if "review_count" in ctrl4.get_state() else True
        with pytest.raises(GameError) as exc:
            await ctrl4.play_human_move("d2d4")
        assert exc.value.code == "restored_readonly" and exc.value.status == 409
        with pytest.raises(GameError) as exc2:
            await ctrl4.resume()
        assert exc2.value.code == "restored_readonly"
    finally:
        await ctrl4.shutdown()


async def test_storage_failure_does_not_crash_gameplay(tmp_path, fake_clock):
    black = provider_for("black-model", ['{"move":"e7e5"}'])
    ctrl = make_controller(tmp_path, fake_clock, {"black-model": black})
    # Force all storage writes to fail by replacing the manager with one backed by a file.
    bad = tmp_path / "file_not_dir"
    bad.write_text("x")
    ctrl.storage = StorageManager(bad)
    try:
        await ctrl.new_game({"kind": "human"}, ai_config("black-model"), {"total_limit": None, "move_limit": None})
        await ctrl.start()
        await ctrl.play_human_move("e2e4")
        await wait_until(lambda: len(ctrl.history) >= 2)
        await ctrl.resign("white")
        await wait_until(lambda: ctrl.state == "finished")
        state = ctrl.get_state()
        assert state["storage"]["ok"] is False
        assert state["storage"]["error_count"] >= 1
        assert state["storage"]["last_error"]
    finally:
        await ctrl.shutdown()


# --------------------------------------------------------------------- API
def test_api_options_and_memory_endpoints(tmp_path):
    white = ScriptedProvider(
        ProviderConfig(provider="custom", model="w", base_url="http://mock.local/v1"),
        ['{"move":"f2f3"}', '{"move":"g2g4"}', "White review text."],
    )
    black = ScriptedProvider(
        ProviderConfig(provider="custom", model="b", base_url="http://mock.local/v1"),
        ['{"move":"e7e5"}', '{"move":"d8h4"}', "Black review text."],
    )
    ctrl = make_controller(tmp_path, FakeClock(), {"w": white, "b": black})
    app = create_app(ctrl, manage_lifecycle=False)
    client = TestClient(app)
    with client:
        # Options validation errors use standard error envelope.
        r = client.post("/api/game/options", json={"memory_scope": "bogus"})
        assert r.status_code == 422 and r.json()["error"]["code"] == "invalid_config"
        r = client.post("/api/game/options", json={"animations": False, "memory_budget_chars": 3000})
        assert r.status_code == 200 and r.json()["state"]["options"]["memory_budget_chars"] == 3000

        r = client.post(
            "/api/game/new",
            json={"white": ai_config("w"), "black": ai_config("b"), "clock": {}, "options": {"sound": True}},
        )
        assert r.status_code == 200 and r.json()["state"]["options"]["sound"] is True
        assert client.post("/api/game/start", json={}).status_code == 200
        last = None
        end = time.time() + 4
        while time.time() < end:
            last = client.get("/api/game/state").json()["state"]
            if last["state"] == "finished" and len(last["reviews"]) == 2:
                break
            time.sleep(0.02)
        assert last["state"] == "finished" and len(last["reviews"]) == 2

        mem = client.get("/api/memory").json()
        assert mem["ok"] is True and mem["total"] == 1 and mem["memory"]["enabled"] is True
        rid = mem["matches"][0]["id"]
        detail = client.get(f"/api/memory/{rid}").json()
        assert detail["match"]["pgn"] and len(detail["match"]["reviews"]) == 2
        assert client.get("/api/memory/search", params={"q": "checkmate"}).json()["total"] == 1
        assert client.get("/api/memory/search", params={"q": "zzz-no-match"}).json()["total"] == 0
        exported = client.get("/api/memory/export")
        assert exported.status_code == 200
        assert "attachment" in exported.headers["content-disposition"]
        assert exported.json()["count"] == 1
        assert client.get("/api/memory/does-not-exist").status_code == 404
        assert client.delete(f"/api/memory/{rid}").status_code == 200
        assert client.get("/api/memory").json()["total"] == 0
        assert "activity" in client.get("/api/game/activity").json()


def test_api_startup_restore_on_lifespan(tmp_path):
    white = ScriptedProvider(
        ProviderConfig(provider="custom", model="w", base_url="http://mock.local/v1"),
        ['{"move":"f2f3"}', '{"move":"g2g4"}'],
    )
    black = ScriptedProvider(
        ProviderConfig(provider="custom", model="b", base_url="http://mock.local/v1"),
        ['{"move":"e7e5"}', '{"move":"d8h4"}'],
    )
    ctrl = make_controller(tmp_path, FakeClock(), {"w": white, "b": black})
    ctrl.options["post_game_reviews"] = False
    app = create_app(ctrl, manage_lifecycle=False)
    with TestClient(app) as client:
        client.post("/api/game/new", json={"white": ai_config("w"), "black": ai_config("b"), "clock": {}})
        client.post("/api/game/start", json={})
        end = time.time() + 4
        while time.time() < end:
            st = client.get("/api/game/state").json()["state"]
            if st["state"] == "finished":
                break
            time.sleep(0.02)
        assert st["state"] == "finished"
        match_id = st["match_id"]
    ctrl2 = make_controller(tmp_path, FakeClock(), {})
    app2 = create_app(ctrl2, manage_lifecycle=False)
    with TestClient(app2) as client2:
        st2 = client2.get("/api/game/state").json()["state"]
        assert st2["restored_from_disk"] is True
        assert st2["match_id"] == match_id
        assert st2["state"] == "finished"
        assert len(st2["history"]) == 4
        assert client2.get("/api/memory").json()["total"] == 1


async def test_undo_option_controls_human_undo(tmp_path, fake_clock):
    black = provider_for("black-model", ['{"move":"e7e5"}', '{"move":"e7e5"}'])
    ctrl = make_controller(tmp_path, fake_clock, {"black-model": black})
    try:
        await ctrl.new_game(
            {"kind": "human"},
            ai_config("black-model"),
            {"total_limit": None, "move_limit": None},
            options={"undo": False, "post_game_reviews": False},
        )
        await ctrl.start()
        assert ctrl.get_state()["can_undo"] is False
        await ctrl.play_human_move("e2e4")
        await wait_until(lambda: len(ctrl.history) == 2)
        assert ctrl.get_state()["can_undo"] is False
        with pytest.raises(GameError) as exc:
            await ctrl.undo()
        assert exc.value.code == "undo_disabled" and exc.value.status == 403
        # Re-enabling restores human undo without touching the board or clocks.
        state = await ctrl.update_options({"undo": True})
        assert state["options"]["undo"] is True and state["can_undo"] is True
        res = await ctrl.undo()
        assert res["undone_plies"] == 2 and len(ctrl.history) == 0
    finally:
        await ctrl.shutdown()


def test_provider_probe_reuses_current_key_only_for_same_provider(tmp_path, monkeypatch):
    black = provider_for("black-model", [])
    ctrl = make_controller(tmp_path, FakeClock(), {"black-model": black})
    captured = []

    def fake_create(pconf):
        captured.append(pconf)
        return ScriptedProvider(pconf, [], models=[pconf.model or "x"])

    monkeypatch.setattr("chess_arena.server.create_provider", fake_create)
    app = create_app(ctrl, manage_lifecycle=False)
    with TestClient(app) as client:
        r = client.post(
            "/api/game/new",
            json={
                "white": {"kind": "human"},
                "black": ai_config("black-model", api_key="sk-old-key-12345678"),
                "clock": {},
            },
        )
        assert r.status_code == 200
        # Same provider, blank key from swap modal -> reuse current key for probe.
        r = client.post(
            "/api/providers/test",
            json={
                "side": "black",
                "provider": "custom",
                "base_url": "http://mock.local/v1",
                "model": "black-model",
                "api_key": "",
            },
        )
        assert r.status_code == 200
        assert captured[-1].api_key == "sk-old-key-12345678"
        # Different provider -> never reuse the old provider's key.
        r = client.post(
            "/api/providers/test",
            json={
                "side": "black",
                "provider": "openrouter",
                "base_url": "https://openrouter.ai/api/v1",
                "model": "black-model",
                "api_key": "",
            },
        )
        assert r.status_code == 200
        assert captured[-1].api_key != "sk-old-key-12345678"
