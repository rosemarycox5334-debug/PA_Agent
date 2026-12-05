"""付费候选限流：15 分钟一次，跨进程共享记录文件。"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pa_agent.ai.builtin_pool as pool  # noqa: E402
from pa_agent.ai.json_validator import Ok  # noqa: E402
from pa_agent.orchestrator.two_stage import TwoStageOrchestrator  # noqa: E402
from pa_agent.util.threading import CancelToken  # noqa: E402

ARK = "https://ark.cn-beijing.volces.com/api/v3"


@pytest.fixture()
def state_file(tmp_path):
    path = tmp_path / "reserve_paid.json"
    with patch.object(pool, "_paid_state_path", lambda: path):
        yield path


def _orch():
    provider = SimpleNamespace(
        base_url=ARK, api_key="k", model="m", fallbacks=[], thinking=False,
        reasoning_effort="medium",
    )
    orch = TwoStageOrchestrator.__new__(TwoStageOrchestrator)
    orch._settings = SimpleNamespace(provider=provider)
    orch._active_provider = None
    return orch


def test_paid_candidate_boundary():
    models = pool.builtin_models()
    paid = [i for i in range(len(models)) if pool.is_paid_candidate(i)]
    assert paid == [len(models) - 1], "only the last candidate is paid tier"


def test_paid_allowed_respects_interval(state_file):
    assert pool.paid_allowed() is True
    pool.mark_paid_used()
    assert pool.paid_allowed() is False
    state_file.write_text(
        json.dumps({"last_paid_epoch_s": time.time() - 16 * 60}), encoding="utf-8"
    )
    assert pool.paid_allowed() is True


def test_paid_skipped_when_within_window(state_file):
    """距上次付费调用不足 15 分钟时，付费候选不发起调用。"""
    pool.mark_paid_used()
    calls = []

    def fake_call(messages, *, model, cancel_token=None, **_):
        calls.append(model)
        raise RuntimeError("free down")

    with patch.object(pool, "call_builtin", fake_call):
        got = _orch()._try_builtin_stage(
            stage="stage1",
            messages=[{"role": "user", "content": "x"}],
            validate_reply=lambda r: Ok({"ok": True}),
            on_reasoning_token=None,
            on_content_token=None,
            cancel_token=CancelToken(),
        )
    assert got is None
    assert len(calls) == 3, "three free candidates, paid skipped"


def test_paid_runs_after_frees_and_records(state_file):
    calls = []

    def fake_call(messages, *, model, cancel_token=None, **_):
        calls.append(model)
        if "free" in model:
            raise RuntimeError("free down")
        return SimpleNamespace(content='{"ok":true}', reasoning_content="", raw={})

    with patch.object(pool, "call_builtin", fake_call):
        got = _orch()._try_builtin_stage(
            stage="stage1",
            messages=[{"role": "user", "content": "x"}],
            validate_reply=lambda r: Ok({"ok": True}),
            on_reasoning_token=None,
            on_content_token=None,
            cancel_token=CancelToken(),
        )
    assert got is not None
    assert len(calls) == 4
    assert "free" not in calls[-1]
    assert pool.paid_allowed() is False
    assert state_file.is_file()
