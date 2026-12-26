from __future__ import annotations

from io import BytesIO
from pathlib import Path

from PIL import Image, ImageOps
from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtWidgets import QListWidget, QListWidgetItem, QListView

from ai_engine import sample_media
from workers import Task, TaskPool, tagged


def local_previews(entries: list[tuple[int, str]], report) -> list[tuple[int, bytes]]:
    result = []
    for n, (index, path) in enumerate(entries):
        report(n/max(1, len(entries)), "Loading previews")
        try:
            _, _, frames = sample_media(Path(path))
            image = ImageOps.contain(frames[0], (180, 130))
            data = BytesIO()
            image.save(data, "JPEG", quality=80)
            result.append((index, data.getvalue()))
        except (OSError, ValueError):
            continue
    return result


class MediaGrid(QListWidget):
    selected_media = Signal(object)
    opened = Signal(object)

    def __init__(self, tasks: TaskPool) -> None:
        super().__init__()
        self.tasks = tasks
        self.entries = []
        self.pending = set()
        self.generation = 0
        self.setViewMode(QListView.IconMode)
        self.setResizeMode(QListView.Adjust)
        self.setMovement(QListView.Static)
        from PySide6.QtCore import QSize
        self.setIconSize(QSize(170, 120))
        self.setGridSize(QSize(195, 162))
        self.setUniformItemSizes(True)
        self.itemSelectionChanged.connect(self.selection_changed)
        self.itemDoubleClicked.connect(lambda item: self.opened.emit(item.data(Qt.UserRole)))
        self.verticalScrollBar().valueChanged.connect(lambda _: self.timer.start())
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setInterval(100)
        self.timer.timeout.connect(self.request_previews)

    def set_entries(self, entries: list[dict]) -> None:
        self.generation += 1
        self.clear()
        self.pending.clear()
        self.entries = entries
        for entry in entries:
            name = entry.get("title") or Path(entry["url"]).name or entry["url"]
            item = QListWidgetItem(self.fontMetrics().elidedText(name, Qt.ElideRight, 170))
            item.setData(Qt.UserRole, entry)
            item.setToolTip(entry["url"])
            preview = entry.get("preview")
            if preview:
                pix = QPixmap()
                if pix.loadFromData(preview):
                    item.setIcon(QIcon(pix))
            self.addItem(item)
        self.timer.start()

    def selection_changed(self) -> None:
        items = self.selectedItems()
        self.selected_media.emit(items[0].data(Qt.UserRole) if items else None)

    def request_previews(self) -> None:
        batch = []
        for index in range(self.count()):
            item = self.item(index)
            if index in self.pending or not item or not self.visualItemRect(item).intersects(self.viewport().rect()):
                continue
            entry = self.entries[index]
            if not entry.get("remote") and not entry.get("preview"):
                self.pending.add(index)
                batch.append((index, entry["url"]))
        if batch:
            generation = self.generation
            task = Task(tagged, local_previews, generation, (batch,))
            task.signals.result.connect(self.previews_ready)
            self.tasks.start(task)

    def previews_ready(self, result: tuple) -> None:
        generation, previews = result
        self.apply_previews(generation, previews)

    def apply_previews(self, generation: int, results: list) -> None:
        if generation != self.generation:
            return
        for index, data in results:
            item = self.item(index)
            pix = QPixmap()
            if item and pix.loadFromData(data):
                item.setIcon(QIcon(pix))
