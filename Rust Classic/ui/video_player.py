"""Local-file playback for remote videos, with an explicit browser fallback."""
from __future__ import annotations

import tempfile
from pathlib import Path

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
from PySide6.QtMultimediaWidgets import QVideoWidget
from PySide6.QtWidgets import (QDialog, QHBoxLayout, QLabel, QProgressBar, QPushButton,
                               QSlider, QVBoxLayout)

from rust_bridge import player_core
from workers import Task, TaskPool


def prepare_playback(source, destination, report):
    report(0, "Oynatılabilir video hazırlanıyor…")
    return player_core.request({"op": "prepare_playback", "source": source,
                                "destination": destination}, report)


class VideoPlayer(QDialog):
    def __init__(self, source, remote, parent=None):
        super().__init__(parent)
        self.source, self.remote = source, remote
        self.edit_requested = False
        self.closing = False
        self.temp = tempfile.TemporaryDirectory(prefix="founder-player-", ignore_cleanup_errors=True)
        self.setWindowTitle("Video oynatıcı")
        self.resize(880, 610)
        self.setStyleSheet("""
            QDialog { background: #101013; color: #fafafa; }
            QLabel { color: #e4e4e7; }
            QPushButton { background:#18181b; color:#fafafa; border:1px solid #27272a;
                border-radius:6px; padding:8px; }
            QPushButton:hover { border-color:#38bdf8; }
        """)
        root = QVBoxLayout(self)
        self.video = QVideoWidget()
        self.video.setMinimumSize(320, 180)
        root.addWidget(self.video, 1)
        self.seek = QSlider(Qt.Horizontal)
        root.addWidget(self.seek)
        self.status = QLabel("Video hazırlanıyor…" if remote else Path(source).name)
        self.status.setWordWrap(True)
        root.addWidget(self.status)
        self.loading = QProgressBar()
        self.loading.setRange(0, 0)
        self.loading.setTextVisible(False)
        self.loading.setVisible(remote)
        root.addWidget(self.loading)
        row = QHBoxLayout()
        self.play = QPushButton("Oynat / Duraklat")
        self.play.setEnabled(False)
        row.addWidget(self.play)
        self.volume = QSlider(Qt.Horizontal)
        self.volume.setRange(0, 100)
        self.volume.setValue(70)
        self.volume.setMaximumWidth(110)
        row.addWidget(QLabel("Ses"))
        row.addWidget(self.volume)
        row.addStretch()
        if remote:
            browser = QPushButton("Tarayıcıda aç")
            browser.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(source)))
            row.addWidget(browser)
        edit = QPushButton("Düzenle")
        edit.clicked.connect(self.request_edit)
        row.addWidget(edit)
        close = QPushButton("Kapat")
        close.clicked.connect(self.close)
        row.addWidget(close)
        root.addLayout(row)
        self.player = QMediaPlayer(self)
        self.audio = QAudioOutput(self)
        self.audio.setVolume(.7)
        self.player.setAudioOutput(self.audio)
        self.player.setVideoOutput(self.video)
        self.volume.valueChanged.connect(lambda value: self.audio.setVolume(value / 100))
        self.play.clicked.connect(self.toggle)
        self.player.playbackStateChanged.connect(self.playback_state_changed)
        self.seek.sliderMoved.connect(self.player.setPosition)
        self.player.durationChanged.connect(self.seek.setMaximum)
        self.player.positionChanged.connect(self.position_changed)
        self.player.errorOccurred.connect(self.play_error)
        self.tasks = TaskPool(self)
        self.tasks.error.connect(self.load_error)
        self.tasks.idle.connect(self.idle)
        if remote:
            task = Task(prepare_playback, source, str(Path(self.temp.name) / "preview"))
            task.signals.result.connect(self.ready)
            self.tasks.start(task)
        else:
            self.ready(source)

    def ready(self, path):
        self.loading.hide()
        self.status.setText("Oynatmaya hazır")
        self.player.setSource(QUrl.fromLocalFile(str(Path(path).resolve())))
        self.play.setEnabled(True)
        self.player.play()

    def position_changed(self, value):
        if not self.seek.isSliderDown():
            self.seek.setValue(value)

    def toggle(self):
        if self.player.playbackState() == QMediaPlayer.PlayingState:
            self.player.pause()
        else:
            self.player.play()

    def playback_state_changed(self, state):
        self.play.setText("Duraklat" if state == QMediaPlayer.PlayingState else "Oynat")

    def play_error(self, _, message):
        self.loading.hide()
        self.status.setText(f"Video oynatılamadı: {message}. Çevrimiçi videolarda tarayıcı seçeneğini kullanabilirsiniz.")

    def load_error(self, message):
        self.loading.hide()
        self.status.setText(f"Video hazırlanamadı: {message}")

    def request_edit(self):
        self.edit_requested = True
        self.close()

    def idle(self):
        self.loading.hide()
        if self.closing:
            self.close()

    def reject(self):
        self.close()

    def closeEvent(self, event):
        if self.tasks.tasks:
            self.closing = True
            self.status.setText("Hazırlama durduruluyor…")
            self.tasks.cancel_all()
            event.ignore()
            return
        self.player.stop()
        self.player.setSource(QUrl())
        event.accept()
