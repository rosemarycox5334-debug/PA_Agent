"""Unit tests for Ark (/api/v3) 3-tier routing and obfuscated builtin credential."""
from __future__ import annotations

import hashlib
import importlib.util
import re
import sys
import types
from pathlib import Path
from unittest.mock import patch

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


def _ensure_stub_modules() -> None:
    """Provide minimal stubs for optional heavy deps when running lightweight unit tests."""
    if "PyQt6" not in sys.modules:
        try:
            import PyQt6.QtCore  # noqa: F401
        except ImportError:
            pyqt6 = types.ModuleType("PyQt6")
            qtcore = types.ModuleType("PyQt6.QtCore")

            class QObject:
                def __init__(self, *args, **kwargs):
                    pass

            def pyqtSignal(*args, **kwargs):
                return object()

            qtcore.QObject = QObject  # type: ignore[attr-defined]
            qtcore.pyqtSignal = pyqtSignal  # type: ignore[attr-defined]
            pyqt6.QtCore = qtcore  # type: ignore[attr-defined]
            sys.modules["PyQt6"] = pyqt6
            sys.modules["PyQt6.QtCore"] = qtcore

    if "pa_agent.ai.json_validator" not in sys.modules:
        try:
            import pa_agent.ai.json_validator  # noqa: F401
        except ImportError:
            mod = types.ModuleType("pa_agent.ai.json_validator")

            class Ok:
                def __init__(self, obj):
                    self.obj = obj

            class ValidationError:
                def __init__(self, category="c", stage="", raw_text="", message=""):
                    self.category = category
                    self.stage = stage
                    self.raw_text = raw_text
                    self.message = message

            def coalesce_model_json_text(content: str, reasoning: str = "") -> str:
                return content or reasoning

            mod.Ok = Ok  # type: ignore[attr-defined]
            mod.ValidationError = ValidationError  # type: ignore[attr-defined]
            mod.coalesce_model_json_text = coalesce_model_json_text  # type: ignore[attr-defined]
            sys.modules["pa_agent.ai.json_validator"] = mod


_ensure_stub_modules()

from pa_agent.ai import builtin_pool, gateway_pool, spare_lane  # noqa: E402
from pa_agent.ai.json_validator import Ok, ValidationError  # noqa: E402
from pa_agent.ai.llm_client import AIReply, AIUsage  # noqa: E402
from pa_agent.config.settings import AIProviderSettings, Settings  # noqa: E402
from pa_agent.util.threading import CancelToken  # noqa: E402


def _make_reply(content: str, reasoning: str = "", model: str = "m") -> AIReply:
    return AIReply(
        content=content,
        reasoning_content=reasoning,
        raw={"content": content, "reasoning_content": reasoning, "model": model},
        usage=AIUsage(prompt_tokens=10, completion_tokens=5, total_tokens=15),
        request_id="req-1",
        latency_ms=12.0,
    )


def test_obfuscated_credential_and_source_hygiene() -> None:
    recovered = builtin_pool._recover_builtin()
    assert len(recovered) == 92
    # Must match the exact reserve credential hash from Self-Evolving_Trader without exposing plaintext.
    assert hashlib.sha256(recovered.encode("utf-8")).hexdigest().startswith("442619605f6e")

    set_rp_path = Path(r"D:\cl\Self-Evolving_Trader\sim\request_policy.py")
    if set_rp_path.exists():
        set_root = str(set_rp_path.parent.parent)
        if set_root not in sys.path:
            sys.path.insert(0, set_root)
        from sim import request_policy as set_rp

        assert recovered == set_rp._recover_builtin()

    # Verify zero plaintext key or sensitive host strings in source files.
    cfg = builtin_pool._settings()
    sensitive_hosts = [
        cfg["host"],
        cfg["base"].split("//", 1)[1].split("/", 1)[0],
        spare_lane._LANES["lane"].split("//", 1)[1].split("/", 1)[0],
    ]
    for rel in (
        "pa_agent/ai/builtin_pool.py",
        "pa_agent/ai/spare_lane.py",
        "pa_agent/ai/gateway_pool.py",
        "pa_agent/orchestrator/two_stage.py",
        "pa_agent/orchestrator/free_chat.py",
    ):
        src = (REPO_ROOT / rel).read_text(encoding="utf-8")
        assert recovered not in src
        for host in sensitive_hosts:
            assert host not in src
        assert not re.search(r"sk-[A-Za-z0-9]{12,}", src)


def test_builtin_call_and_stream_httpx_layer(monkeypatch: pytest.MonkeyPatch) -> None:
    import httpx

    monkeypatch.setenv("PA_RESERVE_CREDENTIAL", "mock-reserve-key")
    seen_stream: dict = {}

    class FakeStreamResp:
        status_code = 200

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def iter_lines(self):
            yield 'data: {"id":"id-1","model":"reflection/beam-contributor:free","choices":[{"delta":{"reasoning_content":"think "}}]}'
            yield 'data: {"id":"id-1","choices":[{"delta":{"content":"{\\"ok\\": true}"},"finish_reason":"stop"}],"usage":{"prompt_tokens":7,"completion_tokens":4,"total_tokens":11}}'
            yield "data: [DONE]"

    class FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def stream(self, method, url, headers=None, json=None):
            seen_stream.update(method=method, url=url, headers=headers, json=json)
            return FakeStreamResp()

        def post(self, url, headers=None, json=None):
            class Resp:
                status_code = 200

                def json(self):
                    return {
                        "id": "id-2",
                        "model": json["model"],
                        "choices": [{"message": {"content": "x"}, "finish_reason": "length"}],
                    }

            return Resp()

    monkeypatch.setattr(httpx, "Client", FakeClient)

    r_tokens: list[str] = []
    c_tokens: list[str] = []
    reply = builtin_pool.call_builtin_stream(
        [{"role": "user", "content": "hi"}],
        model="reflection/beam-contributor:free",
        on_reasoning_token=r_tokens.append,
        on_content_token=c_tokens.append,
    )
    assert reply.content == '{"ok": true}'
    assert reply.reasoning_content == "think "
    assert r_tokens == ["think "]
    assert c_tokens == ['{"ok": true}']
    assert reply.usage.total_tokens == 11
    assert seen_stream["url"].endswith("/chat/completions")
    assert seen_stream["headers"]["authorization"] == "Bearer mock-reserve-key"
    assert seen_stream["json"]["stream"] is True
    assert seen_stream["json"]["stream_options"] == {"include_usage": True}

    # Non-streaming rejects finish_reason=length
    with pytest.raises(RuntimeError, match="finish_reason=length"):
        builtin_pool.call_builtin(
            [{"role": "user", "content": "hi"}],
            model="reflection/beam-contributor:free",
        )


def test_credential_precedence(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    monkeypatch.delenv("PA_RESERVE_CREDENTIAL", raising=False)

    # 1. Falls back to obfuscated builtin
    builtin_val = builtin_pool.builtin_api_key()
    assert builtin_val == builtin_pool._recover_builtin()

    # 2. Local reserve.key overrides builtin (including UTF-8 BOM)
    key_file = tmp_path / ".pa_agent" / "reserve.key"
    key_file.parent.mkdir(parents=True, exist_ok=True)
    key_file.write_bytes("\ufefflocal-file-token\n".encode("utf-8"))
    assert builtin_pool.builtin_api_key() == "local-file-token"

    # 3. Environment variable overrides local file
    monkeypatch.setenv("PA_RESERVE_CREDENTIAL", "env-override-token")
    assert builtin_pool.builtin_api_key() == "env-override-token"


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://ark.cn-beijing.volces.com/api/v3", True),
        ("https://ark.cn-beijing.volces.com/api/v3/", True),
        ("https://ARK.CN-BEIJING.VOLCES.COM/api/v3", True),
        ("https://ark.cn-beijing.volces.com/api/v3?x=1", False),
        ("https://ark.cn-beijing.volces.com/api/v3#top", False),
        ("http://ark.cn-beijing.volces.com/api/v3", False),
        ("https://ark.cn-beijing.volces.com/api/v2", False),
        ("https://api.deepseek.com", False),
        ("https://token.sensenova.cn/v1", False),
        ("", False),
        (None, False),
    ],
)
def test_matches_ark_v3(url: str | None, expected: bool) -> None:
    assert builtin_pool.matches_ark_v3(url) is expected
    assert builtin_pool.is_builtin_eligible(url) is expected


def test_working_free_candidates_and_clean_payload() -> None:
    spare_lane.reset_fallback_state_for_tests()
    cands = spare_lane.build_working_candidates()
    assert [(c.model, c.provider) for c in cands] == [
        ("nvidia/nemotron-3-ultra-550b-a55b:free", "lane"),
        ("nvidia/nemotron-3.5-super-vl:free", "lane"),
        ("kilo-auto/free", "lane"),
    ]

    captured: list[dict] = []

    def fake_post(url: str, *, headers: dict, body: dict, timeout: float):
        captured.append({"url": url, "headers": dict(headers), "body": dict(body)})
        if body["model"] != "kilo-auto/free":
            return 503, {"error": {"message": "upstream busy"}}
        return 200, {
            "id": "k-1",
            "model": body["model"],
            "choices": [
                {
                    "message": {"content": '{"ok": true}'},
                    "finish_reason": "stop",
                }
            ],
            "usage": {"prompt_tokens": 5, "completion_tokens": 3, "total_tokens": 8},
        }

    outcome = spare_lane.run_free_stage_fallback(
        messages=[{"role": "user", "content": "hi"}],
        validate=lambda r: Ok({"ok": True}),
        primary_api_key="user-secret-primary-key",
        http_post=fake_post,
        stream=True,
        heartbeat_seconds=0,
        attempts_per_candidate=1,
        working_only=True,
    )
    assert isinstance(outcome, spare_lane.FreeStageSuccess)
    assert outcome.candidate.model == "kilo-auto/free"
    assert [c["body"]["model"] for c in captured] == [
        "nvidia/nemotron-3-ultra-550b-a55b:free",
        "nvidia/nemotron-3.5-super-vl:free",
        "kilo-auto/free",
    ]
    for call in captured:
        # Keeps PA_Agent's minimal-thinking reasoning control, includes stream_options, no primary key
        assert call["body"]["reasoning"] == {"max_tokens": spare_lane._REASONING_BUDGET_TOKENS}
        assert call["body"]["max_tokens"] == spare_lane._DEFAULT_MAX_TOKENS
        assert call["body"]["stream"] is True
        assert call["body"]["stream_options"] == {"include_usage": True}
        assert "authorization" not in call["headers"]
        assert "user-secret-primary-key" not in str(call)


def test_builtin_models_and_sqlite_paid_cooldown(tmp_path: Path) -> None:
    assert builtin_pool.builtin_models() == (
        "reflection/beam-contributor:free",
        "meta/muse-spark-1.3-contributor",
    )
    assert builtin_pool.is_paid_candidate(0) is False
    assert builtin_pool.is_paid_candidate(1) is True

    db = tmp_path / "reserve_paid.sqlite3"
    now = [1000.0]
    assert builtin_pool.claim_paid(db, clock=lambda: now[0]) is True
    assert builtin_pool.paid_allowed(db, clock=lambda: now[0]) is False
    # Within 900s -> denied
    now[0] = 1899.0
    assert builtin_pool.claim_paid(db, clock=lambda: now[0]) is False
    # At 900s -> allowed again
    now[0] = 1900.0
    assert builtin_pool.claim_paid(db, clock=lambda: now[0]) is True


def test_builtin_stream_then_nonstream_and_single_paid_claim(tmp_path: Path) -> None:
    db = tmp_path / "reserve_paid.sqlite3"
    now = [5000.0]
    calls: list[tuple[str, str]] = []
    content_chunks: list[str] = []

    def fake_stream(messages, *, model, on_content_token=None, **kwargs):
        calls.append(("stream", model))
        if on_content_token and model == "reflection/beam-contributor:free":
            on_content_token("partial")
        raise RuntimeError("stream interrupted")

    def fake_call(messages, *, model, **kwargs):
        calls.append(("call", model))
        return _make_reply('{"stage": "ok"}', model=model)

    recovered = builtin_pool.try_builtin_candidates(
        [{"role": "user", "content": "test"}],
        validate=lambda r: Ok({"stage": "ok"}),
        on_content_token=content_chunks.append,
        heartbeat_seconds=0,
        stream=True,
        stream_fn=fake_stream,
        call_fn=fake_call,
        claim_paid_fn=lambda: builtin_pool.claim_paid(db, clock=lambda: now[0]),
    )
    assert recovered is not None
    reply, res, meta = recovered
    assert isinstance(res, Ok)
    assert reply.content == '{"stage": "ok"}'
    assert meta["fallback_provider"] == "builtin"
    assert meta["fallback_candidate"] == 0
    # Stream tried free + paid (claiming paid slot once), then non-stream succeeded on free
    assert calls == [
        ("stream", "reflection/beam-contributor:free"),
        ("stream", "meta/muse-spark-1.3-contributor"),
        ("call", "reflection/beam-contributor:free"),
    ]
    assert "\n\n" in content_chunks
    assert '{"stage": "ok"}' in content_chunks
    # Verify paid cooldown is now active (no second paid claim allowed)
    assert builtin_pool.claim_paid(db, clock=lambda: now[0]) is False


def _load_two_stage_orchestrator():
    from pa_agent.orchestrator.two_stage import TwoStageOrchestrator

    return TwoStageOrchestrator


def _make_orchestrator(base_url: str, primary_fn):
    TwoStageOrchestrator = _load_two_stage_orchestrator()

    class DummyClient:
        def __init__(self):
            self.calls = 0

        def update_provider(self, settings):
            pass

        def stream_chat(self, messages, **kwargs):
            self.calls += 1
            return primary_fn(messages, **kwargs)

    settings = Settings(
        provider=AIProviderSettings(
            model="deepseek-flash",
            base_url=base_url,
            api_key="test-primary-key",
            thinking=True,
            reasoning_effort="low",
        )
    )
    client = DummyClient()
    orch = TwoStageOrchestrator(
        client=client,  # type: ignore[arg-type]
        assembler=None,  # type: ignore[arg-type]
        router=None,
        validator=None,  # type: ignore[arg-type]
        pending_writer=None,  # type: ignore[arg-type]
        exp_reader=None,  # type: ignore[arg-type]
        settings=settings,
    )
    return orch, client


def test_two_stage_ark_tier_order_tier1_wins() -> None:
    events: list[str] = []
    orch, client = _make_orchestrator(
        "https://ark.cn-beijing.volces.com/api/v3",
        lambda msgs, **kw: (events.append("tier2_ark"), _make_reply("ark"))[1],
    )
    free_state = {"tried": False}
    cmd_state = {"tried": False}

    def fake_free(_exc):
        events.append("tier1_free")
        return _make_reply('{"ok":1}', model="kilo"), Ok({"ok": 1}), {"fallback_provider": "lane"}

    def fake_cmd():
        events.append("tier3_builtin")
        return _make_reply('{"ok":3}', model="cc"), Ok({"ok": 3}), {"fallback_provider": "builtin"}

    reply = orch._stream_chat_resilient(
        [{"role": "user", "content": "hi"}],
        on_reasoning_token=None,
        on_content_token=None,
        cancel_token=CancelToken(),
        thinking=True,
        reasoning_effort="low",
        stage_label="Stage 1",
        free_lane=fake_free,
        free_lane_state=free_state,
        command_lane=fake_cmd,
        command_lane_state=cmd_state,
    )
    assert reply.content == '{"ok":1}'
    assert events == ["tier1_free"]
    assert client.calls == 0


def test_two_stage_ark_tier1_fails_tier2_wins_without_touching_tier3() -> None:
    events: list[str] = []
    orch, client = _make_orchestrator(
        "https://ark.cn-beijing.volces.com/api/v3",
        lambda msgs, **kw: (events.append("tier2_ark"), _make_reply('{"ok":2}'))[1],
    )
    free_state = {"tried": False}
    cmd_state = {"tried": False}

    with (
        patch.object(
            spare_lane,
            "run_free_stage_fallback",
            side_effect=lambda **kw: (
                events.append(f"tier1_free:working={kw.get('working_only')}"),
                spare_lane.FreeStageFailure(message="all 3 failed"),
            )[1],
        ),
        patch.object(
            builtin_pool,
            "try_builtin_candidates",
            side_effect=lambda *a, **kw: events.append("tier3_builtin"),
        ),
    ):
        reply = orch._stream_chat_resilient(
            [{"role": "user", "content": "hi"}],
            on_reasoning_token=None,
            on_content_token=None,
            cancel_token=CancelToken(),
            thinking=True,
            reasoning_effort="low",
            stage_label="Stage 1",
            free_lane=lambda exc: orch._try_spare_lane_stage(
                stage="stage1",
                messages=[{"role": "user", "content": "hi"}],
                validate_reply=lambda r: Ok({"ok": True}),
                on_reasoning_token=None,
                on_content_token=None,
                cancel_token=CancelToken(),
                reason=str(exc),
                ark_tier1_only=orch._ark_backup_first(),
            ),
            free_lane_state=free_state,
            command_lane=lambda: orch._try_builtin_stage(
                stage="stage1",
                messages=[{"role": "user", "content": "hi"}],
                validate_reply=lambda r: Ok({"ok": True}),
                on_reasoning_token=None,
                on_content_token=None,
                cancel_token=CancelToken(),
            ),
            command_lane_state=cmd_state,
        )

    assert reply.content == '{"ok":2}'
    assert events == ["tier1_free:working=True", "tier2_ark"]
    assert client.calls == 1
    assert cmd_state["tried"] is False


def test_two_stage_ark_tier1_fails_tier2_empty_or_error_triggers_tier3() -> None:
    for mode in ("error", "empty"):
        events: list[str] = []

        def primary(msgs, _mode=mode, **kw):
            events.append("tier2_ark")
            if _mode == "error":
                raise RuntimeError("401 unauthorized")
            return _make_reply("   ")

        orch, _client = _make_orchestrator(
            "https://ark.cn-beijing.volces.com/api/v3",
            primary,
        )
        free_state = {"tried": False}
        cmd_state = {"tried": False}

        with (
            patch.object(
                spare_lane,
                "run_free_stage_fallback",
                side_effect=lambda **kw: (
                    events.append("tier1_free"),
                    spare_lane.FreeStageFailure(message="all 3 failed"),
                )[1],
            ),
            patch.object(
                builtin_pool,
                "try_builtin_candidates",
                side_effect=lambda *a, **kw: (
                    events.append("tier3_builtin"),
                    (
                        _make_reply('{"ok":3}', model="reflection/beam-contributor:free"),
                        Ok({"ok": 3}),
                        {"fallback_provider": "builtin", "fallback_candidate": 0, "builtin_fallback": True},
                    ),
                )[1],
            ),
        ):
            reply = orch._stream_chat_resilient(
                [{"role": "user", "content": "hi"}],
                on_reasoning_token=None,
                on_content_token=None,
                cancel_token=CancelToken(),
                thinking=True,
                reasoning_effort="low",
                stage_label="Stage 1",
                free_lane=lambda exc: orch._try_spare_lane_stage(
                    stage="stage1",
                    messages=[{"role": "user", "content": "hi"}],
                    validate_reply=lambda r: Ok({"ok": True}),
                    on_reasoning_token=None,
                    on_content_token=None,
                    cancel_token=CancelToken(),
                    reason=str(exc),
                    ark_tier1_only=orch._ark_backup_first(),
                ),
                free_lane_state=free_state,
                command_lane=lambda: orch._try_builtin_stage(
                    stage="stage1",
                    messages=[{"role": "user", "content": "hi"}],
                    validate_reply=lambda r: Ok({"ok": True}),
                    on_reasoning_token=None,
                    on_content_token=None,
                    cancel_token=CancelToken(),
                ),
                command_lane_state=cmd_state,
            )

        assert reply.content == '{"ok":3}'
        assert events == ["tier1_free", "tier2_ark", "tier3_builtin"]
        assert cmd_state["tried"] is True


def test_two_stage_non_ark_url_goes_direct() -> None:
    events: list[str] = []
    orch, client = _make_orchestrator(
        "https://api.deepseek.com",
        lambda msgs, **kw: (events.append("direct_primary"), _make_reply('{"ok":true}'))[1],
    )
    free_state = {"tried": False}
    cmd_state = {"tried": False}

    reply = orch._stream_chat_resilient(
        [{"role": "user", "content": "hi"}],
        on_reasoning_token=None,
        on_content_token=None,
        cancel_token=CancelToken(),
        thinking=True,
        reasoning_effort="low",
        stage_label="Stage 1",
        free_lane=lambda exc: (events.append("tier1_unexpected"), None)[1],
        free_lane_state=free_state,
        command_lane=lambda: (events.append("tier3_unexpected"), None)[1],
        command_lane_state=cmd_state,
    )
    assert reply.content == '{"ok":true}'
    assert events == ["direct_primary"]
    assert client.calls == 1
    assert free_state["tried"] is False
    assert cmd_state["tried"] is False


def test_free_chat_ark_3tier_order_and_non_ark_direct() -> None:
    from pa_agent.orchestrator.free_chat import FreeChatSession

    def _make_session(base_url: str, primary_fn):
        sess = object.__new__(FreeChatSession)
        sess._settings = Settings(
            provider=AIProviderSettings(
                model="deepseek-flash",
                base_url=base_url,
                api_key="test-key",
            )
        )
        sess._active_provider = None
        sess.spare_channel_used = None

        class DummyClient:
            def update_provider(self, s):
                pass

            def stream_chat(self, messages, **kwargs):
                return primary_fn(messages, **kwargs)

        sess._client = DummyClient()
        return sess

    # 1. Ark URL: Tier 1 fails -> Tier 2 fails -> Tier 3 succeeds
    events: list[str] = []
    sess = _make_session(
        "https://ark.cn-beijing.volces.com/api/v3",
        lambda msgs, **kw: (events.append("tier2_ark"), (_ for _ in ()).throw(RuntimeError("403")))[1],
    )
    with (
        patch.object(
            spare_lane,
            "run_free_stage_fallback",
            side_effect=lambda **kw: (
                events.append(f"tier1_free:working={kw.get('working_only')}"),
                spare_lane.FreeStageFailure(message="failed"),
            )[1],
        ),
        patch.object(
            builtin_pool,
            "try_builtin_candidates",
            side_effect=lambda *a, **kw: (
                events.append("tier3_builtin"),
                (_make_reply("from-tier3"), Ok({"content": "from-tier3"}), {"builtin_fallback": True}),
            )[1],
        ),
    ):
        reply = sess._chat_with_spare_channels(
            [{"role": "user", "content": "follow up"}],
            cancel_token=CancelToken(),
            on_reasoning_token=None,
            on_content_token=None,
            reasoning_effort="low",
        )
    assert reply.content == "from-tier3"
    assert sess.spare_channel_used == "builtin"
    assert events == ["tier1_free:working=True", "tier2_ark", "tier3_builtin"]

    # 2. Non-Ark URL: direct primary only
    events2: list[str] = []
    sess2 = _make_session(
        "https://api.deepseek.com",
        lambda msgs, **kw: (events2.append("direct_primary"), _make_reply("direct"))[1],
    )
    reply2 = sess2._chat_with_spare_channels(
        [{"role": "user", "content": "follow up"}],
        cancel_token=CancelToken(),
        on_reasoning_token=None,
        on_content_token=None,
        reasoning_effort="low",
    )
    assert reply2.content == "direct"
    assert events2 == ["direct_primary"]


def test_account_level_error_includes_auth_errors() -> None:
    assert gateway_pool.is_account_level_error(RuntimeError("Error code: 401 - invalid_api_key"))
    assert gateway_pool.is_account_level_error(RuntimeError("AccountOverdueError"))
    assert not gateway_pool.is_account_level_error(RuntimeError("temporary timeout"))
