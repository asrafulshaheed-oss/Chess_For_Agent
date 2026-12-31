"""FastAPI server: REST control API, WebSocket live updates, static web UI."""
from __future__ import annotations

import asyncio
import contextlib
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
from .providers.base import ProviderError
from .providers.registry import create_provider, provider_defaults, resolve_provider_config
from .security import SecurityError, sanitize_error_for_client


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
            yield
        finally:
            if manage_lifecycle and owns_controller:
                await ctrl.shutdown()

    app = FastAPI(title="Chess Arena", version=__version__, lifespan=lifespan)
    app.state.controller = ctrl

    # ------------------------------------------------------------ middleware
    @app.middleware("http")
    async def security_middleware(request: Request, call_next):
        # Same-origin enforcement for state-changing requests (CSRF guard).
        if request.method in ("POST", "PUT", "PATCH", "DELETE"):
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
        try:
            pconf = resolve_provider_config(payload)
        except ConfigError as exc:
            raise HTTPException(status_code=422, detail=str(exc))
        return pconf, create_provider(pconf)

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
        try:
            result = await provider.test_connection()
            return {
                "ok": result.ok,
                "message": result.message,
                "latency_ms": result.latency_ms,
                "models": [m.to_dict() for m in result.models],
                "capabilities": result.capabilities.to_dict() if result.capabilities else None,
                "model_found": result.model_found,
                "verified_layers": result.verified_layers,
                "details": result.details,
                "provider": pconf.provider,
                "provider_label": PROVIDER_LABELS.get(pconf.provider, pconf.provider),
                "base_url": pconf.base_url,
            }
        finally:
            await provider.close()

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
    async def api_game_new(payload: dict[str, Any] = Body(default_factory=dict)):
        state = await ctrl.new_game(
            payload.get("white") or {},
            payload.get("black") or {},
            payload.get("clock") or {},
        )
        return {"ok": True, "state": state}

    @app.post("/api/game/start")
    async def api_game_start():
        state = await ctrl.start()
        return {"ok": True, "state": state}

    @app.post("/api/game/move")
    async def api_game_move(payload: dict[str, Any] = Body(default_factory=dict)):
        move = payload.get("move")
        promotion = payload.get("promotion")
        record = await ctrl.play_human_move(move, promotion)
        return {"ok": True, "move": record, "state": ctrl.get_state()}

    @app.post("/api/game/undo")
    async def api_game_undo(payload: dict[str, Any] = Body(default_factory=dict)):
        side = payload.get("side") if isinstance(payload, dict) else None
        result = await ctrl.undo(side)
        return {"ok": True, **result}

    @app.post("/api/game/pause")
    async def api_game_pause():
        state = await ctrl.pause()
        return {"ok": True, "state": state}

    @app.post("/api/game/resume")
    async def api_game_resume():
        state = await ctrl.resume()
        return {"ok": True, "state": state}

    @app.post("/api/game/resign")
    async def api_game_resign(payload: dict[str, Any] = Body(default_factory=dict)):
        side = payload.get("side") if isinstance(payload, dict) else None
        state = await ctrl.resign(side)
        return {"ok": True, "state": state}

    @app.post("/api/game/retry")
    async def api_game_retry():
        state = await ctrl.retry_move()
        return {"ok": True, "state": state}

    @app.post("/api/game/clock")
    async def api_game_clock(payload: dict[str, Any] = Body(default_factory=dict)):
        state = await ctrl.update_clock(payload.get("total_limit"), payload.get("move_limit"))
        return {"ok": True, "state": state}

    @app.post("/api/game/swap_player")
    async def api_game_swap_player(payload: dict[str, Any] = Body(default_factory=dict)):
        side = str(payload.get("side") or "").strip().lower()
        config = {k: v for k, v in payload.items() if k != "side"}
        state = await ctrl.swap_player(side, config)
        return {"ok": True, "state": state}

    @app.post("/api/game/chat")
    async def api_game_chat(payload: dict[str, Any] = Body(default_factory=dict)):
        state = await ctrl.add_human_chat(payload.get("text"))
        return {"ok": True, "state": state}

    @app.post("/api/game/reasoning")
    async def api_game_reasoning(payload: dict[str, Any] = Body(default_factory=dict)):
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
        except Exception:  # noqa: BLE001 - connection closed / cancelled
            pass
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
