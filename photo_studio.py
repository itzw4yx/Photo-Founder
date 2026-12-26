from __future__ import annotations

from io import BytesIO
from pathlib import Path
from typing import Callable

import requests
from PIL import Image, ImageEnhance, ImageFilter, ImageOps
from PySide6.QtCore import Qt, QRect, QRectF, QTimer, Signal
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QSlider, QComboBox,
    QGraphicsView, QGraphicsScene, QRubberBand, QScrollArea, QFileDialog,
    QSpinBox, QColorDialog, QDoubleSpinBox, QSplitter,
)

from workers import Task, TaskPool, tagged

Report = Callable[[float, str], None]
DEFAULTS = {"Exposure": 0.0, "Brightness": 1.0, "Contrast": 1.0, "Saturation": 1.0,
            "Vibrance": 1.0, "Warmth": 0.0, "Sharpness": 1.0, "Blur": 0.0}
RANGES = {"Exposure": (-2, 2), "Brightness": (0.2, 2), "Contrast": (0.2, 2),
          "Saturation": (0, 2), "Vibrance": (0, 2), "Warmth": (-1, 1),
          "Sharpness": (0, 3), "Blur": (0, 8)}
PRESETS = {
    "Original": {},
    "B&W": {"Saturation": 0},
    "Cinematic": {"Contrast": 1.2, "Saturation": 0.8, "Warmth": -0.15},
    "Vintage": {"Contrast": 0.9, "Saturation": 0.75, "Warmth": 0.45},
    "High contrast": {"Contrast": 1.5, "Sharpness": 1.3},
    "Sepia": {"Saturation": 0.45, "Warmth": 0.8},
}


def load_image(source: str, remote: bool, report: Report) -> Image.Image:
    report(0, "Loading image")
    if remote:
        response = requests.get(source, timeout=20)
        response.raise_for_status()
        stream = BytesIO(response.content)
    else:
        stream = source
    with Image.open(stream) as image:
        return ImageOps.exif_transpose(image).convert("RGBA")


def render_image(source: Image.Image, operations: list, values: dict[str, float],
                 preview: bool, report: Report) -> Image.Image:
    report(0, "Rendering image")
    image = source.copy()
    if preview:
        image.thumbnail((1600, 1600))
    for action, value in operations:
        if action == "rotate":
            image = image.rotate(value, Image.Resampling.BICUBIC, expand=True)
        elif action == "flip":
            image = ImageOps.mirror(image) if value == "h" else ImageOps.flip(image)
        elif action == "crop":
            w, h = image.size
            x1, y1, x2, y2 = value
            image = image.crop((round(x1*w), round(y1*h), max(round(x1*w)+1, round(x2*w)),
                                max(round(y1*h)+1, round(y2*h))))
        elif action == "replace":
            image = value.copy()
            if preview:
                image.thumbnail((1600, 1600))
    alpha = image.getchannel("A")
    rgb = image.convert("RGB")
    rgb = ImageEnhance.Brightness(rgb).enhance(2 ** values["Exposure"] * values["Brightness"])
    rgb = ImageEnhance.Contrast(rgb).enhance(values["Contrast"])
    rgb = ImageEnhance.Color(rgb).enhance(values["Saturation"])
    if values["Vibrance"] != 1:
        import numpy as np
        hsv = np.array(rgb.convert("HSV"), dtype=np.float32)
        saturation = hsv[..., 1] / 255
        hsv[..., 1] = np.clip(hsv[..., 1] * (1 + (values["Vibrance"]-1)*(1-saturation)), 0, 255)
        rgb = Image.fromarray(hsv.astype("uint8"), "HSV").convert("RGB")
    warmth = values["Warmth"]
    if warmth:
        r, g, b = rgb.split()
        r = r.point(lambda x: max(0, min(255, x * (1 + warmth * .2))))
        b = b.point(lambda x: max(0, min(255, x * (1 - warmth * .2))))
        rgb = Image.merge("RGB", (r, g, b))
    rgb = ImageEnhance.Sharpness(rgb).enhance(values["Sharpness"])
    image = Image.merge("RGBA", (*rgb.split(), alpha))
    if values["Blur"]:
        image = image.filter(ImageFilter.GaussianBlur(values["Blur"]))
    report(1, "Image ready")
    return image


def remove_background(source: Image.Image, operations: list, values: dict, mode: str,
                      color: str, report: Report) -> Image.Image:
    from rembg import remove
    image = render_image(source, operations, values, False, report)
    report(.2, "Removing background")
    foreground = remove(image).convert("RGBA")
    if mode == "Color":
        background = Image.new("RGBA", image.size, color)
        foreground = Image.alpha_composite(background, foreground)
    elif mode == "Blur":
        background = image.filter(ImageFilter.GaussianBlur(max(10, min(image.size)/30)))
        foreground = Image.alpha_composite(background, foreground)
    report(1, "Background removed")
    return foreground


def upscale_image(source: Image.Image, operations: list, values: dict, factor: int,
                  report: Report) -> Image.Image:
    image = render_image(source.convert("RGBA"), operations, values, False, report)
    if max(image.size)*factor > 16384:
        raise ValueError("Upscaled image exceeds 16384 pixels")
    image = image.resize((image.width*factor, image.height*factor), Image.Resampling.LANCZOS)
    return image.filter(ImageFilter.UnsharpMask(radius=1.5, percent=120))


def export_image(source: Image.Image, operations: list, values: dict, path: str,
                 quality: int, width: int, report: Report) -> str:
    image = render_image(source, operations, values, False, report)
    if width and width != image.width:
        image = image.resize((width, max(1, round(image.height*width/image.width))), Image.Resampling.LANCZOS)
    ext = Path(path).suffix.lower()
    if ext in (".jpg", ".jpeg"):
        image = image.convert("RGB")
        image.save(path, "JPEG", quality=quality)
    elif ext == ".webp":
        image.save(path, "WEBP", quality=quality)
    else:
        image.save(path, "PNG")
    return path


class Canvas(QGraphicsView):
    cropped = Signal(object)

    def __init__(self) -> None:
        super().__init__()
        self.scene_data = QGraphicsScene(self)
        self.setScene(self.scene_data)
        self.item = self.scene_data.addPixmap(QPixmap())
        self.setTransformationAnchor(QGraphicsView.AnchorUnderMouse)
        self.setDragMode(QGraphicsView.ScrollHandDrag)
        self.fitting = True
        self.crop_mode = False
        self.rubber = QRubberBand(QRubberBand.Rectangle, self.viewport())
        self.origin = None

    def show_image(self, image: Image.Image) -> None:
        from PIL.ImageQt import ImageQt
        self.item.setPixmap(QPixmap.fromImage(ImageQt(image)))
        self.scene_data.setSceneRect(self.item.boundingRect())
        if self.fitting:
            self.fit_image()

    def fit_image(self) -> None:
        self.fitting = True
        if not self.item.boundingRect().isEmpty():
            self.fitInView(self.item, Qt.KeepAspectRatio)

    def actual_size(self) -> None:
        self.fitting = False
        self.resetTransform()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if self.fitting:
            self.fit_image()

    def wheelEvent(self, event) -> None:
        self.fitting = False
        factor = 1.2 if event.angleDelta().y() > 0 else 1/1.2
        if .03 < self.transform().m11()*factor < 32:
            self.scale(factor, factor)

    def set_crop(self, enabled: bool) -> None:
        self.crop_mode = enabled
        self.setDragMode(QGraphicsView.NoDrag if enabled else QGraphicsView.ScrollHandDrag)

    def mousePressEvent(self, event) -> None:
        if self.crop_mode and event.button() == Qt.LeftButton:
            self.origin = event.position().toPoint()
            self.rubber.setGeometry(QRect(self.origin, self.origin))
            self.rubber.show()
        else:
            super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self.origin is not None:
            self.rubber.setGeometry(QRect(self.origin, event.position().toPoint()).normalized())
        else:
            super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if self.origin is not None:
            rect = self.mapToScene(self.rubber.geometry()).boundingRect().intersected(self.item.boundingRect())
            bounds = self.item.boundingRect()
            self.rubber.hide()
            self.origin = None
            if rect.width() > 2 and rect.height() > 2 and not bounds.isEmpty():
                self.cropped.emit((rect.left()/bounds.width(), rect.top()/bounds.height(),
                                   rect.right()/bounds.width(), rect.bottom()/bounds.height()))
        else:
            super().mouseReleaseEvent(event)


class PhotoStudio(QWidget):
    def __init__(self, tasks: TaskPool) -> None:
        super().__init__()
        self.tasks = tasks
        self.source = None
        self.preview = None
        self.operations = []
        self.values = DEFAULTS.copy()
        self.history = []
        self.position = -1
        self.revision = 0
        self.load_revision = 0
        self.syncing = False
        self.actual = False
        root = QVBoxLayout(self)
        toolbar = QHBoxLayout()
        for label, action in (
            ("Open", self.open_file), ("Undo", self.undo), ("Redo", self.redo),
            ("Reset", self.reset), ("Fit", self.fit_view),
            ("1:1", self.actual_view), ("Export", self.export),
        ):
            button = QPushButton(label)
            button.clicked.connect(action)
            toolbar.addWidget(button)
        toolbar.addStretch()
        root.addLayout(toolbar)
        split = QSplitter()
        self.canvas = Canvas()
        self.canvas.cropped.connect(self.crop)
        split.addWidget(self.canvas)
        panel = QWidget()
        controls = QVBoxLayout(panel)
        controls.addWidget(QLabel("Photo adjustments"))
        self.before = QPushButton("Hold for original")
        self.before.pressed.connect(self.show_original)
        self.before.released.connect(self.show_preview)
        controls.addWidget(self.before)
        self.preset = QComboBox()
        self.preset.addItems(list(PRESETS))
        self.preset.activated.connect(self.apply_preset)
        controls.addWidget(QLabel("Preset"))
        controls.addWidget(self.preset)
        self.sliders = {}
        for name, (low, high) in RANGES.items():
            controls.addWidget(QLabel(name))
            slider = QSlider(Qt.Horizontal)
            slider.setRange(round(low*100), round(high*100))
            slider.setValue(round(DEFAULTS[name]*100))
            slider.valueChanged.connect(lambda value, n=name: self.adjust(n, value/100))
            slider.sliderReleased.connect(self.commit)
            controls.addWidget(slider)
            self.sliders[name] = slider
        row = QHBoxLayout()
        for label, action in (
            ("↶ 90°", lambda: self.transform("rotate", 90)),
            ("↷ 90°", lambda: self.transform("rotate", -90)),
            ("Flip H", lambda: self.transform("flip", "h")),
            ("Flip V", lambda: self.transform("flip", "v")),
        ):
            button = QPushButton(label)
            button.clicked.connect(action)
            row.addWidget(button)
        controls.addLayout(row)
        self.angle = QDoubleSpinBox()
        self.angle.setRange(-45, 45)
        self.angle.setSuffix("°")
        controls.addWidget(QLabel("Straighten"))
        controls.addWidget(self.angle)
        straighten = QPushButton("Apply angle")
        straighten.clicked.connect(lambda: self.transform("rotate", self.angle.value()))
        controls.addWidget(straighten)
        self.ratio = QComboBox()
        self.ratio.addItems(["Free crop", "1:1", "16:9", "9:16", "4:3"])
        controls.addWidget(self.ratio)
        crop = QPushButton("Select crop on image")
        crop.setCheckable(True)
        crop.toggled.connect(self.canvas.set_crop)
        self.crop_button = crop
        controls.addWidget(crop)
        self.bg_mode = QComboBox()
        self.bg_mode.addItems(["Transparent", "Color", "Blur"])
        controls.addWidget(self.bg_mode)
        self.bg_color = "#ffffff"
        color = QPushButton("Background color")
        color.clicked.connect(self.choose_color)
        controls.addWidget(color)
        remove = QPushButton("Remove background")
        remove.clicked.connect(self.remove_bg)
        controls.addWidget(remove)
        for factor in (2, 4):
            button = QPushButton(f"Upscale {factor}x")
            button.clicked.connect(lambda _, f=factor: self.upscale(f))
            controls.addWidget(button)
        controls.addStretch()
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(panel)
        split.addWidget(scroll)
        split.setStretchFactor(0, 4)
        split.setStretchFactor(1, 1)
        root.addWidget(split, 1)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setInterval(120)
        self.timer.timeout.connect(self.request_preview)

    def open_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Open photo", "", "Images (*.png *.jpg *.jpeg *.webp *.bmp *.tiff)")
        if path:
            self.load(path)

    def load(self, source: str, remote: bool = False) -> None:
        self.load_revision += 1
        task = Task(tagged, load_image, self.load_revision, (source, remote))
        task.signals.result.connect(self.loaded)
        self.tasks.start(task)

    def loaded(self, result: tuple) -> None:
        token, image = result
        if token != self.load_revision:
            return
        self.source = image
        self.history = []
        self.position = -1
        self.actual = False
        self.canvas.fitting = True
        self.reset()

    def fit_view(self) -> None:
        self.actual = False
        self.canvas.fitting = True
        self.request_preview()

    def actual_view(self) -> None:
        self.actual = True
        self.canvas.actual_size()
        self.request_preview()

    def reset(self) -> None:
        if self.source is None:
            return
        self.operations = []
        self.values = DEFAULTS.copy()
        self.sync_sliders()
        self.commit()
        self.request_preview()

    def sync_sliders(self) -> None:
        self.syncing = True
        for name, slider in self.sliders.items():
            slider.setValue(round(self.values[name]*100))
        self.syncing = False

    def adjust(self, name: str, value: float) -> None:
        if self.syncing or self.source is None:
            return
        self.values[name] = value
        self.revision += 1
        self.timer.start()
        if not self.sliders[name].isSliderDown():
            self.commit()

    def commit(self) -> None:
        self.history = self.history[:self.position+1]
        self.history.append((self.operations.copy(), self.values.copy()))
        self.position = len(self.history)-1

    def restore(self) -> None:
        ops, values = self.history[self.position]
        self.operations, self.values = ops.copy(), values.copy()
        self.sync_sliders()
        self.request_preview()

    def undo(self) -> None:
        if self.position > 0:
            self.position -= 1
            self.restore()

    def redo(self) -> None:
        if self.position+1 < len(self.history):
            self.position += 1
            self.restore()

    def transform(self, action: str, value) -> None:
        if self.source is not None:
            self.operations.append((action, value))
            self.commit()
            self.request_preview()

    def crop(self, rect: tuple[float, float, float, float]) -> None:
        self.crop_button.setChecked(False)
        ratio = self.ratio.currentText()
        x1, y1, x2, y2 = rect
        if ratio != "Free crop" and self.preview is not None:
            a, b = map(int, ratio.split(":"))
            width, height = self.preview.size
            target = a/b * height/width
            if (x2-x1)/(y2-y1) > target:
                x2 = x1 + (y2-y1)*target
            else:
                y2 = y1 + (x2-x1)/target
        self.transform("crop", (max(0, x1), max(0, y1), min(1, x2), min(1, y2)))

    def apply_preset(self, index: int) -> None:
        self.values = DEFAULTS | PRESETS[self.preset.itemText(index)]
        self.sync_sliders()
        self.commit()
        self.request_preview()

    def request_preview(self) -> None:
        if self.source is None:
            return
        self.revision += 1
        task = Task(tagged, render_image, self.revision,
                    (self.source, self.operations.copy(), self.values.copy(), not self.actual))
        task.signals.result.connect(self.preview_ready)
        self.tasks.start(task)

    def preview_ready(self, result: tuple) -> None:
        token, image = result
        if token == self.revision:
            self.preview = image
            self.canvas.show_image(image)

    def show_original(self) -> None:
        if self.source is not None:
            image = self.source.copy()
            if not self.actual:
                image.thumbnail((1600, 1600))
            self.canvas.show_image(image)

    def show_preview(self) -> None:
        if self.preview is not None:
            self.canvas.show_image(self.preview)

    def choose_color(self) -> None:
        color = QColorDialog.getColor(parent=self)
        if color.isValid():
            self.bg_color = color.name()

    def remove_bg(self) -> None:
        if self.source is None:
            return
        task = Task(tagged, remove_background, self.revision,
                    (self.source, self.operations.copy(), self.values.copy(),
                     self.bg_mode.currentText(), self.bg_color))
        task.signals.result.connect(self.replace_tagged)
        self.tasks.start(task)

    def upscale(self, factor: int) -> None:
        if self.source is None:
            return
        task = Task(tagged, upscale_image, self.revision,
                    (self.source, self.operations.copy(), self.values.copy(), factor))
        task.signals.result.connect(self.replace_tagged)
        self.tasks.start(task)

    def replace_tagged(self, result: tuple) -> None:
        token, image = result
        if token == self.revision:
            self.replace_image(image)

    def replace_image(self, image: Image.Image) -> None:
        self.operations = [("replace", image)]
        self.values = DEFAULTS.copy()
        self.sync_sliders()
        self.commit()
        self.request_preview()

    def export(self) -> None:
        if self.source is None:
            return
        path, selected = QFileDialog.getSaveFileName(
            self, "Export photo", "photo.png", "PNG (*.png);;JPEG (*.jpg);;WebP (*.webp)")
        if not path:
            return
        ext = {"PNG": ".png", "JPEG": ".jpg", "WebP": ".webp"}[selected.split()[0]]
        if Path(path).suffix.lower() not in (".png", ".jpg", ".jpeg", ".webp"):
            path += ext
        from PySide6.QtWidgets import QInputDialog
        quality, ok = QInputDialog.getInt(self, "Export", "Quality", 95, 1, 100)
        if not ok:
            return
        width, ok = QInputDialog.getInt(self, "Export", "Target width (0 = original)", 0, 0, 32768)
        if ok:
            self.tasks.start(Task(export_image, self.source, self.operations.copy(), self.values.copy(),
                                  path, quality, width))
