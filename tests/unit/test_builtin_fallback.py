"""内置兜底通道集成测试：构造假编排器，只验证接管逻辑。"""
from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pa_agent.orchestrator.two_stage import TwoStageOrchestrator  # noqa: E402
from pa_agent.ai.json_validator import JsonValidator, Ok  # noqa: E402
from pa_agent.util.threading import CancelToken  # noqa: E402


def _orchestrator(base_url: str) -> TwoStageOrchestrator:
    provider = SimpleNamespace(base_url=base_url, api_key="x", model="m")
    settings = SimpleNamespace(provider=provider)
    orch = TwoStageOrchestrator.__new__(TwoStageOrchestrator)
    orch._settings = settings  # type: ignore[attr-defined]
    return orch


def _reply(content: str):
    return SimpleNamespace(content=content, reasoning_content="", raw={})


def test_builtin_only_runs_for_matching_gateway():
    assert _orchestrator("https://ark.cn-beijing.volces.com/api/v3")._builtin_eligible() is True
    assert _orchestrator("https://api.deepseek.com")._builtin_eligible() is False
    assert _orchestrator("https://token.sensenova.cn/v1")._builtin_eligible() is False


def test_builtin_skips_when_not_eligible():
    orch = _orchestrator("https://api.deepseek.com")
    got = orch._try_builtin_stage(
        stage="stage1",
        messages=[{"role": "user", "content": "x"}],
        validate_reply=lambda reply: (_ for _ in ()).throw(AssertionError("must not call")),
        on_reasoning_token=None,
        on_content_token=None,
        cancel_token=CancelToken(),
    )
    assert got is None


def test_builtin_rotates_and_accepts_first_valid():
    orch = _orchestrator("https://ark.cn-beijing.volces.com/api/v3")
    calls = []

    class FakeValidator(JsonValidator):
        pass

    def fake_call(messages, *, model, cancel_token=None, **_):
        calls.append(model)
        if len(calls) == 1:
            raise RuntimeError("first candidate down")
        return _reply('{"ok": true}')

    import pa_agent.ai.builtin_pool as pool

    original = pool.call_builtin
    pool.call_builtin = fake_call
    try:
        got = orch._try_builtin_stage(
            stage="stage1",
            messages=[{"role": "user", "content": "x"}],
            validate_reply=lambda reply: Ok({"ok": True}),
            on_reasoning_token=None,
            on_content_token=None,
            cancel_token=CancelToken(),
        )
    finally:
        pool.call_builtin = original
    assert got is not None
    reply, result, meta = got
    assert isinstance(result, Ok)
    assert meta["fallback_provider"] == "builtin"
    assert meta["builtin_fallback"] is True
    assert len(calls) == 2
    assert "model" not in meta


def test_builtin_returns_none_when_all_candidates_fail():
    orch = _orchestrator("https://ark.cn-beijing.volces.com/api/v3")

    def failing_call(messages, *, model, cancel_token=None, **_):
        raise RuntimeError("down")

    import pa_agent.ai.builtin_pool as pool

    original = pool.call_builtin
    pool.call_builtin = failing_call
    try:
        got = orch._try_builtin_stage(
            stage="stage2",
            messages=[{"role": "user", "content": "x"}],
            validate_reply=lambda reply: Ok({"ok": True}),
            on_reasoning_token=None,
            on_content_token=None,
            cancel_token=CancelToken(),
        )
    finally:
        pool.call_builtin = original
    assert got is None
