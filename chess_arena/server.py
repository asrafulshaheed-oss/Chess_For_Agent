"""FastAPI server: REST control API, WebSocket live updates, static web UI."""
from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from fastapi import Body, FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles

from . import __version__
from .config import (
    ConfigError,
    PROVIDER_LABELS,
    WEB_DIR,
    load_dotenv,
    redact_secrets,
)
from .game import GameController, GameError
from .providers.base import ProviderError, summarize_provider_calls
from .providers.registry import create_provider, provider_defaults, resolve_provider_config
from .security import SecurityError, sanitize_error_for_client

logger = logging.getLogger(__name__)


def create_app(controller: GameController | None = None, *, manage_lifecycle: bool = True) -> FastAPI:
    """Create the FastAPI application.

    ``controller`` can be injected by tests (with fake providers / clocks).
    """
    load_dotenv()
    owns_controller = controller is None
    ctrl = controller or GameController()

    @contextlib.asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.controller = ctrl
        try:
            try:
                await ctrl.restore()
            except Exception as exc:  # noqa: BLE001 - restore failure must not stop startup
                logger.warning("State restore failed on startup: %s: %s", type(exc).__name__, exc)
            yield
        finally:
            if manage_lifecycle and owns_controller:
                await ctrl.shutdown()

    app = FastAPI(title="Chess Arena", version=__version__, lifespan=lifespan)
    app.state.controller = ctrl

    _MUTATION_METHODS = ("POST", "PUT", "PATCH", "DELETE")
    _HUMAN_ACTORS = {"", "human", "user", "owner", "browser"}

    def _human_actor(value: Any) -> bool:
        return str(value or "").strip().lower() in _HUMAN_ACTORS

    def _request_actor(request: Request, payload: Any = None) -> str:
        for header in ("x-chess-actor", "x-actor", "x-ai-player", "x-player-actor"):
            val = request.headers.get(header)
            if val:
                return val.strip().lower()
        q = request.query_params.get("actor")
        if q:
            return q.strip().lower()
        if isinstance(payload, dict):
            for key in ("actor", "requester", "player_actor"):
                if payload.get(key) is not None:
                    return str(payload[key]).strip().lower()
        return "human"

    def _cheat_response(route: str, reason: str, actor: str, payload: Any = None) -> JSONResponse:
        try:
            ctrl.record_cheat_attempt(
                actor=actor or "unknown",
                route=route,
                method="POST",
                reason=reason,
                payload=payload,
            )
        except Exception:  # noqa: BLE001 - audit failure must still reject
            pass
        return JSONResponse(
            status_code=403,
            content={
                "error": {
                    "code": "ai_forbidden",
                    "message": "AI players may only propose a legal move through /api/move; this action was rejected and audited.",
                }
            },
        )

    def _guard_payload_actor(request: Request, payload: Any, route: str) -> JSONResponse | None:
        actor = _request_actor(request, payload)
        if not _human_actor(actor):
            return _cheat_response(route, "AI actor attempted a control/state-mutating action", actor, payload)
        return None

    async def _guard_route_actor(request: Request, route: str) -> JSONResponse | None:
        """Guard a mutating route that has no declared body parameter.

        Reads an optional JSON body only to detect an ``actor`` claim so an AI
        cannot bypass the HTTP actor check by putting it in the request body.
        """
        payload: Any = None
        try:
            raw = await request.body()
            if raw:
                try:
                    payload = json.loads(raw)
                except (ValueError, json.JSONDecodeError):
                    payload = raw[:200].decode("utf-8", errors="replace")
        except Exception:  # noqa: BLE001 - malformed/unreadable body is not a cheat proof
            payload = None
        actor = _request_actor(request, payload if isinstance(payload, dict) else None)
        if not _human_actor(actor):
            return _cheat_response(route, "AI actor attempted a control/state-mutating action", actor, payload)
        return None

    # ------------------------------------------------------------ middleware
    @app.middleware("http")
    async def security_middleware(request: Request, call_next):
        # Same-origin enforcement for state-changing requests (CSRF guard).
        if request.method in _MUTATION_METHODS:
            path = request.url.path
            if path.startswith("/api/") and path != "/api/move":
                actor = _request_actor(request)
                if not _human_actor(actor):
                    return _cheat_response(
                        path,
                        "AI actor attempted a state-mutating route other than /api/move",
                        actor,
                        {"query": str(request.url.query)[:200]},
                    )
            origin = request.headers.get("origin")
            if origin:
                try:
                    origin_host = urlsplit(origin).netloc.lower()
                except ValueError:
                    origin_host = ""
                host = (request.headers.get("host") or "").lower()
                if origin_host and host and origin_host != host:
                    return JSONResponse(
                        status_code=403,
                        content={"error": {"code": "cross_origin", "message": "Cross-origin request blocked."}},
                    )
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        # The bundled static offline edition (/offline) is a self-contained
        # single-file app whose inline script must execute, and which may call
        # user-configured providers directly from the browser. The backend UI
        # keeps the strict self-only CSP.
        if request.url.path != "/offline":
            response.headers.setdefault(
                "Content-Security-Policy",
                "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
                "connect-src 'self' ws: wss:; script-src 'self'; font-src 'self' data:",
            )
        response.headers.setdefault("Cache-Control", "no-store")
        return response

    # ------------------------------------------------------- error handlers
    @app.exception_handler(GameError)
    async def game_error_handler(request: Request, exc: GameError):
        return JSONResponse(
            status_code=exc.status,
            content={"error": {"code": exc.code, "message": sanitize_error_for_client(exc.message)}},
        )

    @app.exception_handler(SecurityError)
    async def security_error_handler(request: Request, exc: SecurityError):
        return JSONResponse(
            status_code=403,
            content={"error": {"code": exc.code, "message": sanitize_error_for_client(str(exc))}},
        )

    # ---------------------------------------------------------------- static
    if WEB_DIR.is_dir():
        app.mount("/static", StaticFiles(directory=str(WEB_DIR), check_dir=False), name="static")

    @app.get("/")
    async def index():
        index_path = WEB_DIR / "index.html"
        if not index_path.is_file():
            return JSONResponse(status_code=500, content={"error": "Frontend assets missing."})
        return FileResponse(str(index_path))

    @app.get("/offline", include_in_schema=False)
    async def offline_demo():
        offline_path = Path(WEB_DIR).parent / "index.html"
        if not offline_path.is_file():
            return JSONResponse(status_code=404, content={"error": "Static offline edition not bundled."})
        return FileResponse(str(offline_path))

    # --------------------------------------------------------------- health
    @app.get("/api/health")
    async def health():
        return {
            "ok": True,
            "name": "Chess Arena",
            "version": __version__,
            "state": ctrl.state,
        }

    @app.get("/api/providers")
    async def api_providers():
        return provider_defaults()

    # ------------------------------------------------------- provider helpers
    def _provider_from_payload(payload: dict[str, Any]):
        # Provider test/model/capability probes may run from the mid-game swap
        # modal with the API key field left blank ("keep current key"). Reuse
        # the active player's key/base only for the same provider so the old
        # key can never leak to a different provider.
        data = dict(payload or {})
        side_val = str(data.pop("side", "") or "").strip().lower()
        if side_val in ("white", "black"):
            cfg = ctrl.configs.get(side_val)
            if cfg is not None and cfg.kind == "ai":
                prov = str(data.get("provider") or cfg.provider).strip().lower()
                if prov == cfg.provider:
                    if not str(data.get("api_key") or "").strip():
                        data["api_key"] = cfg.api_key
                    if not str(data.get("base_url") or "").strip():
                        data["base_url"] = cfg.base_url
        try:
            pconf = resolve_provider_config(data)
        except ConfigError as exc:
            raise HTTPException(status_code=422, detail=str(exc))
        provider = create_provider(pconf)
        binder = getattr(provider, "bind_call_sink", None)
        storage = getattr(ctrl, "storage", None)
        if callable(binder) and storage is not None:
            binder(storage.append_provider_call)
        return pconf, provider

    @app.post("/api/providers/models")
    async def api_provider_models(payload: dict[str, Any] = Body(default_factory=dict)):
        try:
            pconf, provider = _provider_from_payload(payload)
        except HTTPException as exc:
            return JSONResponse(status_code=exc.status_code, content={"ok": False, "error": str(exc.detail)})
        try:
            models = await provider.list_models()
            return {
                "ok": True,
                "provider": pconf.provider,
                "base_url": pconf.base_url,
                "models": [m.to_dict() for m in models],
            }
        except ProviderError as exc:
            return JSONResponse(status_code=200, content={"ok": False, "error": exc.message, "category": exc.category})
        finally:
            await provider.close()

    @app.post("/api/providers/test")
    async def api_provider_test(payload: dict[str, Any] = Body(default_factory=dict)):
        try:
            pconf, provider = _provider_from_payload(payload)
        except HTTPException as exc:
            return JSONResponse(status_code=exc.status_code, content={"ok": False, "error": str(exc.detail)})
        payload = payload if isinstance(payload, dict) else {}
        verify_inference = bool(payload.get("verify_inference", False))
        inference_stream = bool(payload.get("inference_stream", True))
        try:
            inference_timeout = float(payload.get("inference_timeout", 30.0))
        except (TypeError, ValueError):
            inference_timeout = 30.0
        inference_timeout = max(5.0, min(120.0, inference_timeout))
        try:
            import inspect

            try:
                sig = inspect.signature(provider.test_connection)
                accepts_verify = "verify_inference" in sig.parameters or any(
                    prm.kind == inspect.Parameter.VAR_KEYWORD for prm in sig.parameters.values()
                )
            except (TypeError, ValueError):
                accepts_verify = False
            if accepts_verify:
                result = await provider.test_connection(
                    verify_inference=verify_inference,
                    inference_stream=inference_stream,
                    inference_timeout=inference_timeout,
                )
            else:
                result = await provider.test_connection()
            return {
                "ok": result.ok,
                "connection_ok": result.connection_ok,
                "message": result.message,
                "latency_ms": result.latency_ms,
                "models": [m.to_dict() for m in result.models],
                "capabilities": result.capabilities.to_dict() if result.capabilities else None,
                "model_found": result.model_found,
                "verified_layers": result.verified_layers,
                "statuses": result.statuses,
                "checks": result.checks,
                "connection_health": result.connection_health,
                "inference_health": result.inference_health,
                "details": result.details,
                "provider": pconf.provider,
                "provider_label": PROVIDER_LABELS.get(pconf.provider, pconf.provider),
                "base_url": pconf.base_url,
            }
        finally:
            await provider.close()

    @app.get("/api/providers/diagnostics")
    async def api_provider_diagnostics(limit: int = 200):
        storage = getattr(ctrl, "storage", None)
        calls: list[dict[str, Any]] = []
        if storage is not None:
            try:
                calls = storage.read_provider_calls(limit=max(1, min(2000, int(limit))))
            except Exception:  # noqa: BLE001 - diagnostics never break API
                calls = []
        return {
            "ok": True,
            "calls": calls,
            "summary": summarize_provider_calls(calls),
            "provider_calls_log": str(getattr(storage, "provider_calls_path", "logs/provider_calls.jsonl")),
            "generated_at": time.time(),
        }

    @app.post("/api/providers/capabilities")
    async def api_provider_capabilities(payload: dict[str, Any] = Body(default_factory=dict)):
        try:
            pconf, provider = _provider_from_payload(payload)
        except HTTPException as exc:
            return JSONResponse(status_code=exc.status_code, content={"ok": False, "error": str(exc.detail)})
        try:
            model = str(payload.get("model") or "").strip()
            if not model:
                try:
                    models = await provider.list_models()
                    model = models[0].id if models else ""
                except ProviderError:
                    model = ""
            caps = await provider.detect_capabilities(model)
            return {"ok": True, "model": model, "capabilities": caps.to_dict()}
        finally:
            await provider.close()

    # ------------------------------------------------------------- game API
    @app.post("/api/game/new")
    async def api_game_new(request: Request, payload: dict[str, Any] = Body(default_factory=dict)):
        blocked = _guard_payload_actor(request, payload, "/api/game/new")
        if blocked is not None:
            return blocked
        state = await ctrl.new_game(
            payload.get("white") or {},
            payload.get("black") or {},
            payload.get("clock") or {},
            options=payload.get("options"),
        )
        return {"ok": True, "state": state}

    @app.post("/api/game/options")
    async def api_game_options(request: Request, payload: dict[str, Any] = Body(default_factory=dict)):
        blocked = _guard_payload_actor(request, payload, "/api/game/options")
        if blocked is not None:
            return blocked
        state = await ctrl.update_options({k: v for k, v in payload.items() if k != "actor"})
        return {"ok": True, "state": state}

    @app.post("/api/game/start")
    async def api_game_start(request: Request):
        blocked = await _guard_route_actor(request, "/api/game/start")
        if blocked is not None:
            return blocked
        state = await ctrl.start()
        return {"ok": True, "state": state}

    @app.post("/api/game/move")
    async def api_game_move(request: Request, payload: dict[str, Any] = Body(default_factory=dict)):
        actor = _request_actor(request, payload)
        if not _human_actor(actor):
            return _cheat_response(
                "/api/game/move",
                "AI actor used the human move route instead of /api/move",
                actor,
                payload,
            )
        allowed = {"move", "promotion", "comment", "actor"}
        extra = sorted(k for k in payload if k not in allowed)
        if extra:
            return _cheat_response(
                "/api/game/move",
                f"disallowed field(s) on move endpoint: {', '.join(extra)}",
                actor or "ai",
                payload,
            )
        move = payload.get("move")
        promotion = payload.get("promotion")
        record = await ctrl.play_human_move(move, promotion)
        return {"ok": True, "move": record, "state": ctrl.get_state()}

    @app.post("/api/move")
    async def api_move(request: Request, payload: dict[str, Any] = Body(default_factory=dict)):
        """The single authoritative AI move-proposal channel: {move, comment}."""
        actor = _request_actor(request, payload)
        allowed_ai = {"move", "comment", "actor", "request_id", "turn_id", "state_version"}
        allowed_human = {"move", "comment", "promotion", "actor"}
        extra = sorted(k for k in payload if k not in (allowed_ai | allowed_human))
        if extra:
            return _cheat_response(
                "/api/move",
                f"disallowed state-mutating field(s) on /api/move: {', '.join(extra)}",
                actor if not _human_actor(actor) else "ai",
                payload,
            )
        if not _human_actor(actor):
            if "promotion" in payload:
                return _cheat_response(
                    "/api/move",
                    "AI move proposals must use a full UCI move string (promotion suffix), not a promotion field",
                    actor,
                    payload,
                )
            record = await ctrl.submit_ai_move_proposal(
                payload.get("move"),
                payload.get("comment", ""),
                request_id=payload.get("request_id"),
                turn_id=payload.get("turn_id"),
                state_version=payload.get("state_version"),
            )
            return {"ok": True, "move": record, "state": ctrl.get_state()}
        record = await ctrl.play_human_move(payload.get("move"), payload.get("promotion"))
        return {"ok": True, "move": record, "state": ctrl.get_state()}

    @app.post("/api/game/undo")
    async def api_game_undo(request: Request, payload: dict[str, Any] = Body(default_factory=dict)):
        blocked = _guard_payload_actor(request, payload, "/api/game/undo")
        if blocked is not None:
            return blocked
        side = payload.get("side") if isinstance(payload, dict) else None
        result = await ctrl.undo(side)
        return {"ok": True, **result}

    @app.post("/api/game/pause")
    async def api_game_pause(request: Request):
        blocked = await _guard_route_actor(request, "/api/game/pause")
        if blocked is not None:
            return blocked
        state = await ctrl.pause()
        return {"ok": True, "state": state}

    @app.post("/api/game/resume")
    async def api_game_resume(request: Request):
        blocked = await _guard_route_actor(request, "/api/game/resume")
        if blocked is not None:
            return blocked
        state = await ctrl.resume()
        return {"ok": True, "state": state}

    @app.post("/api/game/resign")
    async def api_game_resign(request: Request, payload: dict[str, Any] = Body(default_factory=dict)):
        blocked = _guard_payload_actor(request, payload, "/api/game/resign")
        if blocked is not None:
            return blocked
        side = payload.get("side") if isinstance(payload, dict) else None
        state = await ctrl.resign(side)
        return {"ok": True, "state": state}

    @app.post("/api/game/retry")
    async def api_game_retry(request: Request):
        blocked = await _guard_route_actor(request, "/api/game/retry")
        if blocked is not None:
            return blocked
        state = await ctrl.retry_move()
        return {"ok": True, "state": state}

    @app.post("/api/game/clock")
    async def api_game_clock(request: Request, payload: dict[str, Any] = Body(default_factory=dict)):
        blocked = _guard_payload_actor(request, payload, "/api/game/clock")
        if blocked is not None:
            return blocked
        state = await ctrl.update_clock(payload.get("total_limit"), payload.get("move_limit"))
        return {"ok": True, "state": state}

    @app.post("/api/game/swap_player")
    async def api_game_swap_player(request: Request, payload: dict[str, Any] = Body(default_factory=dict)):
        blocked = _guard_payload_actor(request, payload, "/api/game/swap_player")
        if blocked is not None:
            return blocked
        side = str(payload.get("side") or "").strip().lower()
        config = {k: v for k, v in payload.items() if k not in ("side", "actor")}
        state = await ctrl.swap_player(side, config)
        return {"ok": True, "state": state}

    @app.post("/api/game/chat")
    async def api_game_chat(request: Request, payload: dict[str, Any] = Body(default_factory=dict)):
        blocked = _guard_payload_actor(request, payload, "/api/game/chat")
        if blocked is not None:
            return blocked
        state = await ctrl.add_human_chat(payload.get("text"))
        return {"ok": True, "state": state}

    @app.post("/api/game/reasoning")
    async def api_game_reasoning(request: Request, payload: dict[str, Any] = Body(default_factory=dict)):
        blocked = _guard_payload_actor(request, payload, "/api/game/reasoning")
        if blocked is not None:
            return blocked
        state = await ctrl.update_reasoning(payload.get("side"), payload.get("reasoning_effort"))
        return {"ok": True, "state": state}

    @app.get("/api/game/state")
    async def api_game_state():
        return {"ok": True, "state": ctrl.get_state()}

    @app.get("/api/game/pgn")
    async def api_game_pgn():
        pgn = ctrl.pgn_string()
        return PlainTextResponse(
            pgn,
            media_type="application/x-chess-pgn",
            headers={"Content-Disposition": 'attachment; filename="chess_arena_match.pgn"'},
        )

    @app.get("/api/game/events")
    async def api_game_events():
        return {"ok": True, "match_id": ctrl.match_id, "events": ctrl.audit_events()}

    @app.get("/api/game/stats")
    async def api_game_stats():
        return {"ok": True, "match_id": ctrl.match_id, "stats": ctrl.stats.to_dict(), "result": ctrl.result}

    @app.get("/api/game/activity")
    async def api_game_activity():
        state = ctrl.get_state(include_events=False)
        return {
            "ok": True,
            "match_id": ctrl.match_id,
            "activity": state.get("activity"),
            "thinking": state.get("thinking"),
            "thinking_side": state.get("thinking_side"),
            "thinking_elapsed_s": state.get("thinking_elapsed_s"),
        }

    @app.get("/api/game/context")
    async def api_game_context():
        """AI Context Inspector feed: exactly what each AI last received."""
        state = ctrl.get_state(include_events=False)
        return {
            "ok": True,
            "match_id": ctrl.match_id,
            "ai_contexts": state.get("ai_contexts"),
            "ai_context_history": state.get("ai_context_history", []),
            "event_history": state.get("event_history", []),
            "chess_history": state.get("chess_history", []),
        }

    # --------------------------------------------------------- match memory API
    @app.get("/api/memory")
    async def api_memory_list(limit: int = 100, offset: int = 0):
        listing = ctrl.list_match_history(limit=limit, offset=offset)
        return {
            "ok": True,
            **listing,
            "memory": {
                "enabled": bool(ctrl.options.get("previous_match_memory", True)),
                "scope": ctrl.options.get("memory_scope", "shared"),
                "budget_chars": ctrl.options.get("memory_budget_chars"),
            },
            "storage": ctrl.storage.status(),
        }

    @app.get("/api/memory/search")
    async def api_memory_search(
        q: str = "",
        side: str | None = None,
        result: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ):
        found = ctrl.search_match_history(q, side=side, result=result, limit=limit, offset=offset)
        return {"ok": True, "query": q, **found}

    @app.get("/api/memory/export")
    async def api_memory_export():
        package = ctrl.export_memory()
        return JSONResponse(
            content=package,
            headers={
                "Content-Disposition": 'attachment; filename="chess_arena_memory_export.json"',
            },
        )

    @app.post("/api/memory/delete")
    async def api_memory_delete_many(request: Request, payload: dict[str, Any] = Body(default_factory=dict)):
        blocked = _guard_payload_actor(request, payload, "/api/memory/delete")
        if blocked is not None:
            return blocked
        ids = payload.get("ids")
        if not isinstance(ids, list):
            raise HTTPException(status_code=422, detail="ids must be a list of match ids")
        result = await ctrl.delete_matches([str(x) for x in ids])
        return {"ok": True, **result}

    @app.delete("/api/memory")
    async def api_memory_clear(request: Request):
        blocked = await _guard_route_actor(request, "/api/memory")
        if blocked is not None:
            return blocked
        result = await ctrl.clear_match_history()
        return {"ok": True, **result}

    @app.post("/api/memory/clear")
    async def api_memory_clear_post(request: Request):
        blocked = _guard_payload_actor(request, {}, "/api/memory/clear")
        if blocked is not None:
            return blocked
        result = await ctrl.clear_match_history()
        return {"ok": True, **result}

    @app.get("/api/memory/{match_id}")
    async def api_memory_detail(match_id: str):
        record = ctrl.get_match_record(match_id)
        if record is None:
            raise GameError("Match record not found.", code="not_found", status=404)
        return {"ok": True, "match": record}

    @app.delete("/api/memory/{match_id}")
    async def api_memory_delete(match_id: str, request: Request):
        blocked = await _guard_route_actor(request, f"/api/memory/{match_id[:80]}")
        if blocked is not None:
            return blocked
        result = await ctrl.delete_match(match_id)
        return {"ok": True, **result}

    # -------------------------------------------------------------- websocket
    @app.websocket("/ws")
    async def websocket_endpoint(ws: WebSocket):
        await ws.accept()
        queue = ctrl.subscribe()
        try:
            await ws.send_json({"type": "state", "state": ctrl.get_state()})
            while True:
                try:
                    message = await asyncio.wait_for(queue.get(), timeout=15.0)
                except asyncio.TimeoutError:
                    await ws.send_json({"type": "ping"})
                    continue
                await ws.send_json(message)
        except WebSocketDisconnect:
            pass
        except Exception as exc:  # noqa: BLE001 - connection closed / cancelled
            logger.debug("WebSocket closed: %s: %s", type(exc).__name__, exc)
        finally:
            ctrl.unsubscribe(queue)

    return app


# Convenience for `uvicorn chess_arena.server:app`
app = None


def get_app() -> FastAPI:
    global app
    if app is None:
        app = create_app()
    return app
