"""线程收尾工具：宁可留着，绝不删活线程。"""
from __future__ import annotations

import time

from PyQt6.QtCore import QObject, QThread

from pa_agent.util import qt_threads


class _SlowThread(QThread):
    """模拟一个还在阻塞请求里的线程。"""

    def run(self) -> None:  # pragma: no cover - 只是等待
        time.sleep(0.6)


def _drain_all() -> None:
    for thread in list(qt_threads._PARKED):
        try:
            thread.wait(3000)
        except (RuntimeError, TypeError):
            pass
    qt_threads._PARKED.clear()


def test_park_thread_detaches_parent_and_keeps_reference(qapp) -> None:
    parent = QObject()
    thread = _SlowThread(parent)
    qt_threads.park_thread(thread)

    assert thread.parent() is None
    assert thread in qt_threads._PARKED
    _drain_all()


def test_stop_thread_parks_running_thread_instead_of_deleting(qapp) -> None:
    thread = _SlowThread()
    thread.start()
    try:
        stopped = qt_threads.stop_thread(thread, timeout_ms=0)
        assert stopped is False
        assert thread in qt_threads._PARKED
    finally:
        thread.wait(3000)
        _drain_all()


def test_stop_thread_reports_stopped_thread(qapp) -> None:
    thread = _SlowThread()
    thread.start()
    thread.wait(3000)
    assert qt_threads.stop_thread(thread, timeout_ms=100) is True


def test_drain_parked_returns_zero_when_everything_finished(qapp) -> None:
    thread = _SlowThread()
    thread.start()
    thread.wait(3000)
    qt_threads.park_thread(thread)
    try:
        assert qt_threads.drain_parked(1.0) == 0
    finally:
        _drain_all()


def test_drain_parked_counts_still_running_thread(qapp) -> None:
    thread = _SlowThread()
    thread.start()
    qt_threads.park_thread(thread)
    try:
        assert qt_threads.drain_parked(0.0) == 1
    finally:
        thread.wait(3000)
        _drain_all()


def test_reap_later_removes_thread_from_park_list(qapp) -> None:
    thread = _SlowThread()
    thread.start()
    qt_threads.reap_later(thread, delay_ms=10)
    try:
        deadline = time.monotonic() + 5.0
        while thread in qt_threads._PARKED and time.monotonic() < deadline:
            qapp.processEvents()
            time.sleep(0.02)
        assert thread not in qt_threads._PARKED
    finally:
        thread.wait(3000)
        _drain_all()
