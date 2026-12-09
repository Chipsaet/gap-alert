"""Small background-task helper for non-blocking UI work."""
from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QObject, Signal

LOGGER = logging.getLogger(__name__)


class FunctionWorker(QObject):
    """Run a callable on a daemon thread and report its result via signals.

    A daemon thread (instead of QThread) means closing the application while a
    slow Telegram request is in flight cannot abort the process with a
    "QThread destroyed while running" crash.
    """

    succeeded = Signal(object)
    failed = Signal(str)
    finished = Signal()

    def __init__(self, function: Callable[[], Any], label: str = "task") -> None:
        super().__init__()
        self._function = function
        self._label = label
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        self._thread = threading.Thread(
            target=self._run, name=f"ui-task-{self._label}", daemon=True
        )
        self._thread.start()

    def _run(self) -> None:
        try:
            self._emit(self.succeeded, self._function())
        except Exception as exc:  # noqa: BLE001 - surfaced to UI instead of crashing
            LOGGER.error(
                "Background task failed: %s (%s)", self._label, type(exc).__name__
            )
            self._emit(self.failed, str(exc))
        finally:
            self._emit(self.finished)

    @staticmethod
    def _emit(signal, *args: object) -> None:
        """Ignore emissions after the owning widget was destroyed."""
        try:
            signal.emit(*args)
        except RuntimeError:
            pass

    def wait(self, timeout_ms: int) -> bool:
        """Join the worker thread for at most ``timeout_ms``."""
        if self._thread is None:
            return True
        self._thread.join(timeout_ms / 1000)
        return not self._thread.is_alive()
