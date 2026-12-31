"""FastAPI endpoint and WebSocket integration tests (in-process)."""
from __future__ import annotations

import json
import time

import pytest
from fastapi.testclient import TestClient

from chess_arena.game import GameController
from chess_arena.providers.base import ProviderConfig
from chess_arena.server import create_app
from conftest import FakeClock, ScriptedProvider, ai_config, make_controller


def provider_for(model: str, responses=None):
    return ScriptedProvider(ProviderConfig(provider="custom", model=model, base_url="http://mock.local/v1"), responses)


def make_client(tmp_path, providers, **kwargs):
    clock = FakeClock()
    ctrl = make_controller(tmp_path, clock, providers, **kwargs)
    app = create_app(ctrl, manage_lifecycle=False)
    return TestClient(app), ctrl, clock


def wait_state(client, predicate, timeout=3.0):
    end = time.time() + timeout
    last = None
    while time.time() < end:
        last = client.get("/api/game/state").json()["state"]
        if predicate(last):
            return last
        time.sleep(0.02)
    raise AssertionError(f"state condition not met; last={last}")


def test_index_health_providers_and_security_headers(tmp_path):
    client, ctrl, _ = make_client(tmp_path, {})
    with client:
        r = client.get("/")
        assert r.status_code == 200
        assert "Chess Arena" in r.text
        assert r.headers["x-content-type-options"] == "nosniff"
        assert r.headers["x-frame-options"] == "DENY"
        assert "content-security-policy" in r.headers
        assert client.get("/static/css/style.css").status_code == 200
        assert client.get("/static/js/app.js").status_code == 200

        health = client.get("/api/health").json()
        assert health["ok"] is True and health["state"] == "idle"

        providers = client.get("/api/providers").json()["providers"]
        kinds = {p["kind"] for p in providers}
        assert {"ollama", "lmstudio", "colab", "openrouter", "tokenharbor", "custom"} <= kinds
        # Never returns any secret value, only a boolean flag.
        for p in providers:
            assert "api_key" not in p
            assert isinstance(p["has_env_key"], bool)

        state = client.get("/api/game/state").json()["state"]
        assert state["state"] == "idle"


def test_new_game_validation_errors(tmp_path):
    client, ctrl, _ = make_client(tmp_path, {})
    with client:
        # Both human not supported.
        r = client.post("/api/game/new", json={"white": {"kind": "human"}, "black": {"kind": "human"}, "clock": {}})
        assert r.status_code == 422
        assert r.json()["error"]["code"] == "invalid_config"

        # One-fourth rule violation.
        r = client.post(
            "/api/game/new",
            json={
                "white": {"kind": "human"},
                "black": ai_config("black-model"),
                "clock": {"total_limit": 600, "move_limit": 200},
            },
        )
        assert r.status_code == 422
        assert "one fourth" in r.json()["error"]["message"]

        # Unknown provider.
        r = client.post(
            "/api/game/new",
            json={
                "white": ai_config("w", provider="bogus", base_url="http://x"),
                "black": {"kind": "human"},
                "clock": {},
            },
        )
        assert r.status_code == 422

        # Custom provider requires a URL.
        r = client.post(
            "/api/game/new",
            json={
                "white": {"kind": "ai", "provider": "custom", "model": "m"},
                "black": {"kind": "human"},
                "clock": {},
            },
        )
        assert r.status_code == 422

        # Starting before configuring fails cleanly.
        r = client.post("/api/game/start", json={})
        assert r.status_code == 409


def test_human_vs_ai_full_api_flow(tmp_path):
    black = provider_for("black-model", ['{"move":"e7e5","comment":"Symmetry."}', '{"move":"e7e5"}'])
    client, ctrl, clock = make_client(tmp_path, {"black-model": black})
    with client:
        r = client.post(
            "/api/game/new",
            json={
                "white": {"kind": "human", "display_name": "Human"},
                "black": ai_config("black-model"),
                "clock": {"total_limit": 300, "move_limit": 60},
            },
        )
        assert r.status_code == 200
        state = r.json()["state"]
        assert state["state"] == "ready"
        assert state["mode"] == "human_vs_ai" and state["human_side"] == "white"
        assert state["clock"]["mode"] == 4
        assert state["players"]["white"]["kind"] == "human"
        assert state["players"]["black"]["model"] == "black-model"
        assert "api_key" not in state["players"]["black"]

        r = client.post("/api/game/start", json={})
        assert r.status_code == 200
        assert r.json()["state"]["state"] == "running"
        assert r.json()["state"]["active_side"] == "white"

        # Illegal human move is rejected with 400 and leaves state intact.
        r = client.post("/api/game/move", json={"move": "e2e5"})
        assert r.status_code == 400
        assert r.json()["error"]["code"] == "illegal_move"
        state = client.get("/api/game/state").json()["state"]
        assert state["history"] == []

        # Legal move; AI replies.
        r = client.post("/api/game/move", json={"move": "e2e4"})
        assert r.status_code == 200
        assert r.json()["move"]["san"] == "e4"
        state = wait_state(client, lambda s: len(s["history"]) == 2 and s["active_side"] == "white")
        assert [h["san"] for h in state["history"]] == ["e4", "e5"]
        assert state["history"][1]["comment"] == "Symmetry."

        pgn = client.get("/api/game/pgn")
        assert pgn.status_code == 200
        assert "1. e4 e5" in pgn.text
        assert "[White \"Human\"]" in pgn.text

        # Undo pair via API.
        r = client.post("/api/game/undo", json={})
        assert r.status_code == 200
        body = r.json()
        assert body["undone_plies"] == 2
        assert body["state"]["history"] == []
        assert body["state"]["active_side"] == "white"
        assert body["state"]["fen"].startswith("rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w")

        # Play again and verify undo_count + dynamic clock change.
        client.post("/api/game/move", json={"move": "e2e4"})
        wait_state(client, lambda s: len(s["history"]) == 2 and s["active_side"] == "white")

        r = client.post("/api/game/clock", json={"total_limit": 600, "move_limit": 200})
        assert r.status_code == 422
        assert r.json()["error"]["code"] == "invalid_config"
        r = client.post("/api/game/clock", json={"total_limit": 600, "move_limit": 150})
        assert r.status_code == 200
        c = r.json()["state"]["clock"]
        assert c["mode"] == 4 and c["total_limit"] == 600 and c["move_limit"] == 150

        # Resign as human.
        r = client.post("/api/game/resign", json={"side": "white"})
        assert r.status_code == 200
        state = r.json()["state"]
        assert state["state"] == "finished"
        assert state["result"]["winner"] == "black"
        assert state["result"]["reason"] == "resign"
        assert state["can_undo"] is True

        stats = client.get("/api/game/stats").json()
        assert stats["result"]["winner"] == "black"
        assert stats["stats"]["black"]["accepted_moves"] == 2
        assert stats["stats"]["white"]["provider"] == "human"

        events = client.get("/api/game/events").json()["events"]
        types = [e["type"] for e in events]
        assert "move_accepted" in types and "undo" in types and "clock_changed" in types and "game_over" in types
        assert "move_rejected" in types


def test_api_human_chat_and_limit(tmp_path):
    black = provider_for("black-model", ['{"move":"e7e5"}'])
    client, ctrl, _ = make_client(tmp_path, {"black-model": black})
    with client:
        r = client.post(
            "/api/game/new",
            json={"white": {"kind": "human"}, "black": ai_config("black-model"), "clock": {"total_limit": None, "move_limit": None}},
        )
        assert r.status_code == 200
        client.post("/api/game/start", json={})
        r = client.post("/api/game/chat", json={"text": "hello there"})
        assert r.status_code == 200
        state = r.json()["state"]
        assert state["chat"][-1]["side"] == "human" and state["chat"][-1]["text"] == "hello there"
        r2 = client.post("/api/game/chat", json={"text": "one two three four five six seven eight nine ten eleven"})
        assert r2.status_code == 422
        assert r2.json()["error"]["code"] == "invalid_config"
        events = client.get("/api/game/events").json()["events"]
        assert any(e["type"] == "chat" and e["data"]["text"] == "hello there" for e in events)


def test_api_swap_player_mid_game(tmp_path):
    sentinel = "sk-SWAPSECRET1234567890"
    black = provider_for("black-model", ['{"move":"e7e5"}'])
    black2 = provider_for("black2-model", ['{"move":"d7d5","comment":"new model"}'])
    client, ctrl, _ = make_client(tmp_path, {"black-model": black, "black2-model": black2})
    with client:
        r = client.post(
            "/api/game/new",
            json={"white": {"kind": "human"}, "black": ai_config("black-model", api_key=sentinel), "clock": {"total_limit": None, "move_limit": None}},
        )
        assert r.status_code == 200
        client.post("/api/game/start", json={})
        client.post("/api/game/move", json={"move": "e2e4"})
        wait_state(client, lambda s: len(s["history"]) == 2 and s["active_side"] == "white")
        r = client.post(
            "/api/game/swap_player",
            json={"side": "black", "provider": "custom", "base_url": "http://mock.local/v1", "model": "black2-model", "reasoning_effort": "auto"},
        )
        assert r.status_code == 200
        assert sentinel not in r.text
        state = r.json()["state"]
        assert state["players"]["black"]["model"] == "black2-model"
        assert state["stats"]["black"]["model"] == "black2-model"
        events = client.get("/api/game/events").json()["events"]
        assert any(e["type"] == "player_changed" and e["data"]["side"] == "black" for e in events)
        # Human side has no model to swap.
        r2 = client.post("/api/game/swap_player", json={"side": "white", "provider": "custom", "base_url": "http://mock.local/v1", "model": "x"})
        assert r2.status_code == 409
        # Next black turn uses the new model.
        client.post("/api/game/move", json={"move": "d2d4"})
        state = wait_state(client, lambda s: len(s["history"]) == 4)
        assert len(black2.requests) == 1
        assert black.requests and len(black.requests) == 1


def test_ai_vs_ai_api_blocks_undo_and_resign(tmp_path):
    white = provider_for("white-model", ['f2f3', 'g2g4'])
    black = provider_for("black-model", ['e7e5', 'd8h4'])
    client, ctrl, _ = make_client(tmp_path, {"white-model": white, "black-model": black})
    with client:
        r = client.post(
            "/api/game/new",
            json={
                "white": ai_config("white-model"),
                "black": ai_config("black-model"),
                "clock": {"total_limit": None, "move_limit": None},
            },
        )
        assert r.status_code == 200
        assert r.json()["state"]["mode"] == "ai_vs_ai"
        client.post("/api/game/start", json={})
        state = wait_state(client, lambda s: s["state"] == "finished")
        assert state["result"]["winner"] == "black"
        assert state["result"]["reason"] == "checkmate"
        assert state["can_undo"] is False
        r = client.post("/api/game/undo", json={})
        assert r.status_code == 403
        assert r.json()["error"]["code"] == "undo_unavailable"
        r = client.post("/api/game/resign", json={"side": "white"})
        assert r.status_code == 403
        # Human move endpoint is forbidden too.
        r = client.post("/api/game/move", json={"move": "e2e4"})
        assert r.status_code == 403


def test_api_never_exposes_api_key(tmp_path):
    sentinel = "sk-APITESTKEY1234567890"
    black = provider_for("black-model", ['{"move":"e7e5"}'])
    client, ctrl, _ = make_client(tmp_path, {"black-model": black})
    with client:
        r = client.post(
            "/api/game/new",
            json={
                "white": {"kind": "human"},
                "black": ai_config("black-model", api_key=sentinel),
                "clock": {"total_limit": None, "move_limit": None},
            },
        )
        assert r.status_code == 200
        assert sentinel not in r.text
        r = client.post("/api/game/start", json={})
        assert sentinel not in r.text
        client.post("/api/game/move", json={"move": "e2e4"})
        wait_state(client, lambda s: len(s["history"]) == 2)
        for path in ("/api/game/state", "/api/game/events", "/api/game/stats", "/api/game/pgn", "/api/providers"):
            resp = client.get(path)
            assert sentinel not in resp.text, f"secret leaked by {path}"
        for path in (tmp_path / "logs").rglob("*"):
            if path.is_file():
                assert sentinel not in path.read_text(errors="replace")


def test_cross_origin_post_blocked(tmp_path):
    client, ctrl, _ = make_client(tmp_path, {})
    with client:
        r = client.post(
            "/api/game/start",
            json={},
            headers={"Origin": "https://evil.example"},
        )
        assert r.status_code == 403
        assert r.json()["error"]["code"] == "cross_origin"
        # Same-origin request passes the CSRF guard (fails later on state).
        r = client.post(
            "/api/game/start",
            json={},
            headers={"Origin": "http://testserver"},
        )
        assert r.status_code == 409


def test_provider_endpoints_validation(tmp_path):
    client, ctrl, _ = make_client(tmp_path, {})
    with client:
        r = client.post("/api/providers/models", json={"provider": "unknown"})
        assert r.status_code == 422
        assert r.json()["ok"] is False
        r = client.post("/api/providers/test", json={"provider": "colab", "base_url": ""})
        assert r.status_code == 422
        assert r.json()["ok"] is False
        r = client.post("/api/providers/capabilities", json={"provider": "unknown"})
        assert r.status_code == 422


def test_websocket_initial_state_and_live_events(tmp_path):
    black = provider_for("black-model", ['{"move":"e7e5"}'])
    client, ctrl, _ = make_client(tmp_path, {"black-model": black})
    with client:
        client.post(
            "/api/game/new",
            json={
                "white": {"kind": "human"},
                "black": ai_config("black-model"),
                "clock": {"total_limit": None, "move_limit": None},
            },
        )
        client.post("/api/game/start", json={})
        with client.websocket_connect("/ws") as ws:
            first = ws.receive_json()
            assert first["type"] == "state"
            assert first["state"]["state"] == "running"
            # Make a human move; the server should push an event frame.
            client.post("/api/game/move", json={"move": "e2e4"})
            got_move = False
            for _ in range(12):
                msg = ws.receive_json()
                if msg.get("type") == "event" and msg["event"]["type"] == "move_accepted":
                    got_move = True
                    assert msg["event"]["data"]["move"]["san"] == "e4"
                    break
            assert got_move
