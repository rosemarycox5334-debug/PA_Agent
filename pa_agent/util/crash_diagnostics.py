"""Fatal crash diagnostics: faulthandler + exception hooks + Qt message handler.

``__fastfail``/``abort`` 会绕过 SIGABRT，faulthandler 来不及写文件；Qt 的致命
消息默认只发到 stderr，控制台一关就散。这里把三条链路都接到 logs/crash.log。
"""
from __future__ import annotations

import datetime
import faulthandler
import logging
import signal
import sys
import threading
import traceback
from pathlib import Path

from pa_agent.config.paths import CRASH_LOG_PATH, LOG_FILE_PATH

logger = logging.getLogger(__name__)

_crash_file = None
_enabled = False
_hooks_installed = False


def enable_crash_diagnostics() -> None:
    """Write Python/native stack traces to logs/crash.log on fatal errors."""
    global _crash_file, _enabled  # noqa: PLW0603

    if _enabled:
        return

    CRASH_LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    _crash_file = open(CRASH_LOG_PATH, "a", encoding="utf-8")  # noqa: SIM115
    faulthandler.enable(file=_crash_file, all_threads=True)
    if hasattr(faulthandler, "register"):
        try:
            faulthandler.register(signal.SIGTERM, file=_crash_file, all_threads=True)
        except (AttributeError, OSError, ValueError):
            pass
    _enabled = True
    install_exception_hooks()
    install_qt_message_handler()
    logger.info("faulthandler enabled → %s", CRASH_LOG_PATH)


def install_exception_hooks() -> None:
    """未捕获异常（主线程与子线程）直接落到 crash.log。"""
    global _hooks_installed  # noqa: PLW0603
    if _hooks_installed:
        return

    def _write(kind: str, exc_type, exc_value, tb) -> None:
        _append_crash_block(
            f"uncaught-{kind}",
            "".join(traceback.format_exception(exc_type, exc_value, tb)),
        )

    def _excepthook(exc_type, exc_value, tb):  # noqa: ANN001
        _write("main", exc_type, exc_value, tb)
        sys.__excepthook__(exc_type, exc_value, tb)

    def _thread_hook(args) -> None:  # noqa: ANN001
        _write(
            f"thread:{getattr(args.thread, 'name', '?')}",
            args.exc_type,
            args.exc_value,
            args.exc_traceback,
        )

    sys.excepthook = _excepthook
    if hasattr(threading, "excepthook"):
        threading.excepthook = _thread_hook
    _hooks_installed = True


def install_qt_message_handler() -> None:
    """把 Qt 的致命/严重消息原文写进 crash.log（qFatal 会直接进程退出）。"""
    try:
        from PyQt6.QtCore import QtMsgType, qInstallMessageHandler
    except ImportError:  # pragma: no cover - 非 GUI 环境
        return

    interesting = {
        QtMsgType.QtFatalMsg,
        QtMsgType.QtCriticalMsg,
        QtMsgType.QtWarningMsg,
    }

    def _handler(mode, context, message) -> None:  # noqa: ANN001
        if mode not in interesting:
            return
        name = getattr(mode, "name", str(mode))
        _append_crash_block(f"qt-{name}", str(message))

    qInstallMessageHandler(_handler)


def _append_crash_block(tag: str, body: str) -> None:
    try:
        CRASH_LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        stamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with CRASH_LOG_PATH.open("a", encoding="utf-8") as fh:
            fh.write(f"\n===== {tag} @ {stamp} =====\n{body}\n")
            fh.flush()
    except Exception:  # noqa: BLE001 - 诊断本身不能再抛
        pass


def _log_file_handler_attached(root: logging.Logger) -> bool:
    """True when our RotatingFileHandler for pa_agent.log is on the root logger."""
    from logging.handlers import RotatingFileHandler

    expected = str(Path(LOG_FILE_PATH).resolve())
    for handler in root.handlers:
        if isinstance(handler, RotatingFileHandler):
            base = getattr(handler, "baseFilename", "")
            if str(Path(base).resolve()) == expected:
                return True
    return False


def log_startup_diagnostics() -> None:
    """Emit one INFO line confirming logging + crash dump paths (call after configure_logging)."""
    root = logging.getLogger()
    file_ok = _log_file_handler_attached(root)
    logger.info(
        "startup diagnostics: log_file=%s handler_attached=%s crash_file=%s faulthandler=%s",
        LOG_FILE_PATH,
        file_ok,
        CRASH_LOG_PATH,
        _enabled,
    )
    if not file_ok:
        logger.warning(
            "RotatingFileHandler for %s missing from root logger — file logging may be broken",
            LOG_FILE_PATH,
        )
