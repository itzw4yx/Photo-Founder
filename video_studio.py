from __future__ import annotations

import os
import re
import subprocess
import tempfile
from pathlib import Path
from typing import Callable

from PIL import Image, ImageEnhance
from PySide6.QtCore import Qt, QUrl, Signal, QTimer
from PySide6.QtGui import QColor, QImage, QPainter, QPixmap
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QSlider, QSplitter,
    QScrollArea, QFormLayout, QComboBox, QDoubleSpinBox, QCheckBox, QFileDialog,
)
from PySide6.QtMultimedia import QMediaPlayer, QAudioOutput, QVideoSink

from workers import Task, TaskPool, tagged

Report = Callable[[float, str], None]


def prepare_video(source: str, remote: bool, directory: str, report: Report) -> tuple[str, float]:
    path = source
    directory = tempfile.mkdtemp(prefix="session_", dir=directory)
    if remote:
        report(0, "Downloading video")
        if source.split("?")[0].lower().endswith(".gif"):
            import requests
            path = str(Path(directory)/"source.gif")
            with requests.get(source, stream=True, timeout=20) as response:
                response.raise_for_status()
                with open(path, "wb") as stream:
                    total = int(response.headers.get("content-length") or 1)
                    for chunk in response.iter_content(65536):
                        stream.write(chunk)
                        report(min(.95, stream.tell()/total), "Downloading animation")
        else:
            import yt_dlp
            def progress(info: dict) -> None:
                total = info.get("total_bytes") or info.get("total_bytes_estimate") or 1
                report(min(.95, info.get("downloaded_bytes", 0)/total), "Downloading video")
            options = {"format": "best[ext=mp4]/best", "outtmpl": str(Path(directory)/"source.%(ext)s"),
                       "quiet": True, "no_warnings": True, "progress_hooks": [progress]}
            with yt_dlp.YoutubeDL(options) as downloader:
                info = downloader.extract_info(source, download=True)
                path = downloader.prepare_filename(info)
    if Path(path).suffix.lower() == ".gif":
        import imageio_ffmpeg
        output = str(Path(directory)/"animation.mp4")
        report(.5, "Preparing animation")
        subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-y", "-ignore_loop", "1", "-i", path,
                        "-vf", "pad=ceil(iw/2)*2:ceil(ih/2)*2", "-an", "-c:v", "libx264",
                        "-pix_fmt", "yuv420p", output], check=True, capture_output=True)
        path = output
    import cv2
    cap = cv2.VideoCapture(path)
    try:
        fps = cap.get(cv2.CAP_PROP_FPS) or 25.0
    finally:
        cap.release()
    report(1, "Video ready")
    return path, fps


def tempo_filters(speed: float) -> str:
    parts = []
    while speed < .5:
        parts.append("atempo=0.5")
        speed /= .5
    while speed > 2:
        parts.append("atempo=2")
        speed /= 2
    parts.append(f"atempo={speed}")
    return ",".join(parts)


def export_video(source: str, output: str, settings: dict, report: Report) -> str:
    import imageio_ffmpeg
    ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    start, end = settings["start"], settings["end"]
    speed = settings["speed"]
    duration = (end-start)/speed
    if duration <= 0:
        raise ValueError("End must be after start")
    filters = [f"setpts={1/speed}*PTS",
               f"eq=brightness={settings['brightness']}:contrast={settings['contrast']}:saturation={settings['saturation']}"]
    rotation = settings["rotation"]
    filters += {0: [], 90: ["transpose=1"], 180: ["hflip", "vflip"], 270: ["transpose=2"]}[rotation]
    if settings["flip_h"]:
        filters.append("hflip")
    if settings["flip_v"]:
        filters.append("vflip")
    aspect = settings["aspect"]
    if aspect != "Original":
        a, b = map(int, aspect.split(":"))
        filters.append(f"crop='min(iw,ih*{a}/{b})':'min(ih,iw*{b}/{a})'")
    height = settings["height"]
    if height:
        filters.append(f"scale=-2:{height}")
    filters.append("pad=ceil(iw/2)*2:ceil(ih/2)*2")
    args = [ffmpeg, "-y", "-ss", str(start), "-t", str(end-start), "-i", source]
    music = settings["music"]
    probe = subprocess.run([ffmpeg, "-i", source], capture_output=True, text=True, errors="replace")
    has_audio = bool(re.search(r"Stream[^\n]*Audio:", probe.stderr))
    if music and not settings["mute"]:
        args += ["-stream_loop", "-1", "-i", music]
    gif = output.lower().endswith(".gif")
    if gif:
        graph = f"[0:v]{','.join(filters)},fps=15,split[a][b];[a]palettegen[p];[b][p]paletteuse[v]"
        args += ["-filter_complex", graph, "-map", "[v]", "-an", "-loop", "0"]
    else:
        args += ["-vf", ",".join(filters), "-map", "0:v:0"]
        volume = settings["volume"]/100
        audio = f"{tempo_filters(speed)},volume={volume}"
        if settings["mute"]:
            args += ["-an"]
        elif music and has_audio:
            graph = f"[0:a]{audio}[original];[1:a]volume={settings['music_volume']/100}[music];[original][music]amix=inputs=2:duration=first[a]"
            args += ["-filter_complex", graph, "-map", "[a]"]
        elif music:
            args += ["-map", "1:a:0", "-af", f"volume={settings['music_volume']/100}"]
        elif has_audio:
            args += ["-map", "0:a:0", "-af", audio]
        else:
            args += ["-an"]
        args += ["-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", str(settings["crf"]),
                 "-c:a", "aac", "-movflags", "+faststart"]
    args += ["-t", str(duration), "-progress", "pipe:1", "-nostats", output]
    with tempfile.TemporaryFile(mode="w+b") as errors:
        process = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=errors, text=True)
        try:
            for line in process.stdout:
                if line.startswith("out_time_us="):
                    try:
                        seconds = int(line.partition("=")[2]) / 1_000_000
                        report(min(.99, seconds/duration), "Rendering video")
                    except ValueError:
                        continue
            code = process.wait()
            if code:
                errors.seek(0)
                raise RuntimeError(errors.read().decode(errors="replace")[-1200:])
        finally:
            if process.poll() is None:
                process.kill()
                process.wait()
            process.stdout.close()
    report(1, "Export complete")
    return output


class RangeSlider(QWidget):
    changed = Signal(float, float)

    def __init__(self) -> None:
        super().__init__()
        self.low, self.high = 0.0, 1.0
        self.handle = None
        self.setMinimumHeight(28)

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        width = max(1, self.width()-16)
        y = self.height()/2
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor("#343434"))
        painter.drawRoundedRect(8, int(y-3), width, 6, 3, 3)
        left, right = 8+self.low*width, 8+self.high*width
        painter.setBrush(QColor("#3B82F6"))
        painter.drawRoundedRect(int(left), int(y-3), max(1, int(right-left)), 6, 3, 3)
        for x in (left, right):
            painter.drawEllipse(int(x-6), int(y-8), 12, 16)

    def mousePressEvent(self, event) -> None:
        value = (event.position().x()-8)/max(1, self.width()-16)
        self.handle = "low" if abs(value-self.low) < abs(value-self.high) else "high"
        self.move_handle(value)

    def mouseMoveEvent(self, event) -> None:
        if self.handle:
            self.move_handle((event.position().x()-8)/max(1, self.width()-16))

    def mouseReleaseEvent(self, event) -> None:
        self.handle = None

    def move_handle(self, value: float) -> None:
        if self.handle == "low":
            self.low = max(0, min(self.high-.001, value))
        else:
            self.high = min(1, max(self.low+.001, value))
        self.changed.emit(self.low, self.high)
        self.update()


class VideoStudio(QWidget):
    def __init__(self, tasks: TaskPool) -> None:
        super().__init__()
        self.tasks = tasks
        self.source = ""
        self.fps = 25.0
        self.duration = 0
        self.token = 0
        self.render_task = None
        self.last_frame = QImage()
        self.preview_timer = QTimer(self)
        self.preview_timer.setSingleShot(True)
        self.preview_timer.setInterval(60)
        self.preview_timer.timeout.connect(self.refresh_frame)
        self.temp = tempfile.TemporaryDirectory(prefix="photo_founder_", ignore_cleanup_errors=True)
        self.player = QMediaPlayer(self)
        self.audio = QAudioOutput(self)
        self.sink = QVideoSink(self)
        self.player.setAudioOutput(self.audio)
        self.player.setVideoOutput(self.sink)
        self.sink.videoFrameChanged.connect(self.frame_changed)
        self.player.durationChanged.connect(self.duration_changed)
        self.player.positionChanged.connect(self.position_changed)
        self.player.errorOccurred.connect(lambda _, msg: self.status.setText(msg))
        root = QVBoxLayout(self)
        bar = QHBoxLayout()
        for label, fn in (("Open video", self.open_file), ("Play / Pause", self.toggle),
                          ("◀ Frame", lambda: self.step(-1)), ("Frame ▶", lambda: self.step(1)),
                          ("Export", self.export), ("Cancel render", self.cancel_render)):
            button = QPushButton(label)
            button.clicked.connect(fn)
            bar.addWidget(button)
        root.addLayout(bar)
        split = QSplitter()
        preview = QWidget()
        layout = QVBoxLayout(preview)
        self.canvas = QLabel("Open a video to begin")
        self.canvas.setAlignment(Qt.AlignCenter)
        self.canvas.setMinimumSize(160, 100)
        self.canvas.setStyleSheet("background: #121212;")
        layout.addWidget(self.canvas, 1)
        self.seek = QSlider(Qt.Horizontal)
        self.seek.sliderMoved.connect(self.player.setPosition)
        layout.addWidget(self.seek)
        self.time_label = QLabel("00:00:00.00")
        layout.addWidget(self.time_label)
        self.range = RangeSlider()
        self.range.changed.connect(self.range_changed)
        layout.addWidget(self.range)
        self.trim_start = self.number(0, 0, 0, .1)
        self.trim_end = self.number(0, 0, 0, .1)
        trim = QFormLayout()
        trim.addRow("In (s)", self.trim_start)
        trim.addRow("Out (s)", self.trim_end)
        layout.addLayout(trim)
        self.trim_start.valueChanged.connect(self.trim_changed)
        self.trim_end.valueChanged.connect(self.trim_changed)
        split.addWidget(preview)
        panel = QWidget()
        form = QFormLayout(panel)
        self.brightness = self.number(-1, 1, 0, .05)
        self.contrast = self.number(0, 2, 1, .05)
        self.saturation = self.number(0, 3, 1, .05)
        self.speed = QComboBox()
        self.speed.addItems(["0.25", "0.5", "1", "1.5", "2", "4"])
        self.speed.setCurrentText("1")
        self.speed.currentTextChanged.connect(lambda text: self.player.setPlaybackRate(float(text)))
        self.rotation = QComboBox()
        self.rotation.addItems(["0", "90", "180", "270"])
        self.aspect = QComboBox()
        self.aspect.addItems(["Original", "16:9", "9:16", "1:1"])
        self.height = QComboBox()
        self.height.addItems(["Original", "1080", "720", "480"])
        self.flip_h, self.flip_v = QCheckBox(), QCheckBox()
        self.mute = QCheckBox()
        self.volume = self.number(0, 200, 100, 5)
        self.music_volume = self.number(0, 200, 100, 5)
        self.music = ""
        music_button = QPushButton("Choose audio")
        music_button.clicked.connect(self.choose_music)
        clear_music = QPushButton("Clear audio")
        clear_music.clicked.connect(self.clear_music)
        self.music_label = QLabel("None")
        self.quality = QComboBox()
        self.quality.addItems(["High", "Medium", "Low"])
        for field in (self.brightness, self.contrast, self.saturation):
            field.valueChanged.connect(lambda _: self.preview_timer.start())
        for field in (self.rotation, self.aspect):
            field.currentIndexChanged.connect(lambda _: self.preview_timer.start())
        for field in (self.flip_h, self.flip_v):
            field.toggled.connect(lambda _: self.preview_timer.start())
        self.volume.valueChanged.connect(lambda value: self.audio.setVolume(min(1.0, value/100)))
        self.mute.toggled.connect(self.audio.setMuted)
        for label, control in (("Brightness", self.brightness), ("Contrast", self.contrast),
                               ("Saturation", self.saturation), ("Speed", self.speed),
                               ("Rotation", self.rotation), ("Flip horizontal", self.flip_h),
                               ("Flip vertical", self.flip_v), ("Aspect", self.aspect),
                               ("Height", self.height), ("Mute", self.mute),
                               ("Volume %", self.volume), ("Music volume %", self.music_volume),
                               ("Background audio", music_button), ("Selected", self.music_label),
                               ("", clear_music), ("Quality", self.quality)):
            form.addRow(label, control)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(panel)
        split.addWidget(scroll)
        split.setStretchFactor(0, 4)
        split.setStretchFactor(1, 1)
        root.addWidget(split, 1)
        self.status = QLabel("Ready")
        root.addWidget(self.status)

    @staticmethod
    def number(low: float, high: float, value: float, step: float) -> QDoubleSpinBox:
        field = QDoubleSpinBox()
        field.setRange(low, high)
        field.setSingleStep(step)
        field.setValue(value)
        return field

    def open_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Open video", "", "Video (*.mp4 *.mov *.mkv *.webm *.avi *.gif)")
        if path:
            self.load(path)

    def load(self, source: str, remote: bool = False) -> None:
        self.token += 1
        task = Task(tagged, prepare_video, self.token, (source, remote, self.temp.name))
        task.signals.result.connect(self.loaded)
        self.tasks.start(task)

    def loaded(self, result: tuple) -> None:
        token, data = result
        if token != self.token:
            return
        self.source, self.fps = data
        self.player.setSource(QUrl.fromLocalFile(os.path.abspath(self.source)))
        self.status.setText("Video ready")

    def toggle(self) -> None:
        if self.player.playbackState() == QMediaPlayer.PlayingState:
            self.player.pause()
        elif self.source:
            self.player.play()

    def step(self, direction: int) -> None:
        self.player.pause()
        self.player.setPosition(max(0, min(self.duration, self.player.position()+round(direction*1000/self.fps))))

    def duration_changed(self, duration: int) -> None:
        self.duration = duration
        self.seek.setRange(0, duration)
        for field in (self.trim_start, self.trim_end):
            field.blockSignals(True)
            field.setRange(0, duration/1000)
        self.trim_start.setValue(0)
        self.trim_end.setValue(duration/1000)
        for field in (self.trim_start, self.trim_end):
            field.blockSignals(False)
        self.range.low, self.range.high = 0, 1
        self.range.update()

    def position_changed(self, position: int) -> None:
        if not self.seek.isSliderDown():
            self.seek.setValue(position)
        seconds = position//1000
        self.time_label.setText(f"{seconds//3600:02}:{seconds//60%60:02}:{seconds%60:02}.{position%1000//10:02}")

    def range_changed(self, low: float, high: float) -> None:
        for field, value in ((self.trim_start, low), (self.trim_end, high)):
            field.blockSignals(True)
            field.setValue(value*self.duration/1000)
            field.blockSignals(False)

    def trim_changed(self) -> None:
        if self.duration:
            self.range.low = min(1, self.trim_start.value()*1000/self.duration)
            self.range.high = min(1, self.trim_end.value()*1000/self.duration)
            self.range.update()

    def frame_changed(self, frame) -> None:
        image = frame.toImage()
        if image.isNull():
            return
        self.last_frame = image.copy()
        self.refresh_frame()

    def refresh_frame(self) -> None:
        image = self.last_frame
        if image.isNull():
            return
        image = image.scaled(1000, 800, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        from PIL.ImageQt import fromqimage, ImageQt
        import cv2
        import numpy as np
        pil = fromqimage(image).convert("RGB")
        yuv = cv2.cvtColor(np.asarray(pil), cv2.COLOR_RGB2YCrCb).astype(np.float32)
        yuv[..., 0] = (yuv[..., 0]-128)*self.contrast.value()+128+self.brightness.value()*255
        yuv[..., 1:] = (yuv[..., 1:]-128)*self.saturation.value()+128
        pil = Image.fromarray(cv2.cvtColor(np.clip(yuv, 0, 255).astype(np.uint8), cv2.COLOR_YCrCb2RGB))
        pil = pil.rotate(-int(self.rotation.currentText()), expand=True)
        if self.flip_h.isChecked():
            pil = pil.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
        if self.flip_v.isChecked():
            pil = pil.transpose(Image.Transpose.FLIP_TOP_BOTTOM)
        if self.aspect.currentText() != "Original":
            a, b = map(int, self.aspect.currentText().split(":"))
            w, h = pil.size
            cw, ch = min(w, round(h*a/b)), min(h, round(w*b/a))
            left, top = (w-cw)//2, (h-ch)//2
            pil = pil.crop((left, top, left+cw, top+ch))
        self.canvas.setPixmap(QPixmap.fromImage(ImageQt(pil)).scaled(
            self.canvas.size(), Qt.KeepAspectRatio, Qt.SmoothTransformation))

    def choose_music(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Background audio", "", "Audio (*.mp3 *.wav *.m4a *.ogg)")
        if path:
            self.music = path
            self.music_label.setText(Path(path).name)

    def clear_music(self) -> None:
        self.music = ""
        self.music_label.setText("None")

    def export(self) -> None:
        if not self.source:
            return
        path, _ = QFileDialog.getSaveFileName(self, "Export video", "video.mp4", "MP4 (*.mp4);;GIF (*.gif)")
        if not path:
            return
        if not path.lower().endswith((".mp4", ".gif")):
            path += ".mp4"
        if os.path.normcase(os.path.abspath(path)) == os.path.normcase(os.path.abspath(self.source)):
            self.status.setText("Choose a different output file")
            return
        settings = {"start": self.trim_start.value(), "end": self.trim_end.value(),
                    "speed": float(self.speed.currentText()), "brightness": self.brightness.value(),
                    "contrast": self.contrast.value(), "saturation": self.saturation.value(),
                    "rotation": int(self.rotation.currentText()), "flip_h": self.flip_h.isChecked(),
                    "flip_v": self.flip_v.isChecked(), "aspect": self.aspect.currentText(),
                    "height": 0 if self.height.currentText() == "Original" else int(self.height.currentText()),
                    "mute": self.mute.isChecked(), "volume": self.volume.value(), "music": self.music,
                    "music_volume": self.music_volume.value(), "crf": [18, 23, 28][self.quality.currentIndex()]}
        self.player.pause()
        self.render_task = Task(export_video, self.source, path, settings)
        self.tasks.start(self.render_task)

    def cancel_render(self) -> None:
        if self.render_task:
            self.render_task.cancel()
