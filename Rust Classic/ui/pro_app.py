from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout, QFormLayout,
    QLineEdit, QPushButton, QLabel, QComboBox, QSplitter, QScrollArea, QFileDialog,
    QTabWidget, QProgressBar, QMessageBox,
)

from ai_engine import AIEngine
from config import ASSETS
from photo_studio import PhotoStudio
from video_studio import VideoStudio
from ui_widgets import MediaGrid
from web_scraper import search_web, website_domain, matches, download_video
from workers import Task, TaskPool, tagged


class DiscoveryPage(QWidget):
    edit_requested = Signal(str, bool, str)

    def __init__(self, tasks: TaskPool, engine: AIEngine, web: bool) -> None:
        super().__init__()
        self.tasks, self.engine, self.web = tasks, engine, web
        self.current_task = None
        self.generation = 0
        self.searched = False
        self.cached_web = []
        root = QVBoxLayout(self)
        split = QSplitter()
        controls = QWidget()
        form = QVBoxLayout(controls)
        form.addWidget(QLabel("Web media search" if web else "Local AI discovery"))
        self.location = QLineEdit()
        self.location.setPlaceholderText("example.com" if web else "Choose a media folder")
        form.addWidget(QLabel("Website URL" if web else "Media folder"))
        form.addWidget(self.location)
        if not web:
            browse = QPushButton("Browse folder")
            browse.clicked.connect(self.browse)
            form.addWidget(browse)
            index = QPushButton("Index folder")
            index.setObjectName("primary")
            index.clicked.connect(self.index)
            form.addWidget(index)
        self.query = QLineEdit()
        self.query.setPlaceholderText("Describe the media")
        self.query.returnPressed.connect(self.search)
        form.addWidget(QLabel("Search"))
        form.addWidget(self.query)
        filters = QFormLayout()
        self.kind = QComboBox()
        self.kind.addItems(["All", "Photo", "GIF", "Video"])
        self.resolution = QComboBox()
        self.resolution.addItems(["Any resolution", "HD", "Full HD", "4K"])
        self.aspect = QComboBox()
        self.aspect.addItems(["Any", "Landscape", "Portrait", "Square"])
        filters.addRow("Media", self.kind)
        filters.addRow("Resolution", self.resolution)
        filters.addRow("Aspect", self.aspect)
        form.addLayout(filters)
        search = QPushButton("Search")
        search.setObjectName("primary")
        search.clicked.connect(self.search)
        form.addWidget(search)
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(self.cancel)
        form.addWidget(cancel)
        form.addStretch()
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(controls)
        split.addWidget(scroll)
        results = QWidget()
        layout = QVBoxLayout(results)
        self.grid = MediaGrid(tasks)
        layout.addWidget(self.grid, 1)
        self.message = QLabel("Enter a website URL to search." if web else "Index a folder to begin.")
        layout.addWidget(self.message)
        actions = QHBoxLayout()
        self.edit = QPushButton("Open in studio")
        self.edit.setEnabled(False)
        self.edit.clicked.connect(self.open_selected)
        actions.addWidget(self.edit)
        if web:
            self.download = QPushButton("Download video")
            self.download.setEnabled(False)
            self.download.clicked.connect(self.download_selected)
            actions.addWidget(self.download)
            self.grid.selected_media.connect(
                lambda entry: self.download.setEnabled(bool(entry and entry["kind"] == "video")))
        layout.addLayout(actions)
        self.grid.selected_media.connect(lambda entry: self.edit.setEnabled(bool(entry)))
        self.grid.opened.connect(self.open_entry)
        split.addWidget(results)
        split.setStretchFactor(0, 1)
        split.setStretchFactor(1, 4)
        root.addWidget(split)
        self.filter_timer = QTimer(self)
        self.filter_timer.setSingleShot(True)
        self.filter_timer.setInterval(250)
        self.filter_timer.timeout.connect(self.refresh_filters)
        for control in (self.kind, self.resolution, self.aspect):
            control.currentIndexChanged.connect(lambda _: self.filter_timer.start())

    def browse(self) -> None:
        path = QFileDialog.getExistingDirectory(self, "Select media folder")
        if path:
            self.location.setText(path)

    def cancel(self) -> None:
        self.generation += 1
        if self.current_task:
            self.current_task.cancel()
        self.message.setText("Cancellation requested")

    def start_task(self, function, args: tuple, callback) -> None:
        if self.current_task:
            self.current_task.cancel()
        self.generation += 1
        task = Task(tagged, function, self.generation, args)
        task.signals.result.connect(callback)
        self.current_task = self.tasks.start(task)

    def index(self) -> None:
        folder = self.location.text().strip()
        if not Path(folder).is_dir():
            self.message.setText("Select an existing folder.")
            return
        self.start_task(self.engine.index, (folder,), self.indexed)

    def indexed(self, result: tuple) -> None:
        token, stats = result
        if token == self.generation:
            self.message.setText(f"Indexed {stats['processed']} changed files, {stats['failed']} unreadable, {stats['total']} total.")

    def filters(self) -> tuple[str, int, str]:
        kind = self.kind.currentText().lower()
        pixels = [0, 1280*720, 1920*1080, 3840*2160][self.resolution.currentIndex()]
        return kind, pixels, self.aspect.currentText()

    def search(self) -> None:
        location, query = self.location.text().strip(), self.query.text().strip()
        kind, pixels, aspect = self.filters()
        if self.web:
            try:
                website_domain(location)
            except ValueError as exc:
                self.message.setText(str(exc))
                return
            self.start_task(search_web, (location, query, "all", 0, "Any"), self.web_results)
        else:
            if not Path(location).is_dir():
                self.message.setText("Select an existing folder.")
                return
            self.start_task(self.engine.search, (location, query, kind, pixels, aspect), self.local_results)
        self.searched = True
        self.message.setText("Searching…")

    def local_results(self, result: tuple) -> None:
        token, rows = result
        if token != self.generation:
            return
        entries = [{"url": r["path"], "kind": r["kind"], "width": r["width"],
                    "height": r["height"], "remote": False} for r in rows]
        self.display(entries)

    def web_results(self, result: tuple) -> None:
        token, rows = result
        if token == self.generation:
            self.cached_web = rows
            self.filter_web()

    def filter_web(self) -> None:
        kind, pixels, aspect = self.filters()
        rows = [r | {"remote": True} for r in self.cached_web
                if (kind == "all" or r["kind"] == kind) and matches(r["width"], r["height"], pixels, aspect)]
        self.display(rows)

    def refresh_filters(self) -> None:
        if self.searched:
            if self.web:
                self.filter_web()
            else:
                self.search()

    def display(self, entries: list[dict]) -> None:
        self.grid.set_entries(entries)
        self.message.setText(f"{len(entries)} results")

    def open_selected(self) -> None:
        items = self.grid.selectedItems()
        if items:
            self.open_entry(items[0].data(Qt.UserRole))

    def open_entry(self, entry: dict) -> None:
        self.edit_requested.emit(entry["url"], entry.get("remote", False), entry["kind"])

    def download_selected(self) -> None:
        items = self.grid.selectedItems()
        if not items:
            return
        entry = items[0].data(Qt.UserRole)
        if entry["kind"] != "video":
            return
        path, _ = QFileDialog.getSaveFileName(self, "Download video", "video.mp4", "MP4 (*.mp4)")
        if path:
            task = Task(download_video, entry["url"], path)
            task.signals.result.connect(lambda result: self.message.setText(f"Downloaded {result}"))
            self.tasks.start(task)


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("Photo Founder Pro")
        self.setWindowIcon(QIcon(str(ASSETS/"app.ico")))
        self.resize(1280, 800)
        self.tasks = TaskPool(self)
        self.engine = AIEngine()
        self.tabs = QTabWidget()
        self.local = DiscoveryPage(self.tasks, self.engine, False)
        self.web = DiscoveryPage(self.tasks, self.engine, True)
        self.photo = PhotoStudio(self.tasks)
        self.video = VideoStudio(self.tasks)
        for page, title in ((self.local, "Local AI"), (self.web, "Web Search"),
                            (self.photo, "Photo Studio"), (self.video, "Video Studio")):
            self.tabs.addTab(page, title)
        self.local.edit_requested.connect(self.open_studio)
        self.web.edit_requested.connect(self.open_studio)
        central = QWidget()
        layout = QVBoxLayout(central)
        header = QHBoxLayout()
        logo = QLabel()
        logo.setPixmap(QPixmap(str(ASSETS/"cover.png")).scaled(36, 36, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        header.addWidget(logo)
        header.addWidget(QLabel("Photo Founder Pro"))
        header.addStretch()
        layout.addLayout(header)
        layout.addWidget(self.tabs, 1)
        self.setCentralWidget(central)
        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        self.progress.hide()
        self.statusBar().addPermanentWidget(self.progress)
        self.tasks.progress.connect(self.on_progress)
        self.tasks.error.connect(self.on_error)
        self.tasks.idle.connect(self.on_idle)
        self.closing = False
        self.statusBar().showMessage("Photo Founder Pro")

    def open_studio(self, source: str, remote: bool, kind: str) -> None:
        if kind in ("video", "gif"):
            self.tabs.setCurrentWidget(self.video)
            self.video.load(source, remote)
        else:
            self.tabs.setCurrentWidget(self.photo)
            self.photo.load(source, remote)

    def on_progress(self, fraction: float, message: str) -> None:
        self.progress.show()
        self.progress.setValue(round(fraction*100))
        self.statusBar().showMessage(message)

    def on_error(self, message: str) -> None:
        self.statusBar().showMessage(f"Error: {message}", 15000)
        QMessageBox.warning(self, "Photo Founder Pro", message)

    def on_idle(self) -> None:
        self.progress.hide()
        if self.closing:
            self.close()

    def closeEvent(self, event) -> None:
        if self.tasks.tasks:
            self.closing = True
            self.tasks.cancel_all()
            self.statusBar().showMessage("Waiting for background tasks to stop…")
            event.ignore()
        else:
            self.video.player.stop()
            event.accept()


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName("Photo Founder Pro")
    app.setWindowIcon(QIcon(str(ASSETS/"app.ico")))
    app.setStyleSheet((Path(__file__).parent/"styles.qss").read_text(encoding="utf-8"))
    window = MainWindow()
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
