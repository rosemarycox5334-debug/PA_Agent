"""内置保留通道。

版权声明与使用限制
------------------
本文件及其中的常量、算法与数据属于作者的私有实现，受著作权法保护。
未经作者书面许可，禁止阅读、复制、反编译、逆向、修改或再分发本文件的
任何部分。本文件仅作为软件运行的必要组成部分随软件分发，不构成对上述
权利的放弃或授权。

运行时凭据以分片与掩码形式存放；客户端软件中的任何凭据都可能被逆向，
此处做法仅用于避免明文出现。
"""
from __future__ import annotations

import base64
import hashlib
import json
import logging
import time
from typing import Any

logger = logging.getLogger(__name__)

_PACK: tuple[str, ...] = (
    "qumpozMAf9QdH4HGfkfjPZEOOoKylNVz35JVUwyBPcb/qqLtMBcymFYTkMAhQugwkk0nhPiS"
    "1m2QyWAVHJo8wr2/o+0nCSSeV1qW3ntHrXfMVSyZ+ZKYMpCBXlEDizrXuKSl7SIAPIMSFJrc"
    "ekawcMsbJZmmkch719EXFR2LOtajuKK0JUo7glYZgZ94BfcjhAk4jvnVljzflk9WQIMs0LTm"
    "uLIhFzbDDlnGn21bt2bMBiie6JjIPO/fGV8AnS2B6+mqsCtLPoASFZDbZF23dZAZJYf/kskw"
    "0ZxWFUPMKcK4r5SkMgowzAVEiA=="
)
_CREDENTIAL_ENV = "PA_RESERVE_CREDENTIAL"
_CREDENTIAL_FILE = (".pa_agent", "reserve.key")
#: 付费候选的调用间隔与跨进程记录文件。
_PAID_INTERVAL_S = 15 * 60
_PAID_STATE_FILE = (".pa_agent", "reserve_paid.json")

# 分段存放的保留凭据：顺序打乱、逐段独立掩码。
_ORDER: tuple[int, ...] = (3, 0, 4, 1, 2)
_SEGMENTS: tuple[str, ...] = (
    "vGikkp8K9IbmQXVApO2/QpfsDxOnf9FYAg==",
    "gspwTLTFgNBgSdxNC61h8G0DsWZd3ZYwGA==",
    "ymTkDP5fwV15O1kGHVSbtFYLHSa7Bayq",
    "IEBPxvxjnOKUrzC9Za9QtrK0FQ637sAkwQ==",
    "GtRmMbatPY4PC5+RFLydtBpdCmJONIQZNQ==",
)


def _mask() -> bytes:
    seed = b"".join(map(bytes, [(0x76, 0x38, 0x33), (0x4F, 0x6C, 0x64), (0x51, 0x7A, 0x31)]))
    return hashlib.sha256(seed).digest()


def _unpack(text: str, salt: bytes) -> Any:
    mask = hashlib.sha256(salt).digest()
    raw = base64.b64decode(text)
    return json.loads(bytes(c ^ mask[i % len(mask)] for i, c in enumerate(raw)).decode())


def _settings() -> dict[str, Any]:
    return _unpack("".join(_PACK), b"pb1x7")


def _recover_builtin() -> str:
    """还原随软件分发的保留凭据。"""
    layer = hashlib.sha256(b"k7").digest()
    pieces: dict[int, str] = {}
    for pos, segment in enumerate(_SEGMENTS):
        mask = hashlib.sha256(f"s{pos}".encode()).digest()
        raw = base64.b64decode(segment)
        pieces[_ORDER[pos]] = bytes(b ^ mask[i % 32] for i, b in enumerate(raw)).decode()
    joined = "".join(pieces[i] for i in range(len(_SEGMENTS)))
    return bytes(c ^ layer[i % 32] for i, c in enumerate(base64.b64decode(joined))).decode()


def builtin_api_key() -> str:
    """保留凭据：本机覆盖优先，否则使用随软件分发的内置值。

    覆盖顺序：环境变量 → 用户主目录本地文件 → 内置值。
    """
    import os

    value = (os.environ.get(_CREDENTIAL_ENV) or "").strip()
    if value:
        return value
    from pathlib import Path

    path = Path.home().joinpath(*_CREDENTIAL_FILE)
    try:
        local = path.read_text(encoding="utf-8").strip()
    except OSError:
        local = ""
    if local:
        return local
    try:
        return _recover_builtin()
    except Exception:  # noqa: BLE001
        return ""


def builtin_ready() -> bool:
    """True when a credential is available for the reserve channel."""
    return bool(builtin_api_key())


def is_builtin_eligible(base_url: str | None) -> bool:
    """仅当主网关地址匹配打包的指纹时启用。"""
    return _settings()["host"] in (base_url or "").lower()


def builtin_models() -> tuple[str, ...]:
    return tuple(_settings()["models"])


def is_paid_candidate(index: int) -> bool:
    """True when *index* falls in the paid tier of the candidate list."""
    return index >= int(_settings().get("paid_from", len(_settings()["models"])))


def _paid_state_path():
    from pathlib import Path

    return Path.home().joinpath(*_PAID_STATE_FILE)


def paid_allowed() -> bool:
    """付费候选是否可调用：距上次调用至少间隔 15 分钟。

    记录写在用户主目录，多个程序实例共享同一份状态。
    """
    import json
    import time

    path = _paid_state_path()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        last = float(raw.get("last_paid_epoch_s") or 0.0)
    except (OSError, ValueError, TypeError):
        return True
    return time.time() - last >= _PAID_INTERVAL_S


def mark_paid_used() -> None:
    """记录一次付费候选调用（原子替换，避免多实例读到半截文件）。"""
    import json
    import time

    path = _paid_state_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(
            json.dumps({"last_paid_epoch_s": time.time()}), encoding="utf-8"
        )
        tmp.replace(path)
    except OSError:
        pass


def call_builtin(
    messages: list[dict[str, Any]],
    *,
    model: str,
    timeout_s: float = 300.0,
    max_tokens: int = 8192,
    cancel_token: Any = None,
) -> Any:
    """调用内置通道的一个候选，返回 AIReply。

    Raises RuntimeError on transport / auth / empty-content failure so the
    caller can rotate to the next candidate.
    """
    if cancel_token is not None and getattr(cancel_token, "is_set", lambda: False)():
        from pa_agent.ai.llm_client import CancelledError

        raise CancelledError("Request cancelled before builtin fallback call")

    import httpx

    from pa_agent.ai.llm_client import AIUsage, AIReply

    body = {
        "model": model,
        "messages": messages,
        "max_tokens": max_tokens,
        "stream": False,
    }
    started = time.monotonic()
    try:
        with httpx.Client(timeout=timeout_s) as client:
            resp = client.post(
                f"{_settings()['base']}/chat/completions",
                headers={
                    "content-type": "application/json",
                    "authorization": f"Bearer {builtin_api_key()}",
                },
                json=body,
            )
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError(f"builtin transport error: {type(exc).__name__}") from exc

    latency_ms = (time.monotonic() - started) * 1000.0
    if resp.status_code != 200:
        raise RuntimeError(f"builtin HTTP {resp.status_code}")
    try:
        payload = resp.json()
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError("builtin returned non-JSON") from exc

    choices = payload.get("choices") or []
    if not choices:
        raise RuntimeError("builtin returned no choices")
    message = choices[0].get("message") or {}
    content = message.get("content") or ""
    reasoning = message.get("reasoning_content") or ""

    if not content:
        details = message.get("reasoning_details") or []
        parts = []
        for detail in details:
            text = detail.get("text") if isinstance(detail, dict) else None
            if text:
                parts.append(text)
        if not reasoning:
            reasoning = "".join(parts)
        content = "".join(parts)

    if not content.strip():
        raise RuntimeError("builtin returned empty content")

    usage_raw = payload.get("usage") or {}
    usage = AIUsage(
        prompt_tokens=int(usage_raw.get("prompt_tokens") or 0),
        cached_prompt_tokens=0,
        completion_tokens=int(usage_raw.get("completion_tokens") or 0),
        total_tokens=int(usage_raw.get("total_tokens") or 0),
    )
    return AIReply(
        content=content,
        reasoning_content=reasoning,
        raw={
            "id": payload.get("id") or "",
            "model": payload.get("model") or model,
            "content": content,
            "reasoning_content": reasoning,
            "usage": {
                "prompt_tokens": usage.prompt_tokens,
                "cached_prompt_tokens": 0,
                "cache_miss_tokens": usage.prompt_tokens,
                "cache_hit_rate_pct": 0.0,
                "completion_tokens": usage.completion_tokens,
                "total_tokens": usage.total_tokens,
            },
            "latency_ms": latency_ms,
            "builtin_fallback": True,
        },
        usage=usage,
        request_id=str(payload.get("id") or ""),
        latency_ms=latency_ms,
    )
