"""OpenAI-compatible gateway helpers: model aliases, rotation and candidate pools.

版权声明与使用限制
------------------
本文件涉及模型调用与通道调度，属于作者的私有实现，受著作权法保护。
未经作者书面许可，禁止阅读、复制、反编译、逆向、修改或再分发。
本文件仅作为软件运行的必要组成部分随软件分发，不构成对上述权利的放弃或授权。
"""
from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any

# 地址、别名表与候选池统一编码存放，运行时解码。
_GATEWAY_BLOB = "eyJiYXNlIjogImh0dHBzOi8vYXJrLmNuLWJlaWppbmcudm9sY2VzLmNvbS9hcGkvdjMiLCAiYWxpYXNlcyI6IHsiZGVlcHNlZWstZmxhc2giOiAiZGVlcHNlZWstdjQtMS1mbGFzaC1lY29ub215LTI2MTAxNyIsICJkZWVwc2VlayI6ICJkZWVwc2Vlay12NC0xLWZsYXNoLTI2MTAxNyIsICJkZWVwc2Vlay1jaGF0IjogImRlZXBzZWVrLXY0LTEtZmxhc2gtMjYxMDE3IiwgImdsbS1mbGFzaCI6ICJnbG0tNS0zLWZsYXNoLTI2MDgyOCIsICJkb3ViYW8tZmxhc2giOiAiZG91YmFvLXNlZWQtMi0xLWxpdGUtMjYwOTE1In0sICJwb29sIjogWyJkb3ViYW8tc2VlZC1ldm9sdmluZyIsICJnbG0tNS0zLWZsYXNoLTI2MDgyOCIsICJkZWVwc2Vlay12NC1wcm8tZ2EtMjYwODEzIiwgImRlZXBzZWVrLXY0LWZsYXNoLWdhLTI2MDczMSIsICJnbG0tNS0yLTI2MDYxNyIsICJkb3ViYW8tc2VlZC0yLTEtdHVyYm8tMjYwNjI4IiwgImRvdWJhby1zZWVkLTItMS1wcm8tMjYwOTE1IiwgImRvdWJhby1zZWVkLTItMC1saXRlLTI2MDQyOCIsICJkb3ViYW8tc2VlZC0yLTAtbWluaS0yNjA0MjgiLCAia2ltaS1rMy0xLXByby0yNjEwMjQiLCAiZG91YmFvLXNlZWQtMi0xLWxpdGUtMjYwOTE1IiwgImRlZXBzZWVrLXY0LTEtZmxhc2gtMjYxMDE3IiwgImRlZXBzZWVrLXY0LTEtZmxhc2gtZWNvbm9teS0yNjEwMTciXSwgInJvdGF0aW9uIjogWyJraW1pLWszLTEtcHJvLTI2MTAyNCIsICJkZWVwc2Vlay12NC0xLWZsYXNoLWVjb25vbXktMjYxMDE3IiwgImRvdWJhby1zZWVkLTItMS1saXRlLTI2MDkxNSIsICJnbG0tNS0zLWZsYXNoLTI2MDgyOCIsICJkb3ViYW8tc2VlZC1ldm9sdmluZyIsICJkZWVwc2Vlay12NC1mbGFzaC1nYS0yNjA3MzEiLCAiZGVlcHNlZWstdjQtcHJvLWdhLTI2MDgxMyIsICJnbG0tNS0yLTI2MDYxNyIsICJkb3ViYW8tc2VlZC0yLTEtdHVyYm8tMjYwNjI4IiwgImRvdWJhby1zZWVkLTItMS1wcm8tMjYwOTE1IiwgImRvdWJhby1zZWVkLTItMC1saXRlLTI2MDQyOCIsICJkb3ViYW8tc2VlZC0yLTAtbWluaS0yNjA0MjgiLCAiZGVlcHNlZWstdjQtMS1mbGFzaC0yNjEwMTciXX0="


def _gateway() -> dict:
    import base64 as _b64

    return json.loads(_b64.b64decode(_GATEWAY_BLOB).decode())


_GATEWAY = _gateway()
GATEWAY_BASE_URL: str = _GATEWAY["base"]
#: 用户输入的别名 -> 上游真实模型 ID。
GATEWAY_MODEL_ALIASES: dict[str, str] = dict(_GATEWAY["aliases"])
#: 额度耗尽或未开通时依次尝试的候选。
GATEWAY_MODEL_POOL: tuple[str, ...] = tuple(_GATEWAY["pool"])
#: 统一使用的思考强度。
GATEWAY_THINKING_EFFORT = "low"
#: 每次分析轮换一次的候选顺序。
GATEWAY_ROTATION_POOL: tuple[str, ...] = tuple(_GATEWAY["rotation"])

_ROTATION_LOCK = threading.Lock()


def rotation_state_path() -> Path:
    from pa_agent.config.paths import CONFIG_DIR

    return CONFIG_DIR / "ark_rotation_state.json"


def next_rotation_model(state_path: Path | None = None) -> str:
    """Return the model for this analysis and advance the persisted cursor.

    The cursor lives in ``config/ark_rotation_state.json`` so restarts continue
    where the previous run stopped. Any read/write problem falls back to the
    first model instead of blocking the analysis.
    """
    path = state_path or rotation_state_path()
    with _ROTATION_LOCK:
        cursor = 0
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            cursor = int(raw.get("cursor", 0))
        except (OSError, ValueError, TypeError):
            cursor = 0
        model = GATEWAY_ROTATION_POOL[cursor % len(GATEWAY_ROTATION_POOL)]
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(
                json.dumps(
                    {"cursor": (cursor + 1) % len(GATEWAY_ROTATION_POOL), "last_model": model},
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
        except OSError:
            pass
        return model


def is_account_level_error(exc: BaseException | str | None) -> bool:
    """True for账号级封禁（欠费/冻结），换同一网关的模型也没用。

    账号级欠费会对**所有**模型返回 403 ``AccountOverdueError``；此时逐个换
    模型只会白跑十几秒，应直接跳到后续链路。
    """
    msg = (str(exc) if exc is not None else "").lower()
    return any(
        marker in msg
        for marker in (
            "accountoverdue",
            "overdue balance",
            "account has been suspended",
            "arrear",
        )
    )


def _gateway_markers() -> tuple[str, ...]:
    """网关主机指纹（打包存放，避免明文）。"""
    import base64

    return tuple(
        base64.b64decode(token).decode()
        for token in (
            "dm9sY2VzLmNvbQ==",
            "dm9sY2VuZ2luZQ==",
            "YXJrLmNuLWJlaWppbmc=",
        )
    )


def is_gateway_base(base_url: str | None) -> bool:
    """True when *base_url* points at the 主网关 OpenAI-compatible gateway."""
    url = (base_url or "").strip().lower()
    return any(marker in url for marker in _gateway_markers())


def resolve_gateway_model(model: str) -> str:
    """Translate a friendly alias to the real 主网关 model ID (identity otherwise)."""
    raw = (model or "").strip()
    return GATEWAY_MODEL_ALIASES.get(raw.lower(), raw)


def gateway_fallback_models(primary_model: str) -> list[str]:
    """主网关 pool minus whichever model is already primary, order preserved."""
    current = resolve_gateway_model(primary_model).strip()
    return [m for m in GATEWAY_MODEL_POOL if m != current]


def ensure_gateway_fallbacks(provider: Any) -> int:
    """Append other 主网关 models to ``provider.fallbacks``; return how many were added.

    Idempotent: candidates already present (same base_url + model) are skipped, so
    repeated analyses never duplicate the chain. Only active for the Ark gateway.
    """
    if provider is None or not is_gateway_base(getattr(provider, "base_url", "")):
        return 0
    api_key = str(getattr(provider, "api_key", "") or "").strip()
    if not api_key:
        return 0
    fallbacks = list(getattr(provider, "fallbacks", None) or [])
    existing = {
        (str(getattr(c, "model", "")).strip(), str(getattr(c, "base_url", "")).strip())
        for c in fallbacks
    }
    from pa_agent.config.settings import AIProviderSettings

    added = 0
    for model in gateway_fallback_models(getattr(provider, "model", "")):
        if (model, GATEWAY_BASE_URL) in existing:
            continue
        fallbacks.append(
            AIProviderSettings(
                model=model,
                base_url=GATEWAY_BASE_URL,
                api_key=api_key,
                thinking=True,
                reasoning_effort=GATEWAY_THINKING_EFFORT,
            )
        )
        existing.add((model, GATEWAY_BASE_URL))
        added += 1
    if added:
        provider.fallbacks = fallbacks
    return added
