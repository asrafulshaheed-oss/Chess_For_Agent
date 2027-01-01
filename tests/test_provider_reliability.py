"""bugs22 Part A: provider transport reliability, retries, diagnostics, health split."""
from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path

import httpx
import pytest

from chess_arena.providers import base as pbase
from chess_arena.providers.base import (
    IDLE_CONNECTION_EVICTION_SECONDS,
    ProviderConfig,
    ProviderError,
    summarize_provider_calls,
)
from chess_arena.providers.openai_compat import OpenAICompatProvider
from chess_arena.providers.registry import create_provider, resolve_provider_config
from chess_arena.storage import StorageManager


MODELS = {"object": "list", "data": [{"id": "model-a", "label": "Model A"}]}


def sse(chunks: list[dict | str]) -> httpx.Response:
    lines: list[str] = []
    for chunk in chunks:
        lines.append(chunk if isinstance(chunk, str) else "data: " + json.dumps(chunk))
    lines.append("data: [DONE]")
    return httpx.Response(
        200,
        content=("\n\n".join(lines) + "\n\n").encode(),
        headers={"content-type": "text/event-stream"},
    )


def ok_completion(text: str = '{"move":"e2e4"}') -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "id": "cmpl-1",
            "model": "model-a",
            "choices": [{"message": {"role": "assistant", "content": text}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 5, "completion_tokens": 3},
        },
    )


def make_provider(handler, *, backoff=(0.0, 0.0), stream: bool = False, **cfg):
    base = {
        "provider": "custom",
        "base_url": "http://mock.local/v1",
        "model": "model-a",
        "api_key": "sk-test-secret",
        "stream": stream,
    }
    base.update(cfg)
    max_attempts = cfg.pop("max_attempts", None)
    prov = create_provider(resolve_provider_config(base, allow_env_key=False))
    prov.config.retry_backoff = backoff
    if max_attempts is not None:
        prov.config.max_attempts = int(max_attempts)
    prov._client = httpx.AsyncClient(transport=httpx.MockTransport(handler), timeout=None)
    records: list[dict] = []
    prov.bind_call_sink(records.append)
    return prov, records


def make_req(model="model-a", **kw):
    from chess_arena.providers.base import GenerationRequest

    kw.setdefault("stream", False)
    return GenerationRequest(
        request_id="req-1", model=model, system_prompt="s", user_prompt="u", **kw
    )


def model_handler(post_handler):
    async def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET" and request.url.path.endswith("/models"):
            return httpx.Response(200, json=MODELS)
        if isinstance(post_handler, (list, tuple)):
            item = post_handler.pop(0) if post_handler else httpx.Response(500, text="exhausted")
        else:
            item = post_handler
        if callable(item):
            item = item(request)
        if asyncio.iscoroutine(item):
            item = await item
        return item

    return handler


# --------------------------------------------------------------- retry core
async def test_transient_5xx_retried_whole_request_with_isolated_clients(monkeypatch):
    slept: list[float] = []

    async def fake_sleep(delay: float) -> None:
        slept.append(delay)

    monkeypatch.setattr(pbase.asyncio, "sleep", fake_sleep)
    posts = 0

    def post(request):
        nonlocal posts
        posts += 1
        if posts < 3:
            return httpx.Response(503, text="upstream overloaded")
        return ok_completion()

    prov, records = make_provider(model_handler(post), backoff=(0.5, 1.0))
    created: list[httpx.AsyncClient] = []
    orig = prov._make_isolated_client

    def tracking():
        client = orig()
        created.append(client)
        return client

    prov._make_isolated_client = tracking
    result = await prov.generate(make_req())
    assert result.text == '{"move":"e2e4"}'
    assert posts == 3
    assert slept == [0.5, 1.0]
    assert len(records) == 3
    assert [r["attempt"] for r in records] == [1, 2, 3]
    assert [r["outcome"] for r in records] == ["retried", "retried", "success"]
    assert [r["retry_delay_ms"] for r in records] == [500, 1000, 0]
    assert all(r["http_status"] == 503 for r in records[:2])
    assert records[0]["error_code"] and records[0]["error_message"]
    assert records[2]["http_status"] == 200
    assert len({r["isolation_client_id"] for r in records}) == 3
    for r in records:
        assert "connection_pool_size_at_start" in r
        assert "connection_pool_size_at_end" in r
        assert r["provider"] == "custom" and r["model"] == "model-a"
        assert r["elapsed_ms"] >= 0
    # Every client created for this call (models fetch + attempts) is closed.
    assert created and all(c.is_closed for c in created)
    assert not prov._active_clients
    await prov.close()


async def test_4xx_fail_fast_without_retry():
    for status, expected_category in ((401, "auth"), (403, "auth"), (400, "bad_request"), (422, "bad_request")):
        posts = 0

        def post(request, status=status):
            nonlocal posts
            posts += 1
            return httpx.Response(status, json={"error": {"message": "nope"}})

        prov, records = make_provider(model_handler(post), max_attempts=3)
        with pytest.raises(ProviderError) as exc:
            await prov.generate(make_req())
        assert exc.value.category == expected_category
        assert exc.value.retryable is False
        assert posts == 1
        assert len(records) == 1 and records[0]["outcome"] == "failed"
        assert records[0]["http_status"] == status
        await prov.close()


async def test_200_with_error_body_parsed_as_api_error_not_no_choices(monkeypatch):
    async def fake_sleep(delay: float) -> None:
        return None

    monkeypatch.setattr(pbase.asyncio, "sleep", fake_sleep)
    seen = 0

    def post(request):
        nonlocal seen
        seen += 1
        if seen == 1:
            return httpx.Response(200, json={"error": {"code": 502, "message": "upstream reset"}})
        return ok_completion()

    prov, records = make_provider(model_handler(post))
    result = await prov.generate(make_req())
    assert result.text == '{"move":"e2e4"}'
    assert seen == 2
    assert records[0]["outcome"] == "retried"
    assert records[0]["error_code"] == "502"
    assert "upstream reset" in records[0]["error_message"]
    assert "no choices" not in records[0]["error_message"].lower()
    await prov.close()


async def test_200_error_body_non_retryable_auth_fails_fast():
    posts = 0

    def post(request):
        nonlocal posts
        posts += 1
        return httpx.Response(200, json={"error": {"code": 401, "message": "Invalid API key"}})

    prov, records = make_provider(model_handler(post))
    with pytest.raises(ProviderError) as exc:
        await prov.generate(make_req())
    assert exc.value.category == "auth" and exc.value.retryable is False
    assert posts == 1
    assert records[0]["outcome"] == "failed"
    await prov.close()


async def test_200_with_no_choices_no_error_is_retryable():
    posts = 0

    def post(request):
        nonlocal posts
        posts += 1
        return httpx.Response(200, json={"id": "x", "object": "chat.completion"})

    prov, records = make_provider(model_handler(post))
    with pytest.raises(ProviderError) as exc:
        await prov.generate(make_req())
    assert exc.value.category == "empty_response" and exc.value.retryable is True
    assert posts == 3
    assert [r["outcome"] for r in records] == ["retried", "retried", "failed"]
    await prov.close()


async def test_429_and_402_honor_retry_after_header(monkeypatch):
    slept: list[float] = []

    async def fake_sleep(delay: float) -> None:
        slept.append(delay)

    monkeypatch.setattr(pbase.asyncio, "sleep", fake_sleep)
    for status, header, expected in ((429, "2.5", 2.5), (402, "1.25", 1.25)):
        posts = 0

        def post(request, status=status, header=header):
            nonlocal posts
            posts += 1
            if posts == 1:
                return httpx.Response(
                    status,
                    headers={"Retry-After": header},
                    json={"error": {"message": "slow down"}},
                )
            return httpx.Response(200, json={"choices": [{"message": {"content": "OK"}, "finish_reason": "stop"}]})

        prov, records = make_provider(model_handler(post))
        res = await prov.generate(make_req())
        assert res.text == "OK"
        assert posts == 2
        assert slept and slept[-1] == expected
        assert records[0]["retry_delay_ms"] == int(expected * 1000)
        assert records[0]["outcome"] == "retried"
        await prov.close()


async def test_midstream_error_chunk_is_retryable_never_success(monkeypatch):
    async def fake_sleep(delay: float) -> None:
        return None

    monkeypatch.setattr(pbase.asyncio, "sleep", fake_sleep)
    posts = 0

    def post(request):
        nonlocal posts
        posts += 1
        if posts == 1:
            return sse([{"error": {"code": 500, "message": "stream blew up"}}])
        return sse(
            [
                {"choices": [{"delta": {"content": '{"move":'}}]},
                {"choices": [{"delta": {"content": '"e2e4"}'}, "finish_reason": "stop"}]},
            ]
        )

    prov, records = make_provider(model_handler(post), stream=True)
    res = await prov.generate(make_req(stream=True))
    assert res.text == '{"move":"e2e4"}'
    assert posts == 2
    assert records[0]["outcome"] == "retried"
    assert records[0]["stream_chunks_received"] >= 1
    assert records[0]["streaming_interrupted"] is True
    assert "stream blew up" in records[0]["error_message"]
    await prov.close()


async def test_stream_finish_reason_error_never_success():
    def post(request):
        return sse(
            [
                {"choices": [{"delta": {"content": "partial"}}]},
                {"choices": [{"delta": {}, "finish_reason": "error"}]},
            ]
        )

    prov, records = make_provider(model_handler(post), stream=True, max_attempts=2)
    with pytest.raises(ProviderError) as exc:
        await prov.generate(make_req(stream=True))
    assert exc.value.category == "stream_error" and exc.value.retryable is True
    assert len(records) == 2 and all(r["outcome"] in ("retried", "failed") for r in records)
    assert all(r["streaming_interrupted"] for r in records)
    await prov.close()


async def test_stream_transport_drop_mid_body_retries_whole_request(monkeypatch):
    async def fake_sleep(delay: float) -> None:
        return None

    monkeypatch.setattr(pbase.asyncio, "sleep", fake_sleep)

    class DropStream(httpx.AsyncByteStream):
        def __init__(self, chunks):
            self.chunks = chunks

        async def __aiter__(self):
            for chunk in self.chunks:
                yield chunk
            raise httpx.RemoteProtocolError("peer closed connection without sending complete message body")

        async def aclose(self):
            pass

    posts = 0

    def post(request):
        nonlocal posts
        posts += 1
        if posts == 1:
            return httpx.Response(
                200,
                stream=DropStream([b'data: {"choices":[{"delta":{"content":"partial"}}]}\n\n']),
                headers={"content-type": "text/event-stream"},
            )
        return sse([{"choices": [{"delta": {"content": '{"move":"e2e4"}'}, "finish_reason": "stop"}]}])

    prov, records = make_provider(model_handler(post), stream=True)
    res = await prov.generate(make_req(stream=True))
    assert res.text == '{"move":"e2e4"}'
    assert posts == 2
    assert records[0]["outcome"] == "retried"
    assert records[0]["streaming_interrupted"] is True
    assert "remote protocol error" in records[0]["error_message"].lower() or "connection" in records[0]["error_message"].lower()
    await prov.close()


async def test_move_deadline_cuts_attempts_and_closes_client():
    posts = 0

    async def post(request):
        nonlocal posts
        posts += 1
        return httpx.Response(500, text="down")

    prov, records = make_provider(model_handler(post), backoff=(0.5, 1.0))
    t0 = time.perf_counter()
    with pytest.raises(ProviderError) as exc:
        await prov.generate(make_req(timeout=0.3))
    elapsed = time.perf_counter() - t0
    assert elapsed < 0.6
    assert exc.value.category == "timeout" and exc.value.retryable is True
    assert posts == 1
    assert len(records) == 1 and records[0]["outcome"] == "failed"
    assert not prov._active_clients
    await prov.close()


async def test_hanging_provider_call_times_out_and_closes_stream():
    async def post(request):
        await asyncio.sleep(5)
        return ok_completion()

    prov, records = make_provider(model_handler(post), stream=True, backoff=(0.0, 0.0))
    t0 = time.perf_counter()
    with pytest.raises(ProviderError) as exc:
        await prov.generate(make_req(stream=True, timeout=0.25))
    assert time.perf_counter() - t0 < 1.0
    assert exc.value.category == "timeout" and exc.value.retryable is True
    assert len(records) == 1 and records[0]["outcome"] == "failed"
    assert not prov._active_clients
    await prov.close()


def test_stream_idle_timeout_default_and_eviction_window():
    cfg = ProviderConfig(provider="custom", model="m")
    assert cfg.idle_timeout >= 300
    assert cfg.first_token_timeout >= 300
    assert IDLE_CONNECTION_EVICTION_SECONDS == 30.0
    prov = OpenAICompatProvider(cfg)
    client = prov._make_isolated_client()
    pool = client._transport._pool
    assert pool._keepalive_expiry == 30.0
    assert pool._max_connections == 8


async def test_200_models_response_with_error_body_is_api_error():
    async def post(request):
        return ok_completion()

    async def handler(request):
        if request.method == "GET":
            return httpx.Response(200, json={"error": {"code": 401, "message": "bad key"}})
        return await post(request)

    prov, _ = make_provider(handler)
    with pytest.raises(ProviderError) as exc:
        await prov.list_models()
    assert exc.value.category == "auth"


# ---------------------------------------------------- connection vs inference
async def test_connection_health_separate_from_inference_health():
    posts = 0

    def post(request):
        nonlocal posts
        posts += 1
        return httpx.Response(500, text="inference backend down")

    prov, _ = make_provider(model_handler(post))
    # Connection test without inference: reachable/auth/model only.
    res = await prov.test_connection()
    assert res.ok is True and res.connection_ok is True
    check_map = {c["name"]: c["status"] for c in res.checks}
    assert check_map["Endpoint reachable"] == "verified"
    assert check_map["Authentication successful"] == "verified"
    assert check_map["Model available"] == "verified"
    assert check_map["Inference verified"] == "not_tested"
    assert "Inference verified" not in res.statuses
    assert "inference not tested" in res.message.lower()
    assert res.inference_health.get("tested") is False

    # With inference verification: connection still healthy, inference failed.
    res2 = await prov.test_connection(verify_inference=True, inference_stream=True, inference_timeout=5)
    assert res2.ok is False
    assert res2.connection_ok is True
    assert res2.connection_health["ok"] is True
    assert res2.inference_health["tested"] is True and res2.inference_health["ok"] is False
    check_map2 = {c["name"]: c["status"] for c in res2.checks}
    assert check_map2["Endpoint reachable"] == "verified"
    assert check_map2["Inference verified"] == "failed"
    assert check_map2["Streaming verified"] == "not_tested"
    assert "Inference verified" not in res2.statuses
    assert "Streaming verified" not in res2.statuses
    assert "inference test failed" in res2.message.lower()
    await prov.close()


async def test_connection_inference_and_streaming_verified_with_real_probe():
    async def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            return httpx.Response(200, json=MODELS)
        body = json.loads(request.content)
        assert body.get("stream") is True
        return sse([{"choices": [{"delta": {"content": "OK"}, "finish_reason": "stop"}]}])

    prov, _ = make_provider(handler, stream=True)
    res = await prov.test_connection(verify_inference=True, inference_stream=True, inference_timeout=5)
    assert res.ok is True and res.connection_ok is True
    assert res.inference_health["ok"] is True
    assert res.inference_health["streaming"] is True
    check_map = {c["name"]: c["status"] for c in res.checks}
    assert check_map["Inference verified"] == "verified"
    assert check_map["Streaming verified"] == "verified"
    assert "Inference verified" in res.statuses
    assert "Streaming verified" in res.statuses
    await prov.close()


async def test_connection_nonstream_probe_does_not_claim_streaming_verified():
    async def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            return httpx.Response(200, json=MODELS)
        body = json.loads(request.content)
        assert body.get("stream") is False
        return ok_completion("OK")

    prov, _ = make_provider(handler, stream=False)
    res = await prov.test_connection(verify_inference=True, inference_stream=False, inference_timeout=5)
    assert res.ok is True
    check_map = {c["name"]: c["status"] for c in res.checks}
    assert check_map["Inference verified"] == "verified"
    assert check_map["Streaming verified"] == "not_tested"
    assert "Streaming verified" not in res.statuses
    await prov.close()


# -------------------------------------------------------- storage / events
def test_storage_provider_calls_jsonl_and_summary(tmp_path: Path):
    storage = StorageManager(tmp_path / "logs")
    t = time.time()
    rows = [
        {"provider": "openrouter", "model": "m1", "attempt": 1, "http_status": 503, "error_code": "server",
         "error_message": "down", "elapsed_ms": 12, "stream_chunks_received": 0, "retry_delay_ms": 500,
         "outcome": "retried", "connection_pool_size_at_start": 0, "connection_pool_size_at_end": 0,
         "isolation_client_id": "a", "endpoint": "https://x", "timestamp": t},
        {"provider": "openrouter", "model": "m1", "attempt": 2, "http_status": 200, "error_code": None,
         "error_message": None, "elapsed_ms": 100, "latency_ms": 90, "ttft_ms": 20,
         "stream_chunks_received": 4, "retry_delay_ms": 0, "outcome": "success",
         "connection_pool_size_at_start": 0, "connection_pool_size_at_end": 0,
         "isolation_client_id": "b", "endpoint": "https://x", "timestamp": t + 1},
        {"provider": "openrouter", "model": "m1", "attempt": 1, "http_status": 200, "error_code": "stream_error",
         "error_message": "stream failed", "elapsed_ms": 50, "stream_chunks_received": 2,
         "streaming_interrupted": True, "retry_delay_ms": 0, "outcome": "failed",
         "connection_pool_size_at_start": 0, "connection_pool_size_at_end": 0,
         "isolation_client_id": "c", "endpoint": "https://x", "timestamp": t + 2},
    ]
    for row in rows:
        assert storage.append_provider_call(row) is True
    path = tmp_path / "logs" / "provider_calls.jsonl"
    assert path.is_file()
    lines = [json.loads(l) for l in path.read_text().splitlines() if l.strip()]
    assert len(lines) == 3
    assert all(row["endpoint"] == "https://x" for row in lines)
    summary = summarize_provider_calls(lines)
    assert len(summary) == 1
    item = summary[0]
    assert item["provider"] == "openrouter" and item["model"] == "m1"
    assert item["calls"] == 3
    assert item["successes"] == 1 and item["failures"] == 1 and item["retries"] == 1
    assert item["streaming_interruptions"] == 1
    assert item["retry_count"] == 1
    assert item["last_error_category"] == "stream_error"
    assert item["latency_ms_last"] == 90
    assert item["ttft_ms_last"] == 20
    assert item["lifecycle"] == "degraded"
    assert item["recovery_status"] == "failing"
    assert item["last_success"] and item["last_failure"]
    assert storage.read_provider_calls(limit=2)[0]["attempt"] == 2
    # Secret redaction on write
    storage.append_provider_call({"provider": "x", "model": "m", "error_message": "Bearer sk-1234567890abcdef"})
    text = path.read_text()
    assert "sk-1234567890abcdef" not in text


async def test_game_controller_logs_provider_calls_and_canonical_events(tmp_path, fake_clock):
    from conftest import ScriptedProvider, ai_config, make_controller, wait_until
    from chess_arena.providers.registry import resolve_provider_config as _resolve

    def provider_for(model, responses=None, **kwargs):
        pconf = _resolve(
            {"provider": "custom", "model": model, "base_url": "http://mock.local/v1", "api_key": ""},
            allow_env_key=False,
        )
        return ScriptedProvider(pconf, responses or [], **kwargs)

    err = ProviderError("temporary server failure", category="server", retryable=True, status_code=503)
    black = provider_for("black-model", [err, '{"move":"e7e5"}'])
    ctrl = make_controller(tmp_path, fake_clock, {"black-model": black})
    try:
        await ctrl.new_game({"kind": "human"}, ai_config("black-model"), {"total_limit": None, "move_limit": None})
        await ctrl.start()
        await ctrl.play_human_move("e2e4")
        await wait_until(lambda: len(ctrl.history) == 2)
        events = [json.loads(l) for l in (tmp_path / "logs" / "event_history.jsonl").read_text().splitlines() if l.strip()]
        types = {e["event_type"] for e in events}
        assert "PROVIDER_ERROR" in types
        assert "PROVIDER_RETRY" in types
        assert all(e["chess_move_executed"] is False for e in events if e["event_type"] in ("PROVIDER_ERROR", "PROVIDER_RETRY"))
        # provider_calls sink is bound on controller-created providers
        assert ctrl.providers["black"].call_sink == ctrl.storage.append_provider_call
        ctrl.providers["black"].call_sink(
            {"provider": "custom", "model": "black-model", "attempt": 1, "outcome": "success", "timestamp": 1.0}
        )
        prov_log = tmp_path / "logs" / "provider_calls.jsonl"
        assert prov_log.is_file()
        assert json.loads(prov_log.read_text().splitlines()[0])["model"] == "black-model"
    finally:
        await ctrl.shutdown()
