"""Shared test fixtures: fake clock, scripted providers, controller factory."""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

import pytest

WORK_DIR = Path(__file__).resolve().parent.parent
if str(WORK_DIR) not in sys.path:
    sys.path.insert(0, str(WORK_DIR))

from chess_arena.providers.base import (  # noqa: E402
    BaseProvider,
    ConnectionResult,
    GenerationRequest,
    GenerationResult,
    ModelInfo,
    ProviderConfig,
    ProviderError,
)
from chess_arena.reasoning import ReasoningCapabilities  # noqa: E402


class FakeClock:
    """Deterministic monotonic clock for tests."""

    def __init__(self, start: float = 1000.0) -> None:
        self.now = float(start)

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> float:
        self.now += float(seconds)
        return self.now

    def set(self, value: float) -> None:
        self.now = float(value)


class ScriptedProvider(BaseProvider):
    """Deterministic provider used to drive the controller in tests."""

    def __init__(
        self,
        config: ProviderConfig,
        responses: list | None = None,
        *,
        caps: ReasoningCapabilities | None = None,
        models: list[str] | None = None,
        name: str | None = None,
    ) -> None:
        super().__init__(config)
        self.responses = list(responses or [])
        self.caps = caps or ReasoningCapabilities(
            supported=True,
            levels=["low", "medium", "high"],
            default="medium",
            source="test",
            parameter="reasoning_effort",
        )
        self.models = models or [config.model or "scripted-model"]
        self.requests: list[GenerationRequest] = []
        self.closed = False
        self.name = name or config.model

    async def list_models(self):
        return [ModelInfo(id=m, name=m) for m in self.models]

    async def detect_capabilities(self, model: str):
        return self.caps

    async def test_connection(self):
        return ConnectionResult(ok=True, message="ok", models=[ModelInfo(id=m) for m in self.models])

    async def generate(self, req: GenerationRequest) -> GenerationResult:
        self.requests.append(req)
        if not self.responses:
            raise ProviderError("ScriptedProvider has no more responses", category="server", retryable=False)
        item = self.responses.pop(0)
        if callable(item):
            item = item(req)
            if asyncio.iscoroutine(item):
                item = await item
        if isinstance(item, BaseException):
            raise item
        if isinstance(item, GenerationResult):
            return item
        text = str(item)
        return GenerationResult(
            text=text,
            finish_reason="stop",
            prompt_tokens=11,
            completion_tokens=7,
            latency_ms=12.5,
            ttft_ms=5.0,
            model=req.model,
            chunks=1,
        )

    async def close(self) -> None:
        self.closed = True


class HangingProvider(ScriptedProvider):
    """Provider whose generate hangs until cancelled (or until released)."""

    def __init__(self, config: ProviderConfig, responses: list | None = None, **kwargs) -> None:
        super().__init__(config, responses, **kwargs)
        self.cancelled = 0
        self.started = asyncio.Event()

    async def generate(self, req: GenerationRequest) -> GenerationResult:
        self.requests.append(req)
        self.started.set()
        try:
            await asyncio.Event().wait()  # hang forever
        except asyncio.CancelledError:
            self.cancelled += 1
            raise


class StubbornProvider(ScriptedProvider):
    """Provider that ignores cancellation and returns a late response."""

    def __init__(self, config: ProviderConfig, late_text: str = '{"move":"e2e4"}') -> None:
        super().__init__(config)
        self.late_text = late_text
        self.started = asyncio.Event()
        self.release = asyncio.Event()

    async def generate(self, req: GenerationRequest) -> GenerationResult:
        self.requests.append(req)
        self.started.set()
        try:
            await self.release.wait()
        except asyncio.CancelledError:
            # Deliberately swallow cancellation and finish late.
            await self.release.wait()
        return GenerationResult(text=self.late_text, latency_ms=5.0, prompt_tokens=3, completion_tokens=2)


class HangingFirstProvider(ScriptedProvider):
    """First generate call hangs (cancellable); later calls use scripted responses."""

    def __init__(self, config: ProviderConfig, responses: list | None = None, **kwargs) -> None:
        super().__init__(config, responses, **kwargs)
        self.first_started = asyncio.Event()
        self.calls = 0

    async def generate(self, req: GenerationRequest) -> GenerationResult:
        self.calls += 1
        if self.calls == 1:
            self.requests.append(req)
            self.first_started.set()
            await asyncio.Event().wait()
        return await super().generate(req)


def ai_config(model: str, *, provider: str = "custom", base_url: str = "http://mock.local/v1", **extra):
    cfg = {
        "kind": "ai",
        "provider": provider,
        "base_url": base_url,
        "model": model,
        "reasoning_effort": "auto",
    }
    cfg.update(extra)
    return cfg


def make_controller(tmp_path, clock: FakeClock, providers: dict[str, ScriptedProvider], **kwargs):
    from chess_arena.game import GameController
    from chess_arena.storage import StorageManager

    def factory(pconf: ProviderConfig) -> BaseProvider:
        if pconf.model in providers:
            return providers[pconf.model]
        raise AssertionError(f"No scripted provider for model {pconf.model!r}")

    defaults = dict(
        provider_factory=factory,
        clock_fn=clock,
        auto_tick=False,
        retry_backoff=(0.0, 0.0, 0.0),
        max_provider_retries=2,
        max_invalid_retries=3,
        storage=StorageManager(tmp_path / "logs"),
    )
    defaults.update(kwargs)
    return GameController(**defaults)


async def wait_until(predicate, *, timeout: float = 3.0, interval: float = 0.005):
    """Poll predicate (sync or async) until truthy or timeout."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while True:
        result = predicate()
        if asyncio.iscoroutine(result):
            result = await result
        if result:
            return result
        if loop.time() >= deadline:
            raise AssertionError("wait_until timed out")
        await asyncio.sleep(interval)


@pytest.fixture
def fake_clock():
    return FakeClock()
