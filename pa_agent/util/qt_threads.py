"""Qt 线程收尾工具：宁可留着，绝不删活线程。

窗口关闭时若仍有线程在跑（网络请求还没返回），直接 ``deleteLater`` 或让父对象
连带析构，会让 Qt 在 ``isRunning() == true`` 的状态下销毁 QThread —— 进程可能
直接以 ``0xC0000409``（STATUS_STACK_BUFFER_OVERRUN，abort/__fastfail 的出口码）
结束。这里的做法是：

* :func:`park_thread` —— 切断父子关系并强引用，对象活到进程结束；
* :func:`stop_thread` —— 先等，确认停了才允许删除；
* :func:`drain_parked` —— 退出前给停着的线程一次宽限；
* :func:`hard_exit` —— 仍有顽固线程时绕开解释器收尾。
"""
from __future__ import annotations

import logging
import os
import sys
from typing import Any

logger = logging.getLogger(__name__)

#: 线程「停车场」：强引用持有，避免 Python 引用归零导致 C++ 对象提前析构。
_PARKED: list[Any] = []


def park_thread(thread: Any) -> None:
    """把线程从 Qt 的对象树里摘出来并留住引用。"""
    if thread is None:
        return
    try:
        thread.setParent(None)
    except (RuntimeError, AttributeError):
        pass
    for existing in _PARKED:
        if existing is thread:
            return
    _PARKED.append(thread)


def stop_thread(thread: Any, *, timeout_ms: int = 1500, reason: str = "") -> bool:
    """等待线程结束；确认停止后才排入删除，否则停到车场。

    Returns ``True`` when the thread is known to be stopped.
    """
    if thread is None:
        return True
    try:
        if not thread.isRunning():
            try:
                thread.deleteLater()
            except RuntimeError:
                pass
            return True
    except RuntimeError:
        return True

    try:
        thread.wait(timeout_ms)
    except (RuntimeError, TypeError):
        pass

    try:
        still_running = thread.isRunning()
    except RuntimeError:
        return True

    if still_running:
        park_thread(thread)
        logger.info(
            "Thread still running at shutdown; parked%s",
            f" ({reason})" if reason else "",
        )
        return False

    try:
        thread.deleteLater()
    except RuntimeError:
        pass
    return True


def reap_later(thread: Any, *, delay_ms: int = 200) -> None:
    """线程先停车，等它真结束再删并移出停车场。"""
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
        try:
            _PARKED.remove(thread)
        except ValueError:
            pass

    QTimer.singleShot(delay_ms, _attempt)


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


def _is_running(thread: Any) -> bool:
    try:
        return bool(thread.isRunning())
    except (RuntimeError, AttributeError):
        return False
