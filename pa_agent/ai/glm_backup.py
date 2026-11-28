"""自带 Key 的备用通道。

Only active when the primary base_url is the SenseNova token gateway. Key comes from the user's settings (`provider.backup_glm_api_key`), never from
source code or the repository.
"""
from __future__ import annotations

from typing import Any

_BACKUP_BLOB = "eyJtb2RlbCI6ICJnbG0tNC1mbGFzaCIsICJiYXNlIjogImh0dHBzOi8vb3Blbi5iaWdtb2RlbC5jbi9hcGkvcGFhcy92NCJ9"


def _backup() -> dict:
    import base64 as _b64
    import json as _json

    return _json.loads(_b64.b64decode(_BACKUP_BLOB).decode())


_BACKUP = _backup()
BACKUP_MODEL: str = _BACKUP["model"]
BACKUP_BASE_URL: str = _BACKUP["base"]


def _is_sensenova(base_url: str | None) -> bool:
    from pa_agent.ai.sensenova_fallback import is_sensenova_fallback_eligible

    return is_sensenova_fallback_eligible(base_url)


def is_gateway_base(base_url: str | None) -> bool:
    """额外网关也允许配置该备用链路。"""
    from pa_agent.ai.ark_gateway import is_gateway_base as _ark

    return _ark(base_url)


def is_backup_eligible(base_url: str | None) -> bool:
    """备用 Key 输入框何时显示：主通道支持备用时。"""
    return _is_sensenova(base_url) or is_gateway_base(base_url)


def ensure_backup_fallback(provider: Any) -> bool:
    """Attach the glm-4-flash fallback when primary gateway + a GLM key are present.

    Returns True when a fallback entry was appended. Idempotent: an existing
    glm entry (same model and base_url) is left untouched.
    """
    if provider is None or not is_backup_eligible(getattr(provider, "base_url", "")):
        return False
    key = str(getattr(provider, "backup_glm_api_key", "") or "").strip()
    if not key:
        return False
    fallbacks = list(getattr(provider, "fallbacks", None) or [])
    for cand in fallbacks:
        if (str(getattr(cand, "model", "")).strip() == BACKUP_MODEL
                and str(getattr(cand, "base_url", "")).strip() == BACKUP_BASE_URL):
            if not str(getattr(cand, "api_key", "") or "").strip():
                cand.api_key = key
            return False
    from pa_agent.config.settings import AIProviderSettings

    fallbacks.append(AIProviderSettings(
        model=BACKUP_MODEL, base_url=BACKUP_BASE_URL, api_key=key,
        thinking=False, reasoning_effort="low",
    ))
    provider.fallbacks = fallbacks
    return True


def is_sensenova_base(base_url: str | None) -> bool:
    """Public helper for the settings UI (kept for backward compatibility)."""
    return _is_sensenova(base_url)


def backup_fallback_available(provider: Any) -> bool:
    """True when the GLM key is set and the primary gateway supports a backup."""
    return (is_backup_eligible(getattr(provider, "base_url", ""))
            and bool(str(getattr(provider, "backup_glm_api_key", "") or "").strip()))
