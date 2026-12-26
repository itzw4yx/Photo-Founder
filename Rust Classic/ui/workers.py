from __future__ import annotations

from threading import Event
from typing import Any, Callable
from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal, Slot


class Cancelled(Exception):
    """Raised when a cooperative task is cancelled."""


def tagged(function: Callable, token: int, args: tuple, report: Callable) -> tuple:
    return token, function(*args, report)


class TaskSignals(QObject):
    progress = Signal(float, str)
    result = Signal(object)
    error = Signal(str)
    finished = Signal()


class Task(QRunnable):
    def __init__(self, function: Callable[..., Any], *args: Any) -> None:
        super().__init__()
        self.function = function
        self.args = args
        self.cancelled = Event()
        self.signals = TaskSignals()
        self.setAutoDelete(False)

    def cancel(self) -> None:
        self.cancelled.set()

    def report(self, fraction: float, message: str) -> None:
        if self.cancelled.is_set():
            raise Cancelled()
        self.signals.progress.emit(max(0.0, min(1.0, fraction)), message)

    @Slot()
    def run(self) -> None:
        try:
            result = self.function(*self.args, self.report)
            if not self.cancelled.is_set():
                self.signals.result.emit(result)
        except Cancelled:
            self.signals.progress.emit(0, "Cancelled")
        except Exception as exc:
            self.signals.error.emit(str(exc))
        finally:
            self.signals.finished.emit()


class TaskPool(QObject):
    error = Signal(str)
    progress = Signal(float, str)
    idle = Signal()

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.pool = QThreadPool(self)
        self.pool.setMaxThreadCount(4)
        self.tasks: set[Task] = set()

    def start(self, task: Task) -> Task:
        self.tasks.add(task)
        task.signals.error.connect(self.error)
        task.signals.progress.connect(self.progress)
        task.signals.finished.connect(lambda: self.finish(task))
        self.pool.start(task)
        return task

    def finish(self, task: Task) -> None:
        self.tasks.discard(task)
        if not self.tasks:
            self.idle.emit()

    def cancel_all(self) -> None:
        for task in tuple(self.tasks):
            task.cancel()
