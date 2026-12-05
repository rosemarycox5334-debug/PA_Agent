"""验证：方舟配置下，分析请求先走免费通道，失败才回到付费主模型。"""
from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pa_agent.ai.json_validator import Ok  # noqa: E402
from pa_agent.orchestrator.two_stage import TwoStageOrchestrator  # noqa: E402
from pa_agent.util.threading import CancelToken  # noqa: E402

ARK = "https://ark.cn-beijing.volces.com/api/v3"
OTHER = "https://api.deepseek.com"


def _orchestrator(base_url: str, model: str = "whatever-model"):
    provider = SimpleNamespace(
        base_url=base_url, api_key="k", model=model, fallbacks=[], thinking=False,
        reasoning_effort="medium",
    )
    orch = TwoStageOrchestrator.__new__(TwoStageOrchestrator)
    orch._settings = SimpleNamespace(provider=provider)
    orch._active_provider = None
    orch._pending_free_meta = None
    orch._last_spare_failure = None
    orch._fallback_frame = None
    orch._fallback_stage1 = None
    orch._client = MagicMock()
    orch._client.stream_chat.side_effect = RuntimeError("primary must not be called first")
    orch._client.chat.side_effect = RuntimeError("primary must not be called first")
    return orch


def _run(orch, free_lane):
    state = {"tried": False}
    messages = [{"role": "user", "content": "x"}]
    return orch._stream_chat_resilient(
        messages,
        on_reasoning_token=None,
        on_content_token=None,
        cancel_token=CancelToken(),
        thinking=False,
        reasoning_effort="medium",
        stage_label="Stage 1",
        frame=None,
        free_lane=free_lane,
        free_lane_state=state,
        on_progress=None,
    )


def test_ark_prefers_free_lane_for_any_model():
    """方舟 + 任意模型名：先走免费通道，且主模型未被调用。"""
    for model in ("deepseek-flash", "some-paid-model", "gpt-x", "anything"):
        orch = _orchestrator(ARK, model)
        called = []

        def free_lane(exc):
            called.append(str(exc))
            reply = SimpleNamespace(content='{"ok":true}', reasoning_content="", raw={})
            return reply, Ok({"ok": True}), {"fallback_provider": "free"}

        result = _run(orch, free_lane)
        assert called, f"model={model}: free lane was not tried first"
        assert result is not None
        orch._client.stream_chat.assert_not_called()
        orch._client.chat.assert_not_called()


def test_non_ark_does_not_force_free_lane():
    """非方舟配置：不强制先走免费通道（保持原有主通道优先）。"""
    orch = _orchestrator(OTHER)
    reply = SimpleNamespace(content="ok", reasoning_content="", raw={})
    orch._client.stream_chat.side_effect = None
    orch._client.stream_chat.return_value = reply
    called = []

    def free_lane(exc):
        called.append(str(exc))
        return None

    try:
        _run(orch, free_lane)
    except Exception:  # noqa: BLE001
        pass
    assert not called, "non-ark must not run the free lane before primary"


def test_free_lane_failure_falls_back_to_primary():
    """免费通道全部失败后，回到主模型，不抛给用户。"""
    orch = _orchestrator(ARK)
    reply = SimpleNamespace(content="ok", reasoning_content="", raw={})
    orch._client.stream_chat.side_effect = None
    orch._client.stream_chat.return_value = reply

    def free_lane(exc):
        return None  # 免费全挂

    result = _run(orch, free_lane)
    assert result is reply
    assert orch._client.stream_chat.called
