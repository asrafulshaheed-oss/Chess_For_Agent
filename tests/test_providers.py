"""Provider adapter tests using mocked HTTP transports (no real network)."""
from __future__ import annotations

import asyncio
import json

import httpx
import pytest

from chess_arena.providers.base import GenerationRequest, ProviderError
from chess_arena.providers.colab import decode_llama_props, levels_from_template, off_in_template
from chess_arena.providers.registry import create_provider, resolve_provider_config
from chess_arena.reasoning import (
    ReasoningCapabilities,
    normalize_level,
    parse_provider_reasoning_block,
    sort_levels,
    validate_effort_choice,
)


def make_provider(kind: str, handler, **cfg):
    base = {"provider": kind, "model": "test-model", "api_key": "sk-test-secret", "base_url": ""}
    base.update(cfg)
    pconf = resolve_provider_config(base, allow_env_key=False)
    prov = create_provider(pconf)
    prov._client = httpx.AsyncClient(transport=httpx.MockTransport(handler), timeout=None)
    return prov


def req(model: str = "test-model", effort: str = "auto", **kw) -> GenerationRequest:
    return GenerationRequest(
        request_id="req-1",
        model=model,
        system_prompt="system",
        user_prompt="user",
        reasoning_effort=effort,
        **kw,
    )


def sse_response(chunks: list[dict | str], *, usage: dict | None = None) -> httpx.Response:
    lines = []
    for chunk in chunks:
        if isinstance(chunk, str):
            lines.append(chunk)
        else:
            lines.append("data: " + json.dumps(chunk))
    lines.append("data: [DONE]")
    body = "\n\n".join(lines) + "\n\n"
    return httpx.Response(200, content=body.encode(), headers={"content-type": "text/event-stream"})


class SlowStream(httpx.AsyncByteStream):
    def __init__(self, chunks: list[tuple[float, bytes]]) -> None:
        self.chunks = chunks

    async def __aiter__(self):
        for delay, data in self.chunks:
            if delay:
                await asyncio.sleep(delay)
            yield data

    async def aclose(self) -> None:
        pass


# ======================================================================
# Token Harbor / OpenAI-compatible
# ======================================================================
TOKENHARBOR_MODELS = {
    "object": "list",
    "data": [
        {
            "id": "model-a",
            "label": "Model A",
            "supported_parameters": ["max_tokens", "tools", "reasoning_effort"],
            "reasoning": {
                "efforts": ["low", "medium", "high", "xhigh"],
                "supported_efforts": ["low", "medium", "high", "xhigh"],
                "default_effort": "medium",
                "can_disable": False,
            },
        },
        {"id": "model-b", "label": "Model B", "supported_parameters": ["max_tokens"]},
        {
            "id": "model-off",
            "supported_parameters": ["reasoning_effort"],
            "reasoning": {"efforts": ["low", "high"], "supported_efforts": ["low", "high"], "can_disable": True},
        },
    ],
}


def tokenharbor_handler(captured: dict | None = None, chat_response: httpx.Response | None = None):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET" and request.url.path == "/v1/models":
            return httpx.Response(200, json=TOKENHARBOR_MODELS)
        if request.method == "POST" and request.url.path == "/v1/chat/completions":
            if captured is not None:
                captured["payload"] = json.loads(request.content)
                captured["headers"] = dict(request.headers)
            if chat_response is not None:
                return chat_response
            return sse_response(
                [
                    {"choices": [{"delta": {"role": "assistant", "content": '{"move":'}}]},
                    {"choices": [{"delta": {"content": '"e2e4","comment":"centre"}'}, "finish_reason": "stop"}], "usage": {"prompt_tokens": 20, "completion_tokens": 9}},
                ]
            )
        return httpx.Response(404, json={"error": {"message": "not found"}})
    return handler


async def test_tokenharbor_capability_detection():
    prov = make_provider("tokenharbor", tokenharbor_handler(), model="model-a")
    caps = await prov.detect_capabilities("model-a")
    assert caps.supported is True
    assert caps.levels == ["low", "medium", "high", "xhigh"]
    assert caps.default == "medium"
    assert caps.source == "provider-metadata"
    assert caps.parameter == "reasoning_effort"
    assert caps.can_disable is False

    caps_b = await prov.detect_capabilities("model-b")
    assert caps_b.supported is False and caps_b.levels == []

    caps_off = await prov.detect_capabilities("model-off")
    assert caps_off.supported is True and caps_off.levels == ["low", "high"]
    assert caps_off.can_disable is True
    # "off" is not invented when not listed.
    assert "off" not in caps_off.levels
    assert "off" in (caps_off.note or "").lower()

    unknown = await prov.detect_capabilities("not-listed")
    assert unknown.supported is False and unknown.detected is False
    await prov.close()


async def test_tokenharbor_test_connection():
    prov = make_provider("tokenharbor", tokenharbor_handler(), model="model-a")
    res = await prov.test_connection()
    assert res.ok is True
    assert res.model_found is True
    assert "model list retrieved" in res.verified_layers
    assert "selected model present" in res.verified_layers
    assert res.capabilities is not None and res.capabilities.supported
    assert len(res.models) == 3

    prov2 = make_provider("tokenharbor", tokenharbor_handler(), model="missing-model")
    res2 = await prov2.test_connection()
    assert res2.ok is False and res2.model_found is False
    assert "not in the provider's model list" in res2.message


async def test_tokenharbor_generate_streaming_and_parameter_filtering():
    captured: dict = {}
    prov = make_provider("tokenharbor", tokenharbor_handler(captured), model="model-a")
    result = await prov.generate(req("model-a", effort="high", temperature=0.7, max_tokens=321))
    assert result.text == '{"move":"e2e4","comment":"centre"}'
    assert result.finish_reason == "stop"
    assert result.prompt_tokens == 20 and result.completion_tokens == 9
    assert result.latency_ms >= 0
    payload = captured["payload"]
    assert payload["reasoning_effort"] == "high"
    assert payload["max_tokens"] == 321
    assert "temperature" not in payload  # not in supported_parameters
    assert payload["stream"] is True
    assert captured["headers"]["authorization"] == "Bearer sk-test-secret"
    await prov.close()


async def test_auto_effort_sends_no_reasoning_field():
    captured: dict = {}
    prov = make_provider("tokenharbor", tokenharbor_handler(captured), model="model-a")
    await prov.generate(req("model-a", effort="auto"))
    assert "reasoning_effort" not in captured["payload"]
    await prov.close()


async def test_unsupported_effort_is_refused_before_network():
    calls = {"chat": 0}

    def handler(request):
        if request.method == "GET":
            return httpx.Response(200, json=TOKENHARBOR_MODELS)
        calls["chat"] += 1
        return sse_response([])

    prov = make_provider("tokenharbor", handler, model="model-a")
    with pytest.raises(ProviderError) as exc:
        await prov.generate(req("model-a", effort="max"))  # model-a supports up to xhigh
    assert exc.value.category == "bad_request"
    assert calls["chat"] == 0
    await prov.close()


async def test_nonstream_json_response_fallback():
    payload = {
        "model": "model-a",
        "choices": [{"message": {"role": "assistant", "content": '{"move":"d2d4"}'}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 5, "completion_tokens": 3},
    }
    prov = make_provider("tokenharbor", tokenharbor_handler(chat_response=httpx.Response(200, json=payload)), model="model-a")
    result = await prov.generate(req("model-a"))
    assert result.text == '{"move":"d2d4"}'
    assert result.completion_tokens == 3
    await prov.close()


async def test_nonstream_mode_error_mapping():
    def handler(request):
        return httpx.Response(200, content=b"<html>oops</html>", headers={"content-type": "text/html"})

    prov = make_provider("tokenharbor", handler, model="model-a", stream=False)
    with pytest.raises(ProviderError) as exc:
        await prov.generate(req("model-a"))
    assert exc.value.category == "bad_response"
    await prov.close()


@pytest.mark.parametrize(
    "status,headers,body,category,retryable,retry_after",
    [
        (401, {}, {"error": {"message": "invalid key"}}, "auth", False, None),
        (403, {}, {"error": {"message": "forbidden"}}, "auth", False, None),
        (404, {}, {"error": {"message": "no such model"}}, "not_found", False, None),
        (429, {"Retry-After": "2"}, {"error": {"message": "slow down"}}, "rate_limit", True, 2.0),
        (500, {}, {"error": {"message": "boom"}}, "server", True, None),
        (503, {}, "unavailable", "server", True, None),
    ],
)
async def test_http_error_mapping(status, headers, body, category, retryable, retry_after):
    content = json.dumps(body).encode() if isinstance(body, dict) else body.encode()
    resp = httpx.Response(status, content=content, headers=headers)

    def handler(request):
        if request.method == "GET":
            return httpx.Response(200, json=TOKENHARBOR_MODELS)
        return resp

    prov = make_provider("tokenharbor", handler, model="model-a")
    with pytest.raises(ProviderError) as exc:
        await prov.generate(req("model-a"))
    err = exc.value
    assert err.category == category
    assert err.retryable is retryable
    assert err.status_code == status
    assert err.retry_after == retry_after
    assert "sk-test-secret" not in str(err)
    await prov.close()


async def test_connection_error_mapping():
    def handler(request):
        raise httpx.ConnectError("connection refused", request=request)

    prov = make_provider("tokenharbor", handler, model="model-a")
    with pytest.raises(ProviderError) as exc:
        await prov.generate(req("model-a"))
    assert exc.value.category == "connection" and exc.value.retryable is True
    res = await prov.test_connection()
    assert res.ok is False
    assert res.details.get("error_category") == "connection"
    await prov.close()


async def test_malformed_sse_events_are_ignored():
    def handler(request):
        if request.method == "GET":
            return httpx.Response(200, json=TOKENHARBOR_MODELS)
        return sse_response(
            [
                "data: {not valid json",
                ": keepalive",
                {"choices": [{"delta": {"content": '{"move":"e2e4"}'}, "finish_reason": "stop"}]},
            ]
        )

    prov = make_provider("tokenharbor", handler, model="model-a")
    result = await prov.generate(req("model-a"))
    assert result.text == '{"move":"e2e4"}'
    await prov.close()


async def test_empty_stream_raises_empty_response():
    def handler(request):
        if request.method == "GET":
            return httpx.Response(200, json=TOKENHARBOR_MODELS)
        return sse_response([])

    prov = make_provider("tokenharbor", handler, model="model-a")
    with pytest.raises(ProviderError) as exc:
        await prov.generate(req("model-a"))
    assert exc.value.category == "empty_response" and exc.value.retryable is True
    await prov.close()


async def test_reasoning_only_stream_counts_as_progress():
    def handler(request):
        if request.method == "GET":
            return httpx.Response(200, json=TOKENHARBOR_MODELS)
        return sse_response(
            [
                {"choices": [{"delta": {"reasoning_content": "thinking..."}}]},
                {"choices": [{"delta": {"content": '{"move":"e2e4"}'}, "finish_reason": "stop"}]},
            ]
        )

    prov = make_provider("tokenharbor", handler, model="model-a")
    result = await prov.generate(req("model-a"))
    assert result.text == '{"move":"e2e4"}'
    await prov.close()


async def test_keepalives_count_as_liveness_before_first_token():
    """`: OPENROUTER PROCESSING` style keepalives prove the stream is alive.

    Per bugs22 Part A.3.4 they must refresh the watchdog instead of being
    treated as a stalled stream; real output may arrive much later.
    """
    def handler(request):
        if request.method == "GET":
            return httpx.Response(200, json=TOKENHARBOR_MODELS)
        chunks = [
            *[(0.04, b": OPENROUTER PROCESSING\n\n")] * 14,
            (0.0, b'data: {"choices":[{"delta":{"content":"{\\"move\\":"}}]}\n\n'),
            (0.0, b'data: {"choices":[{"delta":{"content":"\\"e2e4\\"}"},"finish_reason":"stop"}]}\n\n'),
        ]
        return httpx.Response(200, stream=SlowStream(chunks), headers={"content-type": "text/event-stream"})

    prov = make_provider("tokenharbor", handler, model="model-a")
    prov.config.first_token_timeout = 0.15
    prov.config.idle_timeout = 0.15
    result = await asyncio.wait_for(prov.generate(req("model-a")), timeout=2.0)
    assert result.text == '{"move":"e2e4"}'
    await prov.close()


async def test_keepalives_count_as_liveness_after_partial_output():
    def handler(request):
        if request.method == "GET":
            return httpx.Response(200, json=TOKENHARBOR_MODELS)
        chunks = [
            (0.0, b'data: {"choices":[{"delta":{"content":"{\\"move\\":"}}]}\n\n'),
            *[(0.04, b": keepalive\n\n")] * 14,
            (0.0, b'data: {"choices":[{"delta":{"content":"\\"e2e4\\"}"},"finish_reason":"stop"}]}\n\n'),
        ]
        return httpx.Response(200, stream=SlowStream(chunks), headers={"content-type": "text/event-stream"})

    prov = make_provider("tokenharbor", handler, model="model-a")
    prov.config.first_token_timeout = 1.0
    prov.config.idle_timeout = 0.15
    result = await asyncio.wait_for(prov.generate(req("model-a")), timeout=2.0)
    assert result.text == '{"move":"e2e4"}'
    await prov.close()


async def test_idle_watchdog_times_out_after_partial_output_without_keepalives():
    def handler(request):
        if request.method == "GET":
            return httpx.Response(200, json=TOKENHARBOR_MODELS)
        # One content chunk, then complete silence longer than idle_timeout.
        chunks = [
            (0.0, b'data: {"choices":[{"delta":{"content":"{\\"move\\":"}}]}\n\n'),
            (0.6, b'data: {"choices":[{"delta":{"content":"\\"e2e4\\"}"},"finish_reason":"stop"}]}\n\n'),
        ]
        return httpx.Response(200, stream=SlowStream(chunks), headers={"content-type": "text/event-stream"})

    prov = make_provider("tokenharbor", handler, model="model-a")
    prov.config.first_token_timeout = 1.0
    prov.config.idle_timeout = 0.15
    prov.config.max_attempts = 1
    with pytest.raises(ProviderError) as exc:
        await asyncio.wait_for(prov.generate(req("model-a")), timeout=2.0)
    assert exc.value.category == "timeout" and exc.value.retryable is True
    await prov.close()


async def test_cancellation_propagates():
    def handler(request):
        if request.method == "GET":
            return httpx.Response(200, json=TOKENHARBOR_MODELS)
        chunks = [(0.05, b": keepalive\n\n")] * 40
        return httpx.Response(200, stream=SlowStream(chunks), headers={"content-type": "text/event-stream"})

    prov = make_provider("tokenharbor", handler, model="model-a")
    task = asyncio.create_task(prov.generate(req("model-a")))
    await asyncio.sleep(0.08)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    await prov.close()


async def test_overall_request_timeout():
    def handler(request):
        if request.method == "GET":
            return httpx.Response(200, json=TOKENHARBOR_MODELS)
        chunks = [(0.05, b": keepalive\n\n")] * 40
        return httpx.Response(200, stream=SlowStream(chunks), headers={"content-type": "text/event-stream"})

    prov = make_provider("tokenharbor", handler, model="model-a")
    with pytest.raises(ProviderError) as exc:
        await prov.generate(req("model-a", timeout=0.15))
    assert exc.value.category == "timeout"
    await prov.close()


# ======================================================================
# Colab / llama-server
# ======================================================================
COLAB_PROPS = {
    "model_alias": "qwen-colab",
    "n_ctx": 8192,
    "default_generation_settings": {"n_ctx": 8192, "n_predict": 2048},
    "chat_template_caps": {
        "supports_reasoning_effort": True,
        "reasoning_effort_levels": ["low", "medium", "high", "xhigh", "max"],
        "reasoning_effort_rejected": [],
    },
    "chat_template": "{% if enable_thinking %}... reasoning_effort == 'low' ...{% endif %}",
}


def colab_handler(captured: dict | None = None, *, props=None, models=None, props_status=200, chat_status=200):
    props = props if props is not None else COLAB_PROPS
    models = models if models is not None else {"object": "list", "data": [{"id": "qwen-colab", "object": "model"}]}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET" and request.url.path == "/props":
            if props_status != 200:
                return httpx.Response(props_status, json={"error": "not found"})
            return httpx.Response(200, json=props)
        if request.method == "GET" and request.url.path == "/v1/models":
            return httpx.Response(200, json=models)
        if request.method == "POST" and request.url.path == "/v1/chat/completions":
            if captured is not None:
                captured["payload"] = json.loads(request.content)
            if chat_status != 200:
                return httpx.Response(chat_status, json={"error": {"message": "bad"}})
            return sse_response(
                [{"choices": [{"delta": {"content": '{"move":"e2e4"}'}, "finish_reason": "stop"}]}]
            )
        return httpx.Response(404, json={"error": "unknown"})
    return handler


async def test_colab_capabilities_from_props():
    prov = make_provider("colab", colab_handler(), base_url="https://tunnel.trycloudflare.com", model="qwen-colab", api_key="")
    caps = await prov.detect_capabilities("qwen-colab")
    assert caps.supported is True
    assert caps.levels == ["off", "low", "medium", "high", "xhigh", "max"]
    assert caps.default == "max"
    assert caps.source == "llama-props"
    assert caps.parameter == "llama_cpp"
    assert caps.can_disable is True
    await prov.close()


async def test_colab_rejected_levels_removed():
    props = {
        "model_alias": "m",
        "chat_template_caps": {
            "supports_reasoning_effort": True,
            "reasoning_effort_levels": ["low", "medium", "high"],
            "reasoning_effort_rejected": ["high", "off"],
        },
        "chat_template": "{% if enable_thinking %} reasoning_effort {% endif %}",
    }
    prov = make_provider("colab", colab_handler(props=props), base_url="https://t.example", model="m", api_key="")
    caps = await prov.detect_capabilities("m")
    assert caps.levels == ["low", "medium"]
    assert caps.can_disable is False
    await prov.close()


async def test_colab_template_scan_and_off_detection():
    props = {
        "model_alias": "m",
        "chat_template": (
            "{% if reasoning_effort == 'low' or reasoning_effort == 'medium' or reasoning_effort == 'high' %}...{% endif %}"
            "{% if enable_thinking %}...{% endif %}"
        ),
    }
    prov = make_provider("colab", colab_handler(props=props), base_url="https://t.example", model="m", api_key="")
    caps = await prov.detect_capabilities("m")
    assert caps.levels == ["off", "low", "medium", "high"]
    await prov.close()


async def test_colab_supports_reasoning_false():
    props = {"model_alias": "m", "chat_template_caps": {"supports_reasoning_effort": False, "reasoning_effort_levels": ["low"]}}
    prov = make_provider("colab", colab_handler(props=props), base_url="https://t.example", model="m", api_key="")
    caps = await prov.detect_capabilities("m")
    assert caps.supported is False
    await prov.close()


async def test_colab_connection_and_model_detection():
    prov = make_provider("colab", colab_handler(), base_url="https://tunnel.trycloudflare.com/v1", model="", api_key="")
    res = await prov.test_connection()
    assert res.ok is True
    assert res.details["detected_model"] == "qwen-colab"
    assert "llama-server /props read" in res.verified_layers
    assert "tunnel reachable" in res.verified_layers
    assert res.capabilities is not None and res.capabilities.supported
    models = await prov.list_models()
    assert [m.id for m in models] == ["qwen-colab"]
    await prov.close()


async def test_colab_model_mismatch_fails_connection():
    prov = make_provider("colab", colab_handler(), base_url="https://t.example", model="other-model", api_key="")
    res = await prov.test_connection()
    assert res.ok is False and res.model_found is False
    await prov.close()


async def test_colab_props_missing_but_models_available():
    prov = make_provider("colab", colab_handler(props_status=404), base_url="https://t.example", model="qwen-colab", api_key="")
    res = await prov.test_connection()
    assert res.ok is True
    assert "no /props" in res.message
    caps = await prov.detect_capabilities("qwen-colab")
    assert caps.supported is False and caps.detected is False
    await prov.close()


async def test_colab_unreachable():
    def handler(request):
        raise httpx.ConnectError("tunnel down", request=request)

    prov = make_provider("colab", handler, base_url="https://dead.trycloudflare.com", model="x", api_key="")
    res = await prov.test_connection()
    assert res.ok is False
    assert "connect" in res.message.lower()
    await prov.close()


async def test_colab_reasoning_payload_mapping():
    captured: dict = {}
    prov = make_provider("colab", colab_handler(captured), base_url="https://t.example", model="qwen-colab", api_key="")
    await prov.generate(req("qwen-colab", effort="high"))
    assert captured["payload"]["reasoning_effort"] == "high"
    assert "chat_template_kwargs" not in captured["payload"]

    await prov.generate(req("qwen-colab", effort="off"))
    assert captured["payload"]["chat_template_kwargs"] == {"enable_thinking": False}
    assert "reasoning_effort" not in captured["payload"]

    await prov.generate(req("qwen-colab", effort="auto"))
    assert "reasoning_effort" not in captured["payload"]
    assert "chat_template_kwargs" not in captured["payload"]
    await prov.close()


async def test_colab_generate_with_empty_model_auto_detects():
    captured: dict = {}
    prov = make_provider("colab", colab_handler(captured), base_url="https://t.example", model="", api_key="")
    await prov.generate(req("", effort="high"))
    assert captured["payload"]["model"] == "qwen-colab"
    await prov.close()


def test_decode_llama_props_and_template_helpers():
    assert levels_from_template("reasoning_effort == 'low' or reasoning_effort == 'high'") == ["low", "high"]
    assert levels_from_template("no tiers here") == []
    assert off_in_template("{% if enable_thinking %} reasoning_effort {% endif %}") is True
    assert off_in_template("reasoning_effort only") is False
    facts = decode_llama_props(COLAB_PROPS)
    assert facts["model_name"] == "qwen-colab"
    assert facts["context_window"] == 8192
    assert facts["max_output"] == 2048
    assert facts["effort_levels"] == ["low", "medium", "high", "xhigh", "max"]
    assert facts["thinking_off"] is True


# ======================================================================
# Ollama
# ======================================================================
def ollama_handler(captured: dict | None = None):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET" and request.url.path == "/api/tags":
            return httpx.Response(
                200,
                json={
                    "models": [
                        {"name": "qwen3:8b", "model": "qwen3:8b", "details": {}},
                        {"name": "llama3:8b", "model": "llama3:8b", "details": {}},
                    ]
                },
            )
        if request.method == "POST" and request.url.path == "/api/show":
            body = json.loads(request.content)
            if body["model"] == "qwen3:8b":
                return httpx.Response(
                    200,
                    json={"capabilities": ["completion", "tools", "thinking"], "template": "reasoning_effort 'low' 'medium' 'high'"},
                )
            return httpx.Response(200, json={"capabilities": ["completion"], "template": "plain"})
        if request.method == "POST" and request.url.path == "/api/chat":
            body = json.loads(request.content)
            if captured is not None:
                captured["payload"] = body
            if not body.get("stream", True):
                return httpx.Response(
                    200,
                    json={"model": body["model"], "message": {"role": "assistant", "content": '{"move":"e2e4"}'}, "done": True, "done_reason": "stop", "prompt_eval_count": 12, "eval_count": 6},
                )
            lines = [
                json.dumps({"model": body["model"], "message": {"role": "assistant", "content": "", "thinking": "hmm"}, "done": False}),
                json.dumps({"model": body["model"], "message": {"role": "assistant", "content": '{"move":'}, "done": False}),
                json.dumps({"model": body["model"], "message": {"role": "assistant", "content": '"e2e4"}'}, "done": False}),
                json.dumps({"model": body["model"], "message": {"role": "assistant", "content": ""}, "done": True, "done_reason": "stop", "prompt_eval_count": 12, "eval_count": 6}),
            ]
            return httpx.Response(200, content=("\n".join(lines) + "\n").encode(), headers={"content-type": "application/x-ndjson"})
        return httpx.Response(404, json={"error": "unknown"})
    return handler


async def test_ollama_models_and_capabilities():
    prov = make_provider("ollama", ollama_handler(), model="qwen3:8b", api_key="")
    models = await prov.list_models()
    assert [m.id for m in models] == ["qwen3:8b", "llama3:8b"]
    caps = await prov.detect_capabilities("qwen3:8b")
    assert caps.supported is True
    assert caps.levels == ["off", "low", "medium", "high"]
    assert caps.parameter == "think"
    assert caps.source == "ollama-capabilities"
    caps2 = await prov.detect_capabilities("llama3:8b")
    assert caps2.supported is False
    res = await prov.test_connection()
    assert res.ok is True and res.model_found is True
    await prov.close()


async def test_ollama_generate_streaming():
    captured: dict = {}
    prov = make_provider("ollama", ollama_handler(captured), model="qwen3:8b", api_key="")
    result = await prov.generate(req("qwen3:8b", effort="high", temperature=0.3, max_tokens=99))
    assert result.text == '{"move":"e2e4"}'
    assert result.finish_reason == "stop"
    assert result.prompt_tokens == 12 and result.completion_tokens == 6
    payload = captured["payload"]
    assert payload["think"] == "high"
    assert payload["options"]["temperature"] == 0.3
    assert payload["options"]["num_predict"] == 99
    assert payload["stream"] is True

    await prov.generate(req("qwen3:8b", effort="off"))
    assert captured["payload"]["think"] is False
    await prov.generate(req("qwen3:8b", effort="auto"))
    assert "think" not in captured["payload"]
    await prov.close()


async def test_ollama_nonstream():
    captured: dict = {}
    prov = make_provider("ollama", ollama_handler(captured), model="qwen3:8b", api_key="", stream=False)
    result = await prov.generate(req("qwen3:8b"))
    assert result.text == '{"move":"e2e4"}'
    assert captured["payload"]["stream"] is False
    await prov.close()


async def test_ollama_missing_model_fails_connection():
    prov = make_provider("ollama", ollama_handler(), model="nope:1b", api_key="")
    res = await prov.test_connection()
    assert res.ok is False and res.model_found is False
    await prov.close()


async def test_ollama_unsupported_effort_rejected():
    prov = make_provider("ollama", ollama_handler(), model="llama3:8b", api_key="")
    with pytest.raises(ProviderError) as exc:
        await prov.generate(req("llama3:8b", effort="high"))
    assert exc.value.category == "bad_request"
    await prov.close()


# ======================================================================
# LM Studio
# ======================================================================
def lmstudio_handler(captured: dict | None = None):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET" and request.url.path == "/v1/models":
            return httpx.Response(
                200,
                json={
                    "data": [
                        {"id": "openai/gpt-oss-20b", "object": "model"},
                        {"id": "qwen/qwen3-8b", "object": "model"},
                    ]
                },
            )
        if request.method == "GET" and request.url.path == "/api/v0/models":
            return httpx.Response(
                200,
                json={
                    "data": [
                        {"id": "openai/gpt-oss-20b", "state": "not-loaded", "max_context_length": 131072},
                        {"id": "qwen/qwen3-8b", "state": "loaded", "max_context_length": 32768},
                    ]
                },
            )
        if request.method == "POST" and request.url.path == "/v1/chat/completions":
            if captured is not None:
                captured["payload"] = json.loads(request.content)
            return sse_response([{"choices": [{"delta": {"content": '{"move":"e2e4"}'}, "finish_reason": "stop"}]}])
        return httpx.Response(404, json={"error": "unknown"})
    return handler


async def test_lmstudio_models_and_heuristic_caps():
    prov = make_provider("lmstudio", lmstudio_handler(), model="openai/gpt-oss-20b", api_key="")
    models = await prov.list_models()
    by_id = {m.id: m for m in models}
    assert by_id["openai/gpt-oss-20b"].context_window == 131072
    assert by_id["qwen/qwen3-8b"].context_window == 32768
    caps = await prov.detect_capabilities("openai/gpt-oss-20b")
    assert caps.supported is True
    assert caps.levels == ["low", "medium", "high"]
    assert caps.source == "model-family-heuristic"
    assert caps.detected is False  # honest: heuristic, not confirmed
    caps_q = await prov.detect_capabilities("qwen/qwen3-8b")
    assert caps_q.supported is False
    res = await prov.test_connection()
    assert res.ok is True
    assert res.details.get("model_state") == "not-loaded"
    assert "warning" in res.details
    await prov.close()


async def test_lmstudio_generate_payload():
    captured: dict = {}
    prov = make_provider("lmstudio", lmstudio_handler(captured), model="openai/gpt-oss-20b", api_key="")
    result = await prov.generate(req("openai/gpt-oss-20b", effort="high", temperature=0.2))
    assert result.text == '{"move":"e2e4"}'
    assert captured["payload"]["reasoning_effort"] == "high"
    await prov.close()


# ======================================================================
# OpenRouter
# ======================================================================
OPENROUTER_MODELS = {
    "data": [
        {"id": "reason-model", "supported_parameters": ["reasoning", "max_tokens", "temperature"]},
        {"id": "effort-model", "supported_parameters": ["reasoning_effort", "max_tokens"]},
        {"id": "plain-model", "supported_parameters": ["max_tokens", "temperature"]},
    ]
}


def openrouter_handler(captured: dict | None = None, key_status: int = 200):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET" and request.url.path == "/api/v1/models":
            return httpx.Response(200, json=OPENROUTER_MODELS)
        if request.method == "GET" and request.url.path == "/api/v1/key":
            if key_status == 200:
                return httpx.Response(200, json={"data": {"label": "test"}})
            return httpx.Response(key_status, json={"error": {"message": "bad key"}})
        if request.method == "POST" and request.url.path == "/api/v1/chat/completions":
            if captured is not None:
                captured["payload"] = json.loads(request.content)
            return sse_response([{"choices": [{"delta": {"content": '{"move":"e2e4"}'}, "finish_reason": "stop"}]}])
        return httpx.Response(404, json={"error": "unknown"})
    return handler


async def test_openrouter_reasoning_parameter_mapping():
    captured: dict = {}
    prov = make_provider("openrouter", openrouter_handler(captured), model="reason-model")
    caps = await prov.detect_capabilities("reason-model")
    assert caps.supported and caps.parameter == "reasoning"
    await prov.generate(req("reason-model", effort="high"))
    assert captured["payload"]["reasoning"] == {"effort": "high"}
    assert "reasoning_effort" not in captured["payload"]

    prov2 = make_provider("openrouter", openrouter_handler(captured), model="effort-model")
    caps2 = await prov2.detect_capabilities("effort-model")
    assert caps2.supported and caps2.parameter == "reasoning_effort"
    await prov2.generate(req("effort-model", effort="low"))
    assert captured["payload"]["reasoning_effort"] == "low"

    prov3 = make_provider("openrouter", openrouter_handler(captured), model="plain-model")
    caps3 = await prov3.detect_capabilities("plain-model")
    assert caps3.supported is False
    with pytest.raises(ProviderError) as exc:
        await prov3.generate(req("plain-model", effort="high"))
    assert exc.value.category == "bad_request"
    await prov3.generate(req("plain-model", effort="auto"))
    assert "reasoning" not in captured["payload"] and "reasoning_effort" not in captured["payload"]


async def test_openrouter_key_verification():
    prov = make_provider("openrouter", openrouter_handler(key_status=200), model="reason-model")
    res = await prov.test_connection()
    assert res.ok is True
    assert "API key verified" in res.verified_layers
    prov_bad = make_provider("openrouter", openrouter_handler(key_status=401), model="reason-model")
    res_bad = await prov_bad.test_connection()
    assert res_bad.ok is False
    assert "API key" in res_bad.message or "Authentication" in res_bad.message


# ======================================================================
# Custom provider + manual reasoning override
# ======================================================================
async def test_custom_provider_unknown_reasoning_uses_manual_override_only_when_configured():
    def handler(request):
        if request.method == "GET" and request.url.path == "/v1/models":
            return httpx.Response(200, json={"data": [{"id": "m1"}]})
        if request.method == "POST" and request.url.path == "/v1/chat/completions":
            return sse_response([{"choices": [{"delta": {"content": '{"move":"e2e4"}'}, "finish_reason": "stop"}]}])
        return httpx.Response(404)

    prov = make_provider("custom", handler, base_url="http://custom.local", model="m1", api_key="")
    caps = await prov.detect_capabilities("m1")
    assert caps.supported is False and caps.detected is False

    prov2 = make_provider(
        "custom",
        handler,
        base_url="http://custom.local",
        model="m1",
        api_key="",
        manual_reasoning_levels="low, high",
        manual_reasoning_parameter="reasoning_effort",
    )
    caps2 = await prov2.detect_capabilities("m1")
    assert caps2.supported is True
    assert caps2.levels == ["low", "high"]
    assert caps2.source == "manual"
    assert caps2.detected is False
    await prov2.generate(req("m1", effort="high"))
    await prov2.close()


# ======================================================================
# Reasoning helpers
# ======================================================================
def test_reasoning_helpers():
    assert normalize_level("High") == "high"
    assert normalize_level("extra-high") == "xhigh"
    assert normalize_level("EXTRA HIGH") == "xhigh"
    assert normalize_level("none") == "off"
    assert normalize_level("auto") == "auto"
    assert normalize_level("") == "auto"
    assert normalize_level("!!!") is None
    assert sort_levels(["high", "off", "low", "max"]) == ["off", "low", "high", "max"]
    caps = ReasoningCapabilities(supported=True, levels=["low", "high"], default="low", source="test")
    assert validate_effort_choice("auto", caps) == "auto"
    assert validate_effort_choice("HIGH", caps) == "high"
    with pytest.raises(ValueError):
        validate_effort_choice("max", caps)
    unsupported = ReasoningCapabilities(supported=False)
    with pytest.raises(ValueError):
        validate_effort_choice("low", unsupported)
    assert validate_effort_choice("auto", unsupported) == "auto"
    parsed = parse_provider_reasoning_block({"reasoning": {"efforts": ["low", "high"], "default_effort": "high"}})
    assert parsed.supported and parsed.default == "high"
