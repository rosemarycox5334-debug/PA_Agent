"""Qt 线程生命周期管理：宁可留着，绝不删活线程。

背景：``QThread`` 的信号（``finished`` / 自定义的信号）在 ``run()`` 内部发射，
收到信号时 OS 线程往往还差最后几步。此时把唯一的 Python 引用清空，C++ 对象
立即析构，Qt 随即在 ``isRunning() == true`` 的状态下销毁线程 —— Windows 上会
以 ``0xC0000409``（STATUS_STACK_BUFFER_OVERRUN，abort/__fastfail 的出口码）
结束进程。

这里的做法：

* :func:`start_tracked` —— 启动前把线程登记进强引用注册表；
* :func:`finish_thread` —— 先等，确认停了才允许删除；
* :func:`prune_live` —— 只在线程真正结束后摘掉登记，不泄漏；
* :func:`park_thread` / :func:`drain_parked` / :func:`hard_exit` —— 退出兜底。
"""
from __future__ import annotations

import logging
import os
import sys
from typing import Any

logger = logging.getLogger(__name__)

#: 强引用注册表：线程在跑期间始终被持有，UI 侧丢引用也杀不掉它。
_LIVE: list[Any] = []

#: 退出时仍停不下来的线程（与 _LIVE 有重叠，单独记便于统计）。
_PARKED: list[Any] = []


def start_tracked(thread: Any, *, name: str = "", start_now: bool = True) -> Any:
    """登记并（可选）启动线程；返回线程本身，便于链式使用。"""
    if thread is None:
        return thread
    if name:
        try:
            thread.setObjectName(name)
        except (RuntimeError, AttributeError):
            pass
    if not _contains(_LIVE, thread):
        _LIVE.append(thread)
    if start_now:
        try:
            thread.start()
        except RuntimeError:
            _forget(_LIVE, thread)
    return thread


def finish_thread(thread: Any, *, timeout_ms: int = 1500, reason: str = "") -> bool:
    """等待线程结束；确认停止后才删除并摘掉登记，否则留着。

    Returns ``True`` when the thread is known to be stopped.
    """
    if thread is None:
        return True
    try:
        if not thread.isRunning():
            _forget(_LIVE, thread)
            try:
                thread.deleteLater()
            except RuntimeError:
                pass
            return True
    except RuntimeError:
        _forget(_LIVE, thread)
        return True

    try:
        thread.wait(timeout_ms)
    except (RuntimeError, TypeError):
        pass

    try:
        still_running = thread.isRunning()
    except RuntimeError:
        _forget(_LIVE, thread)
        return True

    if still_running:
        park_thread(thread)
        logger.info(
            "thread still running after %d ms%s; kept alive",
            timeout_ms,
            f" ({reason})" if reason else "",
        )
        return False

    _forget(_LIVE, thread)
    try:
        thread.deleteLater()
    except RuntimeError:
        pass
    return True


def prune_live() -> int:
    """把已经停下的线程摘出注册表，返回剩余数量。"""
    dead = []
    for thread in list(_LIVE):
        try:
            if not thread.isRunning():
                dead.append(thread)
        except RuntimeError:
            dead.append(thread)
    for thread in dead:
        _forget(_LIVE, thread)
    return len(_LIVE)


def park_thread(thread: Any) -> None:
    """把线程从 Qt 对象树里摘出来并留住引用。"""
    if thread is None:
        return
    try:
        thread.setParent(None)
    except (RuntimeError, AttributeError):
        pass
    if not _contains(_LIVE, thread):
        _LIVE.append(thread)
    if not _contains(_PARKED, thread):
        _PARKED.append(thread)


def reap_later(thread: Any, *, delay_ms: int = 200) -> None:
    """线程先停车，等它真结束再删并摘掉登记。"""
    if thread is None:
        return
    park_thread(thread)
    try:
        from PyQt6.QtCore import QTimer
    except ImportError:  # pragma: no cover - 非 GUI 环境
        return

    def _attempt() -> None:
        if _is_running(thread):
            QTimer.singleShot(delay_ms, _attempt)
            return
        try:
            thread.deleteLater()
        except RuntimeError:
            pass
        _forget(_LIVE, thread)
        _forget(_PARKED, thread)

    QTimer.singleShot(delay_ms, _attempt)


def stop_thread(thread: Any, *, timeout_ms: int = 1500, reason: str = "") -> bool:
    """兼容旧接口，等价于 :func:`finish_thread`。"""
    return finish_thread(thread, timeout_ms=timeout_ms, reason=reason)


def drain_parked(timeout_s: float = 4.0) -> int:
    """退出前给停着的线程宽限时间；返回仍未结束的线程数。"""
    pending = [t for t in _PARKED if _is_running(t)]
    if not pending:
        return 0
    logger.info("%d background thread(s) still running", len(pending))
    per_thread_ms = max(200, int(timeout_s * 1000 / len(pending)))
    for thread in pending:
        try:
            thread.wait(per_thread_ms)
        except (RuntimeError, TypeError):
            continue
    return sum(1 for t in pending if _is_running(t))


def hard_exit(code: int = 0) -> None:
    """绕开 Python 解释器收尾直接退出（收尾阶段正是最后的引爆点）。"""
    try:
        logger.info("hard exit with code %s", code)
        sys.stdout.flush()
        sys.stderr.flush()
    except Exception:  # noqa: BLE001
        pass
    os._exit(code)


# ── internals ────────────────────────────────────────────────────────────────
def _contains(bucket: list[Any], thread: Any) -> bool:
    return any(item is thread for item in bucket)


def _forget(bucket: list[Any], thread: Any) -> None:
    for index, item in enumerate(list(bucket)):
        if item is thread:
            try:
                bucket.remove(item)
            except ValueError:
                pass
            return


def _is_running(thread: Any) -> bool:
    try:
        return bool(thread.isRunning())
    except (RuntimeError, AttributeError):
        return False
