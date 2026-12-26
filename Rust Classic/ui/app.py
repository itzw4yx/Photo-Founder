from __future__ import annotations

import sys

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QDialog, QVBoxLayout, QHBoxLayout, QLabel, QProgressBar, QMessageBox

import legacy_app as ui
from rust_bridge import install_backend
from web_ui import WebUXMixin
from photo_studio import PhotoStudio
from video_studio import VideoStudio
from workers import TaskPool


class StudioDialog(QDialog):
    def __init__(self, source: str, remote: bool, video: bool, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Video Studio" if video else "Photo Studio")
        self.resize(1050, 720)
        self.setStyleSheet("QDialog {background:#121215;color:#fafafa;} "
                           "QLabel {color:#e4e4e7;} "
                           "QPushButton {background:#18181b;color:#fafafa;border:1px solid #27272a;"
                           "border-radius:6px;padding:7px;} "
                           "QPushButton:hover {border-color:#38bdf8;} "
                           "QComboBox,QSpinBox,QDoubleSpinBox {background:#121215;color:#fafafa;"
                           "border:1px solid #27272a;padding:5px;border-radius:5px;}")
        self.tasks = TaskPool(self)
        layout = QVBoxLayout(self)
        self.studio = VideoStudio(self.tasks) if video else PhotoStudio(self.tasks)
        layout.addWidget(self.studio, 1)
        footer = QHBoxLayout()
        self.message = QLabel("Ready")
        footer.addWidget(self.message, 1)
        self.progress = QProgressBar()
        self.progress.hide()
        footer.addWidget(self.progress)
        cancel = ui.AnimatedButton("Cancel")
        cancel.clicked.connect(self.tasks.cancel_all)
        footer.addWidget(cancel)
        close = ui.AnimatedButton("Close")
        close.clicked.connect(self.close)
        footer.addWidget(close)
        layout.addLayout(footer)
        self.closing = False
        self.tasks.progress.connect(self.progress_changed)
        self.tasks.error.connect(self.error)
        self.tasks.idle.connect(self.idle)
        self.studio.load(source, remote)

    def progress_changed(self, fraction: float, message: str) -> None:
        self.progress.show()
        self.progress.setValue(round(fraction*100))
        self.message.setText(message)

    def error(self, message: str) -> None:
        QMessageBox.warning(self, "Studio", message)

    def idle(self) -> None:
        self.progress.hide()
        if self.closing:
            self.close()

    def reject(self) -> None:
        self.close()

    def closeEvent(self, event) -> None:
        if self.tasks.tasks:
            self.closing = True
            self.tasks.cancel_all()
            self.message.setText("Waiting for tasks to stop")
            event.ignore()
        else:
            if isinstance(self.studio, VideoStudio):
                self.studio.player.stop()
                self.studio.player.setSource(ui.QUrl())
            event.accept()


class FounderWindow(WebUXMixin, ui.MediaFinderApp):
    def __init__(self) -> None:
        super().__init__()
        self.top_brand = []
        for label in self.findChildren(QLabel):
            if label.text() == "Photo Founder":
                parent = label.parentWidget()
                layout = parent.layout() if parent else None
                if isinstance(layout, QHBoxLayout):
                    self.top_brand.append(label)
                    index = layout.indexOf(label)
                    if index > 0:
                        previous = layout.itemAt(index-1).widget()
                        if isinstance(previous, QLabel) and previous.pixmap() is not None:
                            self.top_brand.append(previous)
                    break
        self.stack.currentChanged.connect(self.update_brand_visibility)
        self.update_brand_visibility(self.stack.currentIndex())
        tools = self.editor_page.layout().itemAt(0).widget()
        advanced = ui.AnimatedButton("Advanced Photo Studio")
        advanced.clicked.connect(self.open_advanced_photo)
        tools.layout().insertWidget(1, advanced)

    def update_brand_visibility(self, page: int) -> None:
        for widget in self.top_brand:
            widget.setVisible(page != 0)

    def open_advanced_photo(self) -> None:
        if 0 <= self.current_edit_idx < len(self.editable_sources):
            source, remote = self.editable_sources[self.current_edit_idx]
            with self.modal_busy():
                StudioDialog(source, remote, False, self).exec()

    def open_video_editor(self, source: str, is_url: bool) -> None:
        with self.modal_busy():
            StudioDialog(source, is_url, True, self).exec()


def main() -> int:
    install_backend(ui)
    app = QApplication(sys.argv)
    app.setApplicationName("Photo Founder")
    app.setWindowIcon(ui.QIcon(ui.ICON_PATH))
    window = FounderWindow()
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())

