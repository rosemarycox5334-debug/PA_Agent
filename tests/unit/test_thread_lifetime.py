"""线程生命周期：登记后丢引用不销毁，结束后才允许删除。"""
from __future__ import annotations

import gc
import time

from PyQt6.QtCore import QThread

from pa_agent.util import qt_threads


class _SlowThread(QThread):
    def run(self) -> None:  # pragma: no cover - 只是等待
        time.sleep(0.5)


def _cleanup() -> None:
    for thread in list(qt_threads._LIVE):
        try:
            thread.wait(3000)
        except (RuntimeError, TypeError):
            pass
    qt_threads._LIVE.clear()
    qt_threads._PARKED.clear()


def test_start_tracked_registers_thread(qapp) -> None:
    thread = qt_threads.start_tracked(_SlowThread(), name="RegThread")
    try:
        assert thread.objectName() == "RegThread"
        assert any(t is thread for t in qt_threads._LIVE)
    finally:
        thread.wait(3000)
        _cleanup()


def test_register_keeps_thread_alive_after_reference_drop(qapp) -> None:
    """丢掉 UI 侧的引用并强制 GC，线程对象仍必须活着。"""
    qt_threads.start_tracked(_SlowThread(), name="Survivor")
    gc.collect()

    survivors = [t for t in qt_threads._LIVE if t.objectName() == "Survivor"]
    assert len(survivors) == 1
    # 对象仍可用（没被析构）
    assert survivors[0].isRunning() or not survivors[0].isFinished()
    survivors[0].wait(3000)
    _cleanup()


def test_finish_thread_keeps_running_thread(qapp) -> None:
    thread = qt_threads.start_tracked(_SlowThread(), name="Busy")
    try:
        stopped = qt_threads.finish_thread(thread, timeout_ms=0)
        assert stopped is False
        assert any(t is thread for t in qt_threads._PARKED)
    finally:
        thread.wait(3000)
        _cleanup()


def test_finish_thread_releases_finished_thread(qapp) -> None:
    thread = qt_threads.start_tracked(_SlowThread(), name="Done")
    thread.wait(3000)
    assert qt_threads.finish_thread(thread, timeout_ms=100) is True
    assert not any(t is thread for t in qt_threads._LIVE)
    _cleanup()


def test_prune_live_drops_finished_only(qapp) -> None:
    done = qt_threads.start_tracked(_SlowThread(), name="FinishedOne")
    done.wait(3000)
    busy = qt_threads.start_tracked(_SlowThread(), name="RunningOne")
    try:
        remaining = qt_threads.prune_live()
        assert remaining >= 1
        assert any(t is busy for t in qt_threads._LIVE)
        assert not any(t is done for t in qt_threads._LIVE)
    finally:
        busy.wait(3000)
        _cleanup()
