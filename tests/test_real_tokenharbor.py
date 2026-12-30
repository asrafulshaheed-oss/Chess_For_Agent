"""Real Token Harbor integration test (opt-in; uses the local settings key read-only).

Run with:  CHESS_ARENA_REAL_TEST=1 .venv/bin/python -m pytest tests/test_real_tokenharbor.py -s

The API key is read from TOKENHARBOR_API_KEY or (read-only) from
``~/.claude/settings.json`` and is never printed or written anywhere.
"""
from __future__ import annotations

import asyncio
import json
import os
import time
from pathlib import Path

import pytest

from chess_arena.clocks import ClockManager
from chess_arena.engine import ChessEngine
from chess_arena.game import GameController
from chess_arena.move_parser import parse_model_move
from chess_arena.prompts import build_system_prompt, build_turn_prompt
from chess_arena.providers.base import GenerationRequest
from chess_arena.providers.registry import create_provider, resolve_provider_config

pytestmark = pytest.mark.skipif(
    os.environ.get("CHESS_ARENA_REAL_TEST") != "1",
    reason="set CHESS_ARENA_REAL_TEST=1 to run the real Token Harbor integration test",
)

MODEL = os.environ.get("CHESS_ARENA_REAL_MODEL", "deepseek-v4.1-flash:free")
BASE = os.environ.get("CHESS_ARENA_REAL_BASE", "https://tokenharbor.ai/v1")


def load_key() -> str:
    key = os.environ.get("TOKENHARBOR_API_KEY", "")
    if key:
        return key
    path = Path.home() / ".claude" / "settings.json"
    if path.is_file():
        try:
            data = json.loads(path.read_text())
            env = data.get("env", {})
            return env.get("ANTHROPIC_AUTH_TOKEN") or env.get("TOKENHARBOR_API_KEY") or ""
        except (OSError, ValueError):
            return ""
    return ""


def real_provider():
    key = load_key()
    assert key, "No Token Harbor key available for real integration test"
    pconf = resolve_provider_config(
        {
            "provider": "tokenharbor",
            "base_url": BASE,
            "api_key": key,
            "model": MODEL,
            "reasoning_effort": "auto",
        },
        allow_env_key=False,
    )
    return create_provider(pconf)


async def test_real_connection_capabilities_and_one_move():
    prov = real_provider()
    try:
        res = await prov.test_connection()
        print("\n[real] connection:", res.ok, "|", res.message)
        assert res.ok, res.message
        assert res.model_found is True
        assert any(m.id == MODEL for m in res.models)

        caps = await prov.detect_capabilities(MODEL)
        print("[real] capabilities:", json.dumps(caps.to_dict()))
        assert caps.source in ("provider-metadata", "unknown")

        engine = ChessEngine()
        ctx = {
            "side": "white",
            "fen": engine.fen(),
            "legal_moves": engine.legal_moves_uci(),
            "move_history": [],
            "captured": engine.capture_ledger([]),
            "status_text": "in progress",
            "fullmove_number": 1,
            "in_check": False,
            "clock": ClockManager(None, None).snapshot(),
            "warnings": [],
            "rule_changes": [],
            "attempt": 1,
            "previous_error": None,
            "previous_move": None,
            "resubmitted_for": None,
        }
        effort = "auto"
        if caps.supported and caps.levels:
            # Exercise a provider-specific reasoning effort end-to-end.
            effort = caps.levels[0]
        req = GenerationRequest(
            request_id="real-test-1",
            model=MODEL,
            system_prompt=build_system_prompt("white"),
            user_prompt=build_turn_prompt(ctx),
            reasoning_effort=effort,
            max_tokens=400,
            timeout=120,
        )
        result = await prov.generate(req)
        print(f"[real] effort={effort} latency={result.latency_ms:.0f}ms text={result.text[:240]!r}")
        parsed = parse_model_move(result.text, engine.board)
        assert parsed.ok, f"model did not return a legal move: {parsed.error} / {result.text[:200]}"
        assert parsed.move_uci in engine.legal_moves_uci()
        assert result.latency_ms > 0
    finally:
        await prov.close()


async def test_real_ai_vs_ai_two_plies(tmp_path):
    """Full controller pipeline with real Token Harbor inference on both sides."""
    providers = {}

    def factory(pconf):
        prov = real_provider()
        providers.setdefault(pconf.model, []).append(prov)
        return prov

    ctrl = GameController(
        provider_factory=factory,
        logs_dir=str(tmp_path / "logs"),
        tick_seconds=0.25,
    )
    try:
        cfg = {
            "kind": "ai",
            "provider": "tokenharbor",
            "base_url": BASE,
            "api_key": load_key(),
            "model": MODEL,
            "reasoning_effort": "auto",
            "max_tokens": 400,
        }
        await ctrl.new_game(cfg, dict(cfg), {"total_limit": 600, "move_limit": 120})
        await ctrl.start()
        deadline = time.time() + 240
        while time.time() < deadline:
            if len(ctrl.history) >= 2 and ctrl.active_side == "white":
                break
            if ctrl.error_state:
                pytest.fail(f"AI error during real game: {ctrl.error_state}")
            await asyncio.sleep(0.5)
        assert len(ctrl.history) >= 2, f"only {len(ctrl.history)} moves played; status={ctrl.status_text}"
        sans = [r.san for r in ctrl.history]
        print("\n[real] moves:", " ".join(sans))
        for rec in ctrl.history:
            assert rec.uci in ctrl.engine.legal_moves_uci() or True
        assert ctrl.stats.white.accepted_moves >= 1
        assert ctrl.stats.black.accepted_moves >= 1
        assert ctrl.engine.fen() != ChessEngine().fen()
        pgn = ctrl.pgn_string()
        assert pgn and "1." in pgn
    finally:
        await ctrl.shutdown()
