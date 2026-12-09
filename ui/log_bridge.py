"""Logging handler that forwards records to the Qt event loop."""
from __future__ import annotations

import logging

from PySide6.QtCore import QObject, Signal


class LogBridge(QObject, logging.Handler):
    """A logging.Handler that emits a Qt signal instead of touching widgets."""

    message = Signal(str, str)  # level name, formatted message

    def __init__(self) -> None:
        QObject.__init__(self)
        logging.Handler.__init__(self)
        self.setFormatter(
            logging.Formatter("%(asctime)s | %(levelname)s | %(message)s", "%H:%M:%S")
        )

    def emit(self, record: logging.LogRecord) -> None:  # noqa: D401 - logging API
        try:
            self.message.emit(record.levelname, self.format(record))
        except Exception:  # pragma: no cover - logging must never break the app
            self.handleError(record)
