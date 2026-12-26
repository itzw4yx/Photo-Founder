import os
import sys
import tempfile
from pathlib import Path

from PySide6.QtCore import Qt, QUrl, QProcess
from PySide6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QComboBox,
    QDoubleSpinBox, QCheckBox, QFileDialog, QSlider,
)
from PySide6.QtMultimedia import QMediaPlayer, QAudioOutput
from PySide6.QtMultimediaWidgets import QVideoWidget


class VideoEditorDialog(QDialog):
    """Edit a local video or download a selected online video for editing."""

    def __init__(self, source, is_url=False, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Video Studio")
        self.resize(850, 680)
        self.source = source
        self.local_source = None
        self.temp = tempfile.TemporaryDirectory(prefix="photo_founder_video_", ignore_cleanup_errors=True)
        self.process = None
        self.job = None
        self.player = QMediaPlayer(self)
        self.audio = QAudioOutput(self)
        self.player.setAudioOutput(self.audio)
        layout = QVBoxLayout(self)
        self.video = QVideoWidget(self)
        self.video.setMinimumHeight(260)
        layout.addWidget(self.video, 1)
        self.player.setVideoOutput(self.video)
        playback = QHBoxLayout()
        self.play = QPushButton("Play / Pause")
        self.play.clicked.connect(self.toggle_play)
        playback.addWidget(self.play)
        self.seek = QSlider(Qt.Horizontal)
        self.seek.sliderMoved.connect(self.player.setPosition)
        playback.addWidget(self.seek, 1)
        layout.addLayout(playback)
        self.start = self.add_number(layout, "Start (seconds)", 0, 0, 0.1)
        self.end = self.add_number(layout, "End (seconds)", 0, 0, 0.1)
        self.brightness = self.add_number(layout, "Brightness", -1, 1, 0.05)
        self.contrast = self.add_number(layout, "Contrast", 0, 2, 0.05)
        self.contrast.setValue(1)
        options = QHBoxLayout()
        self.rotation = QComboBox()
        self.rotation.addItems(["No rotation", "90° clockwise", "180°", "90° counterclockwise"])
        options.addWidget(self.rotation)
        self.resolution = QComboBox()
        self.resolution.addItems(["Original size", "720p height", "1080p height"])
        options.addWidget(self.resolution)
        self.mute = QCheckBox("Remove audio")
        options.addWidget(self.mute)
        layout.addLayout(options)
        self.status = QLabel("Ready")
        layout.addWidget(self.status)
        actions = QHBoxLayout()
        self.export = QPushButton("Export MP4")
        self.export.clicked.connect(self.export_video)
        actions.addWidget(self.export)
        self.cancel = QPushButton("Cancel processing")
        self.cancel.clicked.connect(self.cancel_job)
        self.cancel.setEnabled(False)
        actions.addWidget(self.cancel)
        close = QPushButton("Close")
        close.clicked.connect(self.close)
        actions.addWidget(close)
        layout.addLayout(actions)
        self.player.durationChanged.connect(self.duration_changed)
        self.player.positionChanged.connect(self.position_changed)
        self.player.errorOccurred.connect(lambda _, message: self.status.setText(message))
        if is_url:
            if source.split("?")[0].lower().endswith(".gif"):
                self.start_process("download", sys.executable, [
                    "-c", "import urllib.request,sys; urllib.request.urlretrieve(sys.argv[1],sys.argv[2])",
                    source, str(Path(self.temp.name) / "source.gif")
                ])
            else:
                self.start_process("download", sys.executable, [
                    "-m", "yt_dlp", "-f", "best[ext=mp4]/best",
                    "-o", str(Path(self.temp.name) / "source.%(ext)s"), source
                ])
        else:
            self.open_local(source)

    @staticmethod
    def add_number(layout, title, minimum, maximum, step):
        row = QHBoxLayout()
        row.addWidget(QLabel(title))
        field = QDoubleSpinBox()
        field.setRange(minimum, maximum)
        field.setDecimals(2)
        field.setSingleStep(step)
        row.addWidget(field)
        layout.addLayout(row)
        return field

    def open_local(self, path):
        if Path(path).suffix.lower() == ".gif":
            try:
                import imageio_ffmpeg
                ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
                self.start_process("prepare", ffmpeg, [
                    "-y", "-ignore_loop", "1", "-i", path, "-vf",
                    "pad=ceil(iw/2)*2:ceil(ih/2)*2", "-an", "-c:v", "libx264",
                    "-pix_fmt", "yuv420p", str(Path(self.temp.name) / "preview.mp4")
                ])
            except Exception as exc:
                self.status.setText(f"Could not prepare GIF: {exc}")
            return
        self.local_source = os.path.abspath(path)
        self.player.setSource(QUrl.fromLocalFile(self.local_source))
        self.status.setText("Adjust settings and export to apply changes.")

    def duration_changed(self, duration):
        seconds = duration / 1000
        self.start.setMaximum(seconds)
        self.end.setMaximum(seconds)
        self.end.setValue(seconds)
        self.seek.setRange(0, duration)

    def position_changed(self, position):
        if not self.seek.isSliderDown():
            self.seek.setValue(position)

    def toggle_play(self):
        if self.player.playbackState() == QMediaPlayer.PlayingState:
            self.player.pause()
        else:
            self.player.play()

    def start_process(self, job, program, args):
        self.job = job
        self.process = QProcess(self)
        self.process.finished.connect(self.process_finished)
        self.process.errorOccurred.connect(self.process_error)
        self.process.readyReadStandardOutput.connect(self.process.readAllStandardOutput)
        self.process.readyReadStandardError.connect(self.process.readAllStandardError)
        self.export.setEnabled(False)
        self.cancel.setEnabled(True)
        self.status.setText({"download": "Downloading...", "prepare": "Preparing animation..."}.get(job, "Exporting..."))
        self.process.start(program, args)

    def process_error(self, error):
        if error == QProcess.FailedToStart:
            self.status.setText("Could not start the processing program.")
            self.export.setEnabled(bool(self.local_source))
            self.cancel.setEnabled(False)

    def process_finished(self, code, _status):
        self.cancel.setEnabled(False)
        if code != 0:
            self.status.setText("Processing failed or was cancelled.")
            self.export.setEnabled(bool(self.local_source))
            return
        if self.job == "download":
            files = [p for p in Path(self.temp.name).glob("source.*") if p.is_file()]
            if not files:
                self.status.setText("Downloaded video could not be found.")
                return
            self.open_local(str(files[0]))
        elif self.job == "prepare":
            self.open_local(str(Path(self.temp.name) / "preview.mp4"))
        else:
            self.status.setText("Export complete.")
        self.export.setEnabled(bool(self.local_source))

    def export_video(self):
        if not self.local_source:
            return
        start, end = self.start.value(), self.end.value()
        if end <= start:
            self.status.setText("End must be after start.")
            return
        try:
            import imageio_ffmpeg
            ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
        except Exception as exc:
            self.status.setText(f"FFmpeg unavailable: {exc}")
            return
        path, selected = QFileDialog.getSaveFileName(
            self, "Export video", "edited_video.mp4", "MP4 Video (*.mp4);;Animated GIF (*.gif)")
        if not path:
            return
        gif = path.lower().endswith(".gif") or "GIF" in selected
        if not path.lower().endswith(".gif" if gif else ".mp4"):
            path = str(Path(path).with_suffix(".gif" if gif else ".mp4"))
        if os.path.normcase(os.path.abspath(path)) == os.path.normcase(self.local_source):
            self.status.setText("Choose a different output file.")
            return
        filters = [[], ["transpose=1"], ["hflip", "vflip"], ["transpose=2"]][self.rotation.currentIndex()].copy()
        filters.append(f"eq=brightness={self.brightness.value()}:contrast={self.contrast.value()}")
        height = [None, 720, 1080][self.resolution.currentIndex()]
        if height:
            filters.append(f"scale=-2:{height}")
        filters.append("pad=ceil(iw/2)*2:ceil(ih/2)*2")
        args = ["-y", "-ss", str(start), "-i", self.local_source, "-t", str(end-start),
                "-vf", ",".join(filters)]
        if gif:
            args += ["-an", "-loop", "0", path]
        else:
            args += ["-c:v", "libx264", "-pix_fmt", "yuv420p"]
            args += ["-an"] if self.mute.isChecked() else ["-c:a", "aac"]
            args += ["-movflags", "+faststart", path]
        self.player.pause()
        self.start_process("export", ffmpeg, args)

    def cancel_job(self):
        if self.process and self.process.state() != QProcess.NotRunning:
            self.process.kill()

    def closeEvent(self, event):
        self.player.stop()
        self.player.setSource(QUrl())
        if self.process and self.process.state() != QProcess.NotRunning:
            self.process.kill()
            self.process.waitForFinished(3000)
        self.temp.cleanup()
        super().closeEvent(event)
