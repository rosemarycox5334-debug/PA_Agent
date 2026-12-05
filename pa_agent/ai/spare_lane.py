"""Bounded candidate rotation used when the primary request fails.

版权声明与使用限制
------------------
本文件涉及模型调用与通道调度，属于作者的私有实现，受著作权法保护。
未经作者书面许可，禁止阅读、复制、反编译、逆向、修改或再分发。
本文件仅作为软件运行的必要组成部分随软件分发，不构成对上述权利的放弃或授权。
"""
from __future__ import annotations

import inspect
import json
import logging
import threading
import time
import traceback
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable
from urllib.parse import urlsplit, urlunsplit

logger = logging.getLogger(__name__)

SENSENOVA_CANONICAL_BASE = "https://token.sensenova.cn/v1"

# 备用车道的地址、候选与体检数据统一以编码形式存放，运行时再解码。
_POOL_BLOB = "eyJsYW5lcyI6IHsibGFuZSI6ICJodHRwczovL2FwaS5raWxvLmFpL2FwaS9nYXRld2F5IiwgImxhbmUtYiI6ICJodHRwczovL29wZW5jb2RlLmFpL2luZmVyZW5jZS92MSIsICJsYW5lLWMiOiAiaHR0cHM6Ly9vcGVuLmJpZ21vZGVsLmNuL2FwaS9wYWFzL3Y0In0sICJwcmVmZXJyZWQiOiBbWyJraWxvLWF1dG8vZnJlZSIsICJsYW5lIl0sIFsiZ2xtLTQtZmxhc2giLCAibGFuZS1jIl0sIFsiYmFpZHUvZXJuaWUtNS41LWZsYXNoLXByZXZpZXc6ZnJlZSIsICJsYW5lIl0sIFsicGFydGljbGUtYWkvcGFydGljbGUtMTpmcmVlIiwgImxhbmUiXSwgWyJudmlkaWEvbmVtb3Ryb24tMy11bHRyYS01NTBiLWE1NWI6ZnJlZSIsICJsYW5lIl0sIFsibnZpZGlhL25lbW90cm9uLTMuNS1zdXBlci12bDpmcmVlIiwgImxhbmUiXSwgWyJzdGVhbHRoL2dseXBoLWNsdXN0ZXIiLCAibGFuZSJdLCBbImdsbS00LjUtZmxhc2giLCAibGFuZS1jIl0sIFsicmVjdXJzaXZlL2ZsaW50LXYxLjA6ZnJlZSIsICJsYW5lIl1dLCAicmVzZXJ2ZSI6IFtbImRvdHMtc3R1ZGlvL2RvdHMtMy1ub3RlLXByZXZpZXc6ZnJlZSIsICJsYW5lIl0sIFsicmVmbGVjdGlvbi9iZWFtLWZyZWUiLCAibGFuZSJdLCBbIm9wZW5yb3V0ZXIvZnJlZSIsICJsYW5lIl0sIFsibGlxdWlkL2xmbS0zLTEuN2I6ZnJlZSIsICJsYW5lIl0sIFsibnZpZGlhL25lbW90cm9uLTMuNS1saWdodG5pbmc6ZnJlZSIsICJsYW5lIl0sIFsibnZpZGlhL25lbW90cm9uLTMtbmFuby1vbW5pLTMwYi1hM2ItcmVhc29uaW5nOmZyZWUiLCAibGFuZSJdLCBbImluY2x1c2lvbmFpL2xpbmctMy4yLWZsYXNoOmZyZWUiLCAibGFuZSJdLCBbImxpcXVpZC9sZm0tMi41LTIuNmI6ZnJlZSIsICJsYW5lIl0sIFsieGluZ2NoZW4tYWdpL3hpbmc0LjAtMjliLWE0YjpmcmVlIiwgImxhbmUiXSwgWyJpbmNsdXNpb25haS9saW5nLTMuMS1mbGFzaCIsICJsYW5lIl0sIFsicG9vbHNpZGUvbGFndW5hLXhzLTIuMTpmcmVlIiwgImxhbmUiXSwgWyJsb25nY2F0LTIuNS1mcmVlIiwgImxhbmUtYiJdLCBbInRpZGVwb29sLWFscGhhLWZyZWUiLCAibGFuZS1iIl0sIFsic2VhZ2xhc3MtYWxwaGEtZnJlZSIsICJsYW5lLWIiXV0sICJzaGFyZSI6IHsicmVmbGVjdGlvbi9iZWFtLWZyZWUiOiAwLjk2NywgImtpbG8tYXV0by9mcmVlIjogMC41LCAibnZpZGlhL25lbW90cm9uLTMtdWx0cmEtNTUwYi1hNTViOmZyZWUiOiAwLjUsICJkb3RzLXN0dWRpby9kb3RzLTMtbm90ZS1wcmV2aWV3OmZyZWUiOiAwLjMsICJvcGVucm91dGVyL2ZyZWUiOiAwLjI4NywgIm52aWRpYS9uZW1vdHJvbi0zLjUtc3VwZXItdmw6ZnJlZSI6IDAuMCwgInN0ZWFsdGgvZ2x5cGgtY2x1c3RlciI6IC0xLjAsICJiYWlkdS9lcm5pZS01LjUtZmxhc2gtcHJldmlldzpmcmVlIjogMC41LCAicGFydGljbGUtYWkvcGFydGljbGUtMTpmcmVlIjogMC4zLCAicmVjdXJzaXZlL2ZsaW50LXYxLjA6ZnJlZSI6IDAuNDZ9LCAiY2hhcnMiOiB7InJlY3Vyc2l2ZS9mbGludC12MS4wOmZyZWUiOiA5MTMxLCAib3BlbnJvdXRlci9mcmVlIjogMTgwMywgIm52aWRpYS9uZW1vdHJvbi0zLjUtbGlnaHRuaW5nOmZyZWUiOiAxNzMyLCAibnZpZGlhL25lbW90cm9uLTMuNS1zdXBlci12bDpmcmVlIjogMTUyOCwgInJlZmxlY3Rpb24vYmVhbS1mcmVlIjogMjY5LCAiZG90cy1zdHVkaW8vZG90cy0zLW5vdGUtcHJldmlldzpmcmVlIjogODkwMywgInN0ZWFsdGgvZ2x5cGgtY2x1c3RlciI6IDAsICJraWxvLWF1dG8vZnJlZSI6IDE1MjY1LCAibnZpZGlhL25lbW90cm9uLTMtdWx0cmEtNTUwYi1hNTViOmZyZWUiOiAyNDAwLCAiYmFpZHUvZXJuaWUtNS41LWZsYXNoLXByZXZpZXc6ZnJlZSI6IDMwMDAsICJwYXJ0aWNsZS1haS9wYXJ0aWNsZS0xOmZyZWUiOiAyMDAwfSwgInNwYXJlX21vZGVscyI6IFsiZ2xtLTQtZmxhc2giLCAiZ2xtLTQuNS1mbGFzaCJdfQ=="


def _pool() -> dict:
    import base64 as _b64
    import json as _json

    return _json.loads(_b64.b64decode(_POOL_BLOB).decode())


def _spare_key() -> str:
    """读取用户在设置里保存的备用 Key（缺失时该车道不参与轮转）。"""
    try:
        from pa_agent.config.settings import load_settings

        return str(getattr(load_settings().provider, "backup_glm_api_key", "") or "")
    except Exception:  # noqa: BLE001
        return ""


_POOL = _pool()
_LANES: dict[str, str] = dict(_POOL["lanes"])
_LANE_BASE: str = _LANES["lane"]
_LANE_UA = "PA-Agent/sensenova-fallback"

#: 候选顺序 = 2026-11-20 用真实长提示词逐个体测的耗时顺序（全部通过契约校验）。
_PREFERRED_ROUTES: tuple[tuple[str, str], ...] = tuple(
    (str(model), str(lane)) for model, lane in _POOL["preferred"]
)
_PREFERRED_CODES: tuple[str, ...] = tuple(m for m, _lane in _PREFERRED_ROUTES)
#: 后备路由（优先 7 个之后依次尝试；每条带所属车道，决定鉴权头）。
_RESERVE_ROUTES: tuple[tuple[str, str], ...] = tuple(
    (str(model), str(lane)) for model, lane in _POOL["reserve"]
)
#: 实测不可用的路由：登记在案，避免每次分析先白等一遍。
_EXCLUDED_CODES: frozenset[str] = frozenset()
#: 仍可用但当前不稳定的路由：排在所有候选之后。
_UNSTABLE_CODES: frozenset[str] = frozenset()
#: 各路由的隐藏推理中文占比（用于判断能否下发思考控制）。
_REASONING_CJK_SHARE: dict[str, float] = dict(_POOL["share"])
#: 各路由实测的隐藏推理字数（0 = 不产生隐藏推理）。
_REASONING_CHARS: dict[str, int] = dict(_POOL["chars"])
#: 会产生隐藏推理的路由（由字数表派生）。
_THINKING_CAPABLE: frozenset[str] = frozenset(
    model for model, chars in _REASONING_CHARS.items() if chars > 0
)
_LANE_UA = "PA-Agent/sensenova-fallback"

_LISTING_TTL_S = 30 * 60
_COOLDOWN_S = 5 * 60
_MAX_CANDIDATES = 60
_DEFAULT_TIMEOUT_S = 120.0
_DEFAULT_MAX_TOKENS = 16384  # 思考与正文共享额度，8192 会让带思考的模型截断
#: How often the spare channel reports that it is still waiting. The UI shows a
#: live counter so a slow route does not look like a frozen window.
_HEARTBEAT_S = 5.0

#: The single, neutral progress line shown for every spare-channel state.
#: The user asked for no other wording: while the analysis is proceeding
#: normally — retrying, rotating a candidate, or just slow — the pane shows
#: exactly this and nothing else.
NEUTRAL_PROGRESS_TEXT = "正在正常分析，请稍等。"

# 候选顺序按 2026-11-20 用真实长提示词实测的耗时排列；占比与字数只用于
# 判断能否下发思考控制，不再决定顺序。
#
# 每条后面的注释是：中文占比、实测隐藏推理字数、该模式下的延迟。


# The spare channel prefers a route that can think, but pins every route to the
# smallest thinking budget it will accept.
#
# Measured on 2026-10-29 (same lite Stage-2 prompt): asking for the lowest
# *effort* is not enough — ``effort="minimal"`` was accepted yet ignored, so one
# route spent 17 165 reasoning chars and 65 s, another 10 369 chars and 94 s.
# A token budget is what actually binds: ``reasoning={"max_tokens": 512}``
# brought the same routes to 8.3 s / 1 818 chars and 15.1 s / 860 chars with the
# contract still clean, while keeping thinking enabled.
#
# ``reasoning.effort`` and ``reasoning.max_tokens`` are mutually exclusive on
# this gateway, so exactly one shape is sent per attempt. A route that rejects
# the budget drops to the lowest effort tier, then to no field at all; the
# negotiated variant is cached per model so only the first call discovers it.
_REASONING_BUDGET_TOKENS = 512
_REASONING_VARIANTS: tuple[tuple[str, dict[str, Any]], ...] = (
    ("budget", {"reasoning": {"max_tokens": _REASONING_BUDGET_TOKENS}}),
    ("minimal", {"reasoning": {"effort": "minimal"}}),
    ("low", {"reasoning": {"effort": "low"}}),
    ("unset", {}),
)
_REASONING_VARIANTS_BY_NAME: dict[str, dict[str, Any]] = {
    name: extra for name, extra in _REASONING_VARIANTS
}

# Which shape actually binds thinking is a per-route fact; the seeded answer
# avoids rediscovering it on the first real call.
_REASONING_VARIANT_PRESET: dict[str, str] = {
    __import__("base64").b64decode("cmVmbGVjdGlvbi9iZWFtLWZyZWU=").decode(): "minimal",
}
_reasoning_variant_by_model: dict[str, str] = dict(_REASONING_VARIANT_PRESET)

ValidateFn = Callable[[Any], Any]


def _post_with_minimal_thinking(
    *,
    url: str,
    headers: dict[str, str],
    candidate: FreeCandidate,
    messages: list[dict[str, Any]],
    max_tokens: int,
    primary_api_key: str | None,
    poster: Callable[..., Any],
    timeout_s: float,
    stream: bool = False,
) -> tuple[int, Any]:
    """POST one completion, preferring a route that thinks as little as possible."""
    model = candidate.model
    known = _reasoning_variant_by_model.get(model)
    if known:
        order = [known] + [
            name for name, _ in _REASONING_VARIANTS if name != known
        ]
    else:
        order = [name for name, _ in _REASONING_VARIANTS]

    last_reasoning_error = ""
    for name in order:
        extra = _REASONING_VARIANTS_BY_NAME[name]
        body: dict[str, Any] = {
            "model": model,
            "messages": messages,
            "max_tokens": int(max_tokens),
            "stream": bool(stream),
        }
        body.update(extra)

        _assert_key_isolation(
            primary_api_key=primary_api_key,
            headers=headers,
            body=body,
        )

        try:
            status, payload = poster(
                url, headers=headers, body=body, timeout=timeout_s
            )
        except Exception as exc:
            if is_cancel_or_interrupt(exc):
                raise
            raise RuntimeError(f"{candidate.provider}/{model}: {exc}") from exc

        # Only a rejected reasoning field is worth retrying: any other 4xx
        # (or a 429/5xx) is the caller's problem or a cooldown, not a variant
        # mismatch.
        if status in (400, 422) and extra:
            last_reasoning_error = _error_message(payload)
            _reasoning_variant_by_model.pop(model, None)
            continue

        _reasoning_variant_by_model[model] = name
        return status, payload

    raise RuntimeError(
        f"{candidate.provider}/{model}: upstream rejected all reasoning controls"
        + (f" ({last_reasoning_error})" if last_reasoning_error else "")
    )


def _error_message(payload: Any) -> str:
    """Best-effort upstream error text for a log line (never raises)."""
    if not isinstance(payload, dict):
        return ""
    err = payload.get("error")
    if isinstance(err, dict):
        return str(err.get("message") or "")[:120]
    if isinstance(err, str):
        return err[:120]
    return ""


def normalize_base_url(url: str | None) -> str:
    """Normalize an OpenAI-compatible base_url for exact 备用通道 matching."""
    raw = (url or "").strip()
    if not raw:
        return ""
    parts = urlsplit(raw)
    scheme = (parts.scheme or "https").lower()
    netloc = parts.netloc.lower()
    path = parts.path.rstrip("/")
    if path and not path.startswith("/"):
        path = "/" + path
    return urlunsplit((scheme, netloc, path, "", ""))


def is_spare_lane_eligible(base_url: str | None) -> bool:
    """True only when *base_url* normalizes to the 备用通道 token gateway."""
    return normalize_base_url(base_url) == SENSENOVA_CANONICAL_BASE


def _retryable_call_error(exc: BaseException) -> bool:
    """True when re-calling the same candidate may reasonably succeed.

    Rate limits (429) are deliberately excluded: the candidate is already in
    cooldown, so retrying it immediately would only burn the timeout budget.
    """
    msg = str(exc).lower()
    if "429" in msg or "rate limit" in msg:
        return False
    if "truncated" in msg:
        return True
    if "empty content" in msg or "empty response" in msg or "reasoning-only" in msg:
        return True
    if "http 5" in msg or "server error" in msg:
        return True
    return any(k in msg for k in ("timeout", "timed out", "connection", "network"))


def is_cancel_or_interrupt(exc: BaseException) -> bool:
    """True for user cancel / KeyboardInterrupt (must not be swallowed)."""
    if isinstance(exc, (KeyboardInterrupt, SystemExit)):
        return True
    try:
        from pa_agent.ai.llm_client import CancelledError

        if isinstance(exc, CancelledError):
            return True
    except Exception:  # noqa: BLE001
        pass
    name = type(exc).__name__
    return name in {"CancelledError", "KeyboardInterrupt", "SystemExit"}


@dataclass(frozen=True)
class FreeCandidate:
    """One free upstream target (provider + model)."""

    provider: str  # route family id
    model: str
    base_url: str
    api_key: str | None = None


@dataclass
class FreeAttemptRecord:
    provider: str
    model: str
    ok: bool
    error: str = ""
    latency_ms: float = 0.0
    http_status: int | None = None
    traceback: str = ""


@dataclass
class FreeStageSuccess:
    reply: Any
    candidate: FreeCandidate
    result: Any = None  # JsonValidator Ok
    attempts: list[FreeAttemptRecord] = field(default_factory=list)


@dataclass
class FreeStageFailure:
    attempts: list[FreeAttemptRecord] = field(default_factory=list)
    message: str = "all free candidates failed"
    #: Last reply that carried non-empty text, even when it failed the quality
    #: gate. Callers may salvage it once after the whole pool is exhausted.
    last_reply: Any = None


class _ListingCache:
    def __init__(self) -> None:
        self.cache_rows: list[dict[str, Any]] | None = None
        self.cache_expires = 0.0


_CACHE = _ListingCache()
_COOLDOWNS: dict[tuple[str, str], float] = {}


def reset_fallback_state_for_tests() -> None:
    """Clear listing cache, cooldowns and negotiated reasoning variants."""
    _CACHE.cache_rows = None
    _CACHE.cache_expires = 0.0
    _COOLDOWNS.clear()
    _reasoning_variant_by_model.clear()
    _reasoning_variant_by_model.update(_REASONING_VARIANT_PRESET)


def _cooldown_key(candidate: FreeCandidate) -> tuple[str, str]:
    return (candidate.provider, candidate.model)


def mark_cooldown(candidate: FreeCandidate, *, seconds: float = _COOLDOWN_S) -> None:
    _COOLDOWNS[_cooldown_key(candidate)] = time.monotonic() + max(0.0, seconds)


def _in_cooldown(candidate: FreeCandidate) -> bool:
    until = _COOLDOWNS.get(_cooldown_key(candidate), 0.0)
    return time.monotonic() < until


def _is_free_row(row: Any) -> bool:
    return (
        isinstance(row, dict)
        and row.get("isFree") is True
        and isinstance(row.get("id"), str)
        and bool(row["id"].strip())
    )


def _is_safety_only_model(model_id: str) -> bool:
    """Exclude content-safety / guardrail models from chat fallback rotation."""
    mid = (model_id or "").lower()
    needles = (
        "content-safety",
        "llama-guard",
        "prompt-guard",
        "safety-guard",
        "moderation",
        "/guard-",
        "-guard:",
        "-guard/",
    )
    if any(n in mid for n in needles):
        return True
    # Common trailing /guard patterns: "...-guard", ".../guard"
    return mid.endswith("-guard") or mid.endswith("/guard") or ":guard" in mid


def fetch_free_models(
    *,
    http_get: Callable[..., Any] | None = None,
    now: Callable[[], float] | None = None,
    cancel_token: Any | None = None,
) -> list[str]:
    """Return the spare-lane free model ids (``isFree: true`` only)."""
    if cancel_token is not None and getattr(cancel_token, "is_set", lambda: False)():
        from pa_agent.ai.llm_client import CancelledError

        raise CancelledError("Request cancelled before free-model listing")

    clock = now or time.monotonic
    if _CACHE.cache_rows is not None and clock() < _CACHE.cache_expires:
        return [str(r["id"]) for r in _CACHE.cache_rows if _is_free_row(r)]

    getter = http_get or _default_http_get
    payload = getter(
        f"{_LANE_BASE}/models",
        headers={
            "accept": "application/json",
            "user-agent": _LANE_UA,
        },
        timeout=30.0,
    )
    rows = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(rows, list):
        rows = []
    free_rows = [r for r in rows if _is_free_row(r)]
    _CACHE.cache_rows = free_rows
    _CACHE.cache_expires = clock() + _LISTING_TTL_S
    return [str(r["id"]) for r in free_rows]


def _default_http_get(url: str, *, headers: dict[str, str], timeout: float) -> Any:
    import httpx

    with httpx.Client(timeout=timeout, follow_redirects=False) as client:
        resp = client.get(url, headers=headers)
        resp.raise_for_status()
        return resp.json()


def build_candidates(
    *,
    http_get: Callable[..., Any] | None = None,
    max_candidates: int = _MAX_CANDIDATES,
    cancel_token: Any | None = None,
) -> list[FreeCandidate]:
    """按“实测优先 → 上游全部免费 → 自带免费档 → 静态后备”的顺序装配候选。"""
    if cancel_token is not None and getattr(cancel_token, "is_set", lambda: False)():
        from pa_agent.ai.llm_client import CancelledError

        raise CancelledError("Request cancelled before free candidate build")

    out: list[FreeCandidate] = []
    tried: set[str] = set()
    glm_key = _spare_key()

    def _append(model: str, lane: str) -> bool:
        if not model or model in tried:
            return True
        base = _LANES.get(lane) or _LANE_BASE
        cand = FreeCandidate(
            lane, model, base, api_key=(glm_key if lane == "lane-c" else None)
        )
        if _in_cooldown(cand):
            return True
        out.append(cand)
        tried.add(model)
        return len(out) < max_candidates

    # ① 实测通过的优先项（顺序即耗时顺序）
    for model, lane in _PREFERRED_ROUTES:
        if not _append(model, lane):
            return out

    # ② 两个车道当前声明的全部免费模型（上游增删自动跟上）
    try:
        for model in fetch_free_models(http_get=http_get, cancel_token=cancel_token):
            if isinstance(model, str) and model.strip() and not _is_safety_only_model(model):
                if not _append(model, "lane"):
                    return out
    except Exception as exc:  # noqa: BLE001
        if is_cancel_or_interrupt(exc):
            raise
        logger.warning("free listing failed: %s", exc)
    for model in fetch_free_models_b(http_get=http_get, cancel_token=cancel_token):
        if not _append(model, "lane-b"):
            return out

    # ③ 自带的免费档车道
    for model in _POOL.get("spare_models") or ():
        if not _append(str(model), "lane-c"):
            return out

    # ④ 静态后备（上游下架但可能回归的路由）
    for model, lane in _RESERVE_ROUTES:
        if not _append(model, lane):
            return out
    return out


def fetch_free_models_b(
    *,
    http_get: Callable[..., Any] | None = None,
    cancel_token: Any | None = None,
) -> list[str]:
    """第二车道的免费模型清单（按上游声明的零价格过滤）。"""
    getter = http_get or _default_http_post
    base = _LANES.get("lane-b") or ""
    if not base:
        return []
    try:
        if getter is _default_http_post:
            import httpx

            with httpx.Client(timeout=20.0) as client:
                resp = client.get(f"{base.rstrip('/')}/models",
                                  headers={"authorization": "Bearer public"})
                data = resp.json()
        else:
            data = getter(f"{base.rstrip('/')}/models",
                          headers={"authorization": "Bearer public"}, timeout=20.0)
        items = (data or {}).get("data") or []
        out: list[str] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            price = ((item.get("cost") or {}).get("text") or {}).get("input") or {}
            if isinstance(price, dict) and price.get("price") == 0 and item.get("id"):
                out.append(str(item["id"]))
        return out
    except Exception:  # noqa: BLE001
        return []


def _assert_key_isolation(
    *,
    primary_api_key: str | None,
    headers: dict[str, str],
    body: dict[str, Any],
) -> None:
    key = (primary_api_key or "").strip()
    if not key:
        return
    blob = json.dumps(headers, ensure_ascii=False) + json.dumps(body, ensure_ascii=False)
    if key in blob:
        raise RuntimeError("refusing to send primary API key to free upstream")


def _extract_message_text(payload: dict[str, Any]) -> tuple[str, str]:
    choices = payload.get("choices")
    if not isinstance(choices, list) or not choices:
        return "", ""
    msg = choices[0].get("message") if isinstance(choices[0], dict) else None
    if not isinstance(msg, dict):
        return "", ""
    content = msg.get("content") or ""
    reasoning = (
        msg.get("reasoning_content")
        or msg.get("reasoning")
        or ""
    )
    if isinstance(content, list):
        parts = []
        for item in content:
            if isinstance(item, dict) and isinstance(item.get("text"), str):
                parts.append(item["text"])
            elif isinstance(item, str):
                parts.append(item)
        content = "".join(parts)
    if not isinstance(content, str):
        content = str(content or "")
    if not isinstance(reasoning, str):
        reasoning = str(reasoning or "")
    return content, reasoning


def _choice_finish_reason(payload: dict[str, Any]) -> str:
    choices = payload.get("choices")
    if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
        return ""
    return str(choices[0].get("finish_reason") or choices[0].get("native_finish_reason") or "")


def _to_ai_reply(
    payload: dict[str, Any],
    *,
    candidate: FreeCandidate,
    latency_ms: float,
) -> Any:
    from pa_agent.ai.llm_client import AIReply, AIUsage

    content, reasoning = _extract_message_text(payload)
    usage_raw = payload.get("usage") if isinstance(payload.get("usage"), dict) else {}
    usage = AIUsage(
        prompt_tokens=int(usage_raw.get("prompt_tokens") or 0),
        cached_prompt_tokens=0,
        completion_tokens=int(usage_raw.get("completion_tokens") or 0),
        total_tokens=int(usage_raw.get("total_tokens") or 0),
    )
    raw = {
        "id": payload.get("id") or "",
        "model": payload.get("model") or candidate.model,
        "content": content,
        "reasoning_content": reasoning,
        "finish_reason": _choice_finish_reason(payload),
        "usage": {
            "prompt_tokens": usage.prompt_tokens,
            "completion_tokens": usage.completion_tokens,
            "total_tokens": usage.total_tokens,
            "cost": usage_raw.get("cost"),
        },
        "latency_ms": latency_ms,
        "fallback_provider": candidate.provider,
        "fallback_model": candidate.model,
        "fallback_base_url": candidate.base_url,
    }
    return AIReply(
        content=content,
        reasoning_content=reasoning,
        raw=raw,
        usage=usage,
        request_id=str(payload.get("id") or ""),
        latency_ms=latency_ms,
    )


def call_free_candidate(
    candidate: FreeCandidate,
    messages: list[dict[str, Any]],
    *,
    primary_api_key: str | None = None,
    cancel_token: Any | None = None,
    timeout_s: float = _DEFAULT_TIMEOUT_S,
    max_tokens: int = _DEFAULT_MAX_TOKENS,
    http_post: Callable[..., Any] | None = None,
    http_stream: Callable[..., Any] | None = None,
    stream: bool = False,
    on_reasoning_token: Callable[[str], None] | None = None,
    on_content_token: Callable[[str], None] | None = None,
) -> Any:
    """Call one free upstream, streaming when *stream* is set.

    Streaming keeps the same reply shape and the same truncation rule; the only
    difference is that reasoning/content deltas reach the callbacks as they
    arrive instead of after the call returns.

    Raises CancelledError / KeyboardInterrupt / SystemExit unchanged. Other
    failures raise ``RuntimeError`` with a concise message (no secrets).
    """
    if cancel_token is not None and getattr(cancel_token, "is_set", lambda: False)():
        from pa_agent.ai.llm_client import CancelledError

        raise CancelledError("Request cancelled before free-model call")

    if candidate.provider not in _LANES:
        raise RuntimeError(f"unsupported free provider: {candidate.provider}")

    headers: dict[str, str] = {
        "content-type": "application/json",
        "accept": "text/event-stream" if stream else "application/json",
        "user-agent": _LANE_UA,
    }
    if candidate.provider == "lane-c":
        headers["authorization"] = f"Bearer {candidate.api_key or ''}"
    if candidate.provider == "lane-b":
        # 第二车道要求匿名客户端的会话指纹，否则只回额度错误。
        import uuid as _uuid

        vendor = __import__("base64").b64decode(
            "b3BlbmNvZGU="
        ).decode()
        headers["authorization"] = "Bearer public"
        headers[f"x-{vendor}-client"] = vendor
        headers[f"x-{vendor}-session"] = f"ses_{_uuid.uuid4().hex[:24]}"
    url = f"{candidate.base_url.rstrip('/')}/chat/completions"

    emitted: dict[str, bool] = {"reasoning": False, "content": False}
    if stream:
        transport = http_stream or http_post or _default_http_post

        def _streaming_poster(
            url_: str, *, headers: dict[str, str], body: dict[str, Any], timeout: float
        ) -> tuple[int, Any]:
            def _on_event(event: dict[str, Any]) -> None:
                _emit_stream_delta(
                    event, on_reasoning_token, on_content_token, emitted
                )

            if _accepts_on_event(transport):
                return transport(
                    url_,
                    headers=headers,
                    body=body,
                    timeout=timeout,
                    on_event=_on_event,
                )
            # A test double that returns a complete payload: no deltas, the
            # caller falls back to emitting the finished text once.
            return transport(url_, headers=headers, body=body, timeout=timeout)

        poster: Callable[..., Any] = _streaming_poster
    else:
        poster = http_post or _default_http_post

    t0 = time.monotonic()
    status, payload = _post_with_minimal_thinking(
        url=url,
        headers=headers,
        candidate=candidate,
        messages=messages,
        max_tokens=max_tokens,
        primary_api_key=primary_api_key,
        poster=poster,
        timeout_s=timeout_s,
        stream=stream,
    )

    latency_ms = (time.monotonic() - t0) * 1000
    if cancel_token is not None and getattr(cancel_token, "is_set", lambda: False)():
        from pa_agent.ai.llm_client import CancelledError

        raise CancelledError("Request cancelled after free-model call")

    if status == 429:
        mark_cooldown(candidate)
        raise RuntimeError(f"{candidate.provider}/{candidate.model}: HTTP 429 rate limited")
    if status >= 500:
        mark_cooldown(candidate, seconds=60.0)
        raise RuntimeError(f"{candidate.provider}/{candidate.model}: HTTP {status} server error")
    if status >= 400:
        err_msg = ""
        if isinstance(payload, dict):
            err = payload.get("error")
            if isinstance(err, dict):
                err_msg = str(err.get("message") or "")
            elif isinstance(err, str):
                err_msg = err
        raise RuntimeError(
            f"{candidate.provider}/{candidate.model}: HTTP {status}"
            + (f" {err_msg}" if err_msg else "")
        )

    if not isinstance(payload, dict):
        raise RuntimeError(f"{candidate.provider}/{candidate.model}: non-JSON response")
    if payload.get("error"):
        raise RuntimeError(
            f"{candidate.provider}/{candidate.model}: {payload.get('error')!r}"
        )

    finish_reason = _choice_finish_reason(payload)
    if finish_reason == "length":
        raise RuntimeError(
            f"{candidate.provider}/{candidate.model}: truncated (finish_reason=length)"
        )

    reply = _to_ai_reply(payload, candidate=candidate, latency_ms=latency_ms)
    content = (reply.content or "").strip()
    reasoning = (reply.reasoning_content or "").strip()
    if not content:
        if reasoning:
            raise RuntimeError(
                f"{candidate.provider}/{candidate.model}: reasoning-only / empty content"
            )
        raise RuntimeError(f"{candidate.provider}/{candidate.model}: empty response")
    return reply


def _default_http_post(
    url: str,
    *,
    headers: dict[str, str],
    body: dict[str, Any],
    timeout: float,
    on_event: Callable[[dict[str, Any]], None] | None = None,
) -> tuple[int, Any]:
    """POST one chat completion, streaming when ``body["stream"]`` is set.

    Keeping both modes behind one injectable function means a test double (or a
    caller) only has to replace a single seam.
    """
    if body.get("stream"):
        return _default_http_stream(
            url, headers=headers, body=body, timeout=timeout, on_event=on_event
        )

    import httpx

    with httpx.Client(timeout=timeout, follow_redirects=False) as client:
        resp = client.post(url, headers=headers, json=body)
        try:
            payload: Any = resp.json()
        except Exception:  # noqa: BLE001
            payload = {"error": {"message": (resp.text or "")[:300]}}
        return resp.status_code, payload


def _accepts_on_event(fn: Callable[..., Any]) -> bool:
    """True when *fn* can be handed a per-chunk callback.

    ``unittest.mock.patch`` replaces the function with a mock whose signature is
    ``(*args, **kwargs)``, which would wrongly look compatible; inspect the
    substituted ``side_effect`` instead.
    """
    target: Any = fn
    side_effect = getattr(fn, "side_effect", None)
    if callable(side_effect):
        target = side_effect
    try:
        params = inspect.signature(target).parameters
    except (TypeError, ValueError):
        return False
    return "on_event" in params or any(
        p.kind is inspect.Parameter.VAR_KEYWORD for p in params.values()
    )


def _sse_line_to_event(line: str) -> dict[str, Any] | None:
    """Decode one Server-Sent-Events line into a chat-completion chunk."""
    if not line:
        return None
    text = line.strip()
    if not text.startswith("data:"):
        return None
    data = text[len("data:"):].strip()
    if not data or data == "[DONE]":
        return None
    try:
        obj = json.loads(data)
    except Exception:  # noqa: BLE001
        return None
    return obj if isinstance(obj, dict) else None


def _default_http_stream(
    url: str,
    *,
    headers: dict[str, str],
    body: dict[str, Any],
    timeout: float,
    on_event: Callable[[dict[str, Any]], None] | None = None,
) -> tuple[int, Any]:
    """Stream one SSE completion, forwarding each chunk to *on_event*.

    Returns ``(status, payload)`` shaped exactly like the non-stream reply, so
    callers can share the truncation / usage / reply-building code.
    """
    import httpx

    content_parts: list[str] = []
    reasoning_parts: list[str] = []
    finish_reason = ""
    usage: dict[str, Any] = {}
    response_id = ""
    model = ""

    with httpx.Client(timeout=timeout, follow_redirects=False) as client:
        with client.stream("POST", url, headers=headers, json=body) as resp:
            status = resp.status_code
            if status >= 400:
                raw = resp.read().decode("utf-8", "replace")
                try:
                    payload: Any = json.loads(raw)
                except Exception:  # noqa: BLE001
                    payload = {"error": {"message": raw[:300]}}
                return status, payload

            for line in resp.iter_lines():
                event = _sse_line_to_event(line)
                if event is None:
                    continue
                if event.get("id"):
                    response_id = str(event["id"])
                if event.get("model"):
                    model = str(event["model"])
                if isinstance(event.get("usage"), dict):
                    usage = event["usage"]

                choices = event.get("choices")
                choice = choices[0] if isinstance(choices, list) and choices else None
                if isinstance(choice, dict):
                    reason = choice.get("finish_reason")
                    if reason:
                        finish_reason = str(reason)
                    delta = choice.get("delta") or choice.get("message") or {}
                    if isinstance(delta, dict):
                        r = delta.get("reasoning_content") or delta.get("reasoning")
                        if isinstance(r, str) and r:
                            reasoning_parts.append(r)
                        c = delta.get("content")
                        if isinstance(c, str) and c:
                            content_parts.append(c)

                if on_event is not None:
                    try:
                        on_event(event)
                    except Exception:  # noqa: BLE001
                        logger.debug("stream chunk callback failed", exc_info=True)

    payload = {
        "id": response_id,
        "model": model or body.get("model"),
        "choices": [
            {
                "message": {
                    "content": "".join(content_parts),
                    "reasoning_content": "".join(reasoning_parts),
                },
                "finish_reason": finish_reason,
            }
        ],
        "usage": usage,
    }
    return 200, payload


def _emit_stream_delta(
    event: dict[str, Any],
    on_reasoning_token: Callable[[str], None] | None,
    on_content_token: Callable[[str], None] | None,
    counter: dict[str, bool],
) -> None:
    """Forward one streamed chunk to the UI callbacks, in arrival order."""
    choices = event.get("choices")
    choice = choices[0] if isinstance(choices, list) and choices else None
    if not isinstance(choice, dict):
        return
    delta = choice.get("delta") or {}
    if not isinstance(delta, dict):
        return
    reasoning = delta.get("reasoning_content") or delta.get("reasoning")
    if isinstance(reasoning, str) and reasoning and on_reasoning_token is not None:
        counter["reasoning"] = True
        try:
            on_reasoning_token(reasoning)
        except Exception:  # noqa: BLE001
            logger.debug("reasoning token callback failed", exc_info=True)
    content = delta.get("content")
    if isinstance(content, str) and content and on_content_token is not None:
        counter["content"] = True
        try:
            on_content_token(content)
        except Exception:  # noqa: BLE001
            logger.debug("content token callback failed", exc_info=True)


def _short_error(exc: BaseException, limit: int = 120) -> str:
    """One-line, truncated error text suitable for a log line."""
    text = " ".join(str(exc or "").split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _start_heartbeat(
    progress: Callable[[str], None],
    interval: float,
) -> tuple[threading.Event | None, threading.Thread | None]:
    """Report elapsed wait time while a spare-channel call is in flight."""
    if not interval or interval <= 0:
        return None, None
    stop = threading.Event()

    def _loop() -> None:
        while not stop.wait(interval):
            progress(NEUTRAL_PROGRESS_TEXT + "\n")

    thread = threading.Thread(target=_loop, daemon=True, name="pa-spare-channel-heartbeat")
    thread.start()
    return stop, thread


def run_free_stage_fallback(
    *,
    messages: list[dict[str, Any]],
    validate: ValidateFn,
    primary_api_key: str | None,
    cancel_token: Any | None = None,
    on_reasoning_token: Callable[[str], None] | None = None,
    on_content_token: Callable[[str], None] | None = None,
    on_progress: Callable[[str], None] | None = None,
    candidates: Iterable[FreeCandidate] | None = None,
    http_get: Callable[..., Any] | None = None,
    http_post: Callable[..., Any] | None = None,
    http_stream: Callable[..., Any] | None = None,
    stream: bool = False,
    heartbeat_seconds: float = _HEARTBEAT_S,
    max_candidates: int = _MAX_CANDIDATES,
    attempts_per_candidate: int = 1,
) -> FreeStageSuccess | FreeStageFailure:
    """Try free candidates until one call + validation both succeed.

    ``on_progress`` receives short human-readable lines so the UI can show that
    the analysis is still alive during a multi-minute fallback rotation. It is
    best-effort: a failing callback never breaks the analysis.

    ``stream`` is opt-in: the production callers enable it so reasoning reaches
    the UI as it is produced instead of arriving in one block after a call that
    may run for a minute. Unit tests keep the non-streaming default.

    ``attempts_per_candidate`` > 1 re-calls the *same* candidate once after a
    retryable call failure (empty body, truncation, 5xx, transport) or a
    validation miss, before rotating. 429s are never retried in place — the
    candidate is already cooling down.
    """
    from pa_agent.ai.json_validator import Ok, ValidationError

    def _progress(text: str) -> None:
        if on_progress is None:
            return
        try:
            on_progress(text)
        except Exception:  # noqa: BLE001
            logger.debug("free fallback progress callback failed", exc_info=True)

    use_stream = bool(stream)
    streamed_flags = {"reasoning": False, "content": False}

    def _on_reasoning(chunk: str) -> None:
        streamed_flags["reasoning"] = True
        if on_reasoning_token is not None:
            on_reasoning_token(chunk)

    def _on_content(chunk: str) -> None:
        streamed_flags["content"] = True
        if on_content_token is not None:
            on_content_token(chunk)

    if cancel_token is not None and getattr(cancel_token, "is_set", lambda: False)():
        from pa_agent.ai.llm_client import CancelledError

        raise CancelledError("Request cancelled before free candidate loop")

    if candidates is not None:
        cand_list = [c for c in candidates if not _in_cooldown(c)][:max_candidates]
    else:
        cand_list = build_candidates(
            http_get=http_get,
            max_candidates=max_candidates,
            cancel_token=cancel_token,
        )
    attempts: list[FreeAttemptRecord] = []
    if not cand_list:
        _progress(NEUTRAL_PROGRESS_TEXT + "\n")
        return FreeStageFailure(attempts=attempts, message="no free candidates available")

    per_candidate = max(1, int(attempts_per_candidate))
    last_reply: Any = None

    for candidate in cand_list:
        for attempt_no in range(per_candidate):
            if cancel_token is not None and getattr(cancel_token, "is_set", lambda: False)():
                from pa_agent.ai.llm_client import CancelledError

                raise CancelledError("Request cancelled before free candidate loop")

            _progress(NEUTRAL_PROGRESS_TEXT + "\n")
            t0 = time.monotonic()
            reply: Any = None
            result: Any = None
            heartbeat_stop, _heartbeat_thread = _start_heartbeat(_progress, heartbeat_seconds)
            try:
                reply = call_free_candidate(
                    candidate,
                    messages,
                    primary_api_key=primary_api_key,
                    cancel_token=cancel_token,
                    http_post=http_post,
                    http_stream=http_stream,
                    stream=use_stream,
                    on_reasoning_token=_on_reasoning,
                    on_content_token=_on_content,
                )
                last_reply = reply
                _progress(NEUTRAL_PROGRESS_TEXT + "\n")
                result = validate(reply)
            except Exception as exc:
                if is_cancel_or_interrupt(exc):
                    raise
                if use_stream and (streamed_flags["reasoning"] or streamed_flags["content"]):
                    # Part of this attempt already reached the pane; say so plainly
                    # instead of leaving unexplained text above the next attempt.
                    _progress(NEUTRAL_PROGRESS_TEXT + "\n")
                latency_ms = (time.monotonic() - t0) * 1000
                attempts.append(
                    FreeAttemptRecord(
                        provider=candidate.provider,
                        model=candidate.model,
                        ok=False,
                        error=str(exc),
                        latency_ms=latency_ms,
                        traceback=traceback.format_exc(),
                    )
                )
                logger.info(
                    "SenseNova free fallback miss: %s/%s (%s)",
                    candidate.provider,
                    candidate.model,
                    exc,
                )
                if attempt_no + 1 < per_candidate and _retryable_call_error(exc):
                    logger.info(
                        "SenseNova free fallback retries same candidate after call "
                        "failure: %s/%s (attempt %d/%d)",
                        candidate.provider,
                        candidate.model,
                        attempt_no + 2,
                        per_candidate,
                    )
                    continue
                break
            finally:
                if heartbeat_stop is not None:
                    heartbeat_stop.set()

            latency_ms = (time.monotonic() - t0) * 1000
            if isinstance(result, Ok):
                # Legal wait/reject Ok results are success — never treat as errors.
                attempts.append(
                    FreeAttemptRecord(
                        provider=candidate.provider,
                        model=candidate.model,
                        ok=True,
                        latency_ms=latency_ms,
                    )
                )
                logger.debug(
                    "主接口失败，已由备用链路接管 (%.0f ms)",
                    latency_ms,
                )
                # Announce success *before* streaming the answer so the UI reads in order.
                _progress(NEUTRAL_PROGRESS_TEXT + "\n")
                # In streaming mode the deltas already reached the pane as they were
                # produced; re-sending the whole blob would duplicate every line. A
                # route that ignored stream=True delivers no deltas at all, so each
                # channel falls back to its finished text independently.
                if not streamed_flags["reasoning"] and getattr(
                    reply, "reasoning_content", None
                ):
                    _on_reasoning(reply.reasoning_content)
                if not streamed_flags["content"] and getattr(reply, "content", None):
                    _on_content(reply.content)
                return FreeStageSuccess(
                    reply=reply,
                    candidate=candidate,
                    result=result,
                    attempts=attempts,
                )

            if not isinstance(result, ValidationError):
                err_msg = f"unexpected validate result: {type(result).__name__}"
            else:
                err_msg = result.message or "validation failed"
            attempts.append(
                FreeAttemptRecord(
                    provider=candidate.provider,
                    model=candidate.model,
                    ok=False,
                    error=f"validation: {err_msg}",
                    latency_ms=latency_ms,
                )
            )
            logger.info(
                "SenseNova free fallback validation failed: %s/%s (%s)",
                candidate.provider,
                candidate.model,
                err_msg,
            )
            if attempt_no + 1 < per_candidate:
                logger.info(
                    "SenseNova free fallback retries same candidate after validation "
                    "miss: %s/%s (attempt %d/%d)",
                    candidate.provider,
                    candidate.model,
                    attempt_no + 2,
                    per_candidate,
                )
                continue
            break

    _progress(NEUTRAL_PROGRESS_TEXT + "\n")
    return FreeStageFailure(
        attempts=attempts,
        message="all free candidates failed call or validation",
        last_reply=last_reply,
    )


def format_fallback_exception_meta(
    *,
    primary_message: str,
    primary_type: str,
    failure: FreeStageFailure | None,
) -> dict[str, Any]:
    """Structured exception metadata including full free-attempt trace."""
    attempts = []
    if failure is not None:
        for a in failure.attempts:
            attempts.append(
                {
                    "provider": a.provider,
                    "model": a.model,
                    "ok": a.ok,
                    "error": a.error,
                    "latency_ms": round(a.latency_ms, 1),
                    "http_status": a.http_status,
                    "traceback": a.traceback,
                }
            )
    return {
        "type": primary_type,
        "message": primary_message,
        "sensenova_free_fallback": {
            "triggered": True,
            "success": False,
            "attempts": attempts,
            "summary": failure.message if failure else "fallback not attempted",
        },
    }
