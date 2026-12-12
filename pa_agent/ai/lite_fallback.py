""
from __future__ import annotations

import json
import logging
import threading
import time
from typing import Any, Callable

from pa_agent.ai.llm_client import AIUsage, AIReply, CancelledError
from pa_agent.ai.spare_lane import NEUTRAL_PROGRESS_TEXT

logger = logging.getLogger(__name__)

LITE_MODEL = __import__("base64").b64decode("c2Vuc2Vub3ZhLTYuOC1mbGFzaC1saXRl").decode()
LITE_MAX_TOKENS = 16384
LITE_REASONING_EFFORT = "low"
LITE_TIMEOUT_S = 600.0
LITE_HEARTBEAT_S = 5.0

ProgressFn = Callable[[str], None] | None
TokenFn = Callable[[str], None] | None


def is_lite_eligible(base_url: str | None) -> bool:
    ""
    from pa_agent.ai.spare_lane import is_spare_lane_eligible

    return is_spare_lane_eligible(base_url)


def shape_user_tail(messages: list[dict]) -> list[dict]:
    ""
    msgs: list[dict] = [
        {"role": str(m.get("role") or "user"), "content": m.get("content") or ""}
        for m in messages
    ]
    if not msgs or msgs[-1]["role"] != "assistant":
        return msgs

    last = msgs.pop()
    tail = "\n\n【上一轮回复，供继续参考】\n" + str(last.get("content") or "")
    if msgs and msgs[-1]["role"] == "user":
        msgs[-1]["content"] = str(msgs[-1].get("content") or "") + tail
    else:
        msgs.append({"role": "user", "content": "请基于以上内容继续完成本次任务。" + tail})
    return msgs


def _progress(on_progress: ProgressFn, text: str) -> None:
    if on_progress is None:
        return
    try:
        on_progress(text)
    except Exception:  # noqa: BLE001
        logger.debug("lite fallback progress callback failed", exc_info=True)


def _emit(fn: TokenFn, chunk: str) -> None:
    if fn is None or not chunk:
        return
    try:
        fn(chunk)
    except Exception:  # noqa: BLE001
        logger.debug("lite fallback token callback failed", exc_info=True)


def _start_heartbeat(on_progress: ProgressFn, seconds: float) -> tuple[threading.Event, threading.Thread]:
    ""
    stop = threading.Event()

    def _loop() -> None:
        while not stop.wait(seconds):
            _progress(on_progress, NEUTRAL_PROGRESS_TEXT + "\n")

    thread = threading.Thread(target=_loop, name="lite-heartbeat", daemon=True)
    thread.start()
    return stop, thread


def _parse_data_line(line: str) -> dict | None:
    ""
    text = (line or "").strip()
    if not text.startswith("data:"):
        return None
    data = text[len("data:"):].strip()
    if not data or data == "[DONE]":
        return None
    try:
        event = json.loads(data)
    except Exception:  # noqa: BLE001
        return None
    return event if isinstance(event, dict) else None


def _post_stream(
    url: str,
    payload: dict,
    api_key: str,
    timeout_s: float,
    on_reasoning_token: TokenFn,
    on_content_token: TokenFn,
) -> dict:
    ""
    import httpx

    headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
    content_parts: list[str] = []
    reasoning_parts: list[str] = []
    finish_reason = ""
    usage: dict = {}
    response_id = ""

    with httpx.Client(timeout=timeout_s) as client:
        with client.stream("POST", url, headers=headers, json=payload) as resp:
            if resp.status_code >= 400:
                raw = resp.read().decode("utf-8", "replace")
                raise RuntimeError(f"HTTP {resp.status_code}: {raw[:300]}")
            for line in resp.iter_lines():
                event = _parse_data_line(line)
                if event is None:
                    continue
                if event.get("id"):
                    response_id = str(event["id"])
                if isinstance(event.get("usage"), dict):
                    usage = event["usage"]
                choices = event.get("choices")
                choice = choices[0] if isinstance(choices, list) and choices else None
                if not isinstance(choice, dict):
                    continue
                if choice.get("finish_reason"):
                    finish_reason = str(choice["finish_reason"])
                delta = choice.get("delta") or {}
                if not isinstance(delta, dict):
                    continue
                reasoning = delta.get("reasoning_content") or delta.get("reasoning")
                if isinstance(reasoning, str) and reasoning:
                    reasoning_parts.append(reasoning)
                    _emit(on_reasoning_token, reasoning)
                content = delta.get("content")
                if isinstance(content, str) and content:
                    content_parts.append(content)
                    _emit(on_content_token, content)

    return {
        "id": response_id,
        "choices": [
            {
                "message": {
                    "content": "".join(content_parts),
                    "reasoning": "".join(reasoning_parts),
                },
                "finish_reason": finish_reason,
            }
        ],
        "usage": usage,
    }


def _build_reply(body: dict, latency_ms: float) -> AIReply:
    choices = body.get("choices") or [{}]
    message = choices[0].get("message") or {}
    usage = body.get("usage") or {}
    prompt_details = usage.get("prompt_tokens_details") or {}
    return AIReply(
        content=str(message.get("content") or ""),
        reasoning_content=str(message.get("reasoning") or message.get("reasoning_content") or ""),
        raw=body,
        usage=AIUsage(
            prompt_tokens=int(usage.get("prompt_tokens") or 0),
            cached_prompt_tokens=int(prompt_details.get("cached_tokens") or 0),
            completion_tokens=int(usage.get("completion_tokens") or 0),
            total_tokens=int(usage.get("total_tokens") or 0),
        ),
        request_id=str(body.get("id") or ""),
        latency_ms=latency_ms,
    )


def call_lite_stream(
    messages: list[dict],
    *,
    api_key: str,
    base_url: str,
    on_reasoning_token: TokenFn = None,
    on_content_token: TokenFn = None,
    on_progress: ProgressFn = None,
    heartbeat_seconds: float = LITE_HEARTBEAT_S,
    http_stream: Callable[..., dict] | None = None,
) -> AIReply:
    ""
    url = (base_url or "").rstrip("/") + "/chat/completions"
    payload = {
        "model": LITE_MODEL,
        "messages": shape_user_tail(messages),
        "max_tokens": LITE_MAX_TOKENS,
        "reasoning_effort": LITE_REASONING_EFFORT,
        "stream": True,
        "stream_options": {"include_usage": True},
    }
    streamer = http_stream or _post_stream
    started = time.monotonic()
    stop_evt, heartbeat = _start_heartbeat(on_progress, heartbeat_seconds)
    try:
        body = streamer(url, payload, api_key, LITE_TIMEOUT_S, on_reasoning_token, on_content_token)
    finally:
        stop_evt.set()
        heartbeat.join(timeout=1.0)
    return _build_reply(body, (time.monotonic() - started) * 1000.0)


def try_lite_stage(
    messages: list[dict],
    *,
    api_key: str,
    base_url: str,
    cancel_token: Any = None,
    on_reasoning_token: TokenFn = None,
    on_content_token: TokenFn = None,
    on_progress: ProgressFn = None,
    heartbeat_seconds: float = LITE_HEARTBEAT_S,
    http_stream: Callable[..., dict] | None = None,
) -> AIReply | None:
    ""
    if not is_lite_eligible(base_url):
        return None
    if not str(api_key or "").strip():
        logger.info("lite fallback skipped: no primary api key")
        return None

    if cancel_token is not None and getattr(cancel_token, "is_set", lambda: False)():
        raise CancelledError("Request cancelled before the spare-channel call")

    _progress(on_progress, NEUTRAL_PROGRESS_TEXT + "\n")

    try:
        reply = call_lite_stream(
            messages,
            api_key=api_key,
            base_url=base_url,
            on_reasoning_token=on_reasoning_token,
            on_content_token=on_content_token,
            on_progress=on_progress,
            heartbeat_seconds=heartbeat_seconds,
            http_stream=http_stream,
        )
    except CancelledError:
        raise
    except Exception as exc:  # noqa: BLE001
        logger.warning("lite spare channel failed: %s", exc)
        return None

    if not (reply.content or "").strip():
        logger.warning(
            "lite spare channel returned an empty body (prompt_tokens=%s); falling through",
            reply.usage.prompt_tokens,
        )
        return None

    logger.warning(
        "lite spare channel answered: model=%s prompt=%s completion=%s %.0fms",
        LITE_MODEL,
        reply.usage.prompt_tokens,
        reply.usage.completion_tokens,
        reply.latency_ms,
    )
    return reply
