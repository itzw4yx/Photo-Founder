"""One photo editor with an optional advanced panel."""
from PySide6.QtCore import Qt, Signal, QTimer
from PySide6.QtGui import QColor
from pathlib import Path
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QLabel, QFileDialog, QInputDialog,
                               QSlider, QComboBox, QDoubleSpinBox, QScrollArea)

import photo_studio
from photo_studio import PhotoStudio, Canvas, DEFAULTS, RANGES, PRESETS, load_image, export_image
from workers import Task, TaskPool, tagged
from legacy_app import AnimatedButton


class UnifiedPhotoEditor(PhotoStudio):
    back_clicked = Signal()
    nav_photo_requested = Signal(int)
    photo_ready = Signal()

    def __init__(self, parent=None):
        QWidget.__init__(self, parent)
        self.tasks = TaskPool(self)
        self.source = self.preview = None
        self.operations = []
        self.values = DEFAULTS.copy()
        self.history = []
        self.position = -1
        self.revision = self.load_revision = 0
        self.syncing = self.actual = False
        root = QHBoxLayout(self)
        root.setContentsMargins(16, 16, 16, 16)
        root.setSpacing(16)
        rail = QWidget()
        rail.setFixedWidth(305)
        rail.setStyleSheet("QWidget {background:#121215; color:#fafafa;} "
                           "QPushButton, QComboBox, QDoubleSpinBox {background:#18181b; "
                           "border:1px solid #27272a; border-radius:6px; padding:6px;}")
        side = QVBoxLayout(rail)
        nav = QHBoxLayout()
        back = AnimatedButton("← Geri")
        back.clicked.connect(self.back_clicked)
        nav.addWidget(back, 1)
        for label, delta in (("◀", -1), ("▶", 1)):
            button = AnimatedButton(label)
            button.setFixedWidth(36)
            button.clicked.connect(lambda _, d=delta: self.nav_photo_requested.emit(d))
            nav.addWidget(button)
        side.addLayout(nav)
        self.advanced = AnimatedButton("Gelişmiş ayarlar")
        self.advanced.setCheckable(True)
        side.addWidget(self.advanced)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setStyleSheet("QScrollArea {border: none;}")
        panel = QWidget()
        controls = QVBoxLayout(panel)
        controls.setContentsMargins(4, 4, 4, 4)
        controls.addWidget(QLabel("AI ve düzenleme araçları"))
        row = QHBoxLayout()
        self.undo_button = AnimatedButton("↶ Geri al")
        self.redo_button = AnimatedButton("↷ Yinele")
        self.undo_button.clicked.connect(self.undo)
        self.redo_button.clicked.connect(self.redo)
        row.addWidget(self.undo_button)
        row.addWidget(self.redo_button)
        controls.addLayout(row)
        self.remove_button = AnimatedButton("Arka planı kaldır", True)
        self.remove_button.clicked.connect(self.remove_bg)
        controls.addWidget(self.remove_button)
        row = QHBoxLayout()
        for factor in (2, 4):
            button = AnimatedButton(f"Büyüt {factor}×")
            button.clicked.connect(lambda _, f=factor: self.upscale(f))
            row.addWidget(button)
        controls.addLayout(row)
        self.sliders = {}
        self.extra_controls = QWidget()
        extra = QVBoxLayout(self.extra_controls)
        extra.setContentsMargins(0, 0, 0, 0)
        labels = {"Exposure":"Pozlama", "Brightness":"Parlaklık", "Contrast":"Kontrast",
                  "Saturation":"Doygunluk", "Vibrance":"Canlılık", "Warmth":"Sıcaklık",
                  "Sharpness":"Keskinlik", "Blur":"Bulanıklık"}
        self.preset = QComboBox()
        self.preset.addItems(["Orijinal", "Siyah beyaz", "Sinematik", "Vintage", "Yüksek kontrast", "Sepya"])
        self.preset.activated.connect(self.apply_preset)
        extra.addWidget(QLabel("Hazır görünüm"))
        extra.addWidget(self.preset)
        for name, (low, high) in RANGES.items():
            target = controls if name in ("Brightness", "Contrast") else extra
            target.addWidget(QLabel(labels[name]))
            slider = QSlider(Qt.Horizontal)
            slider.setRange(round(low*100), round(high*100))
            slider.setValue(round(DEFAULTS[name]*100))
            slider.valueChanged.connect(lambda value, n=name: self.adjust(n, value/100))
            slider.sliderReleased.connect(self.commit)
            target.addWidget(slider)
            self.sliders[name] = slider
        row = QHBoxLayout()
        for label, action, value in (("↺ 90°", "rotate", 90), ("↻ 90°", "rotate", -90)):
            button = AnimatedButton(label)
            button.clicked.connect(lambda _, a=action, v=value: self.transform(a, v))
            row.addWidget(button)
        bw = AnimatedButton("Siyah beyaz")
        bw.clicked.connect(self.black_white)
        row.addWidget(bw)
        controls.addLayout(row)
        controls.addWidget(self.extra_controls)
        for label, value in (("Yatay çevir", "h"), ("Dikey çevir", "v")):
            button = AnimatedButton(label)
            button.clicked.connect(lambda _, v=value: self.transform("flip", v))
            extra.addWidget(button)
        self.angle = QDoubleSpinBox()
        self.angle.setRange(-45, 45)
        self.angle.setSuffix("°")
        extra.addWidget(QLabel("Hizalama açısı"))
        extra.addWidget(self.angle)
        angle_button = AnimatedButton("Açıyı uygula")
        angle_button.clicked.connect(lambda: self.transform("rotate", self.angle.value()))
        extra.addWidget(angle_button)
        self.ratio = QComboBox()
        self.ratio.addItems(["Serbest kırpma", "1:1", "16:9", "9:16", "4:3"])
        extra.addWidget(QLabel("Kırpma oranı"))
        extra.addWidget(self.ratio)
        self.crop_button = AnimatedButton("Görüntüde kırp")
        self.crop_button.setCheckable(True)
        self.crop_button.toggled.connect(lambda on: self.canvas.set_crop(on))
        extra.addWidget(self.crop_button)
        self.bg_mode = QComboBox()
        for label, value in (("Saydam", "Transparent"), ("Renk", "Color"), ("Bulanıklık", "Blur")):
            self.bg_mode.addItem(label, value)
        extra.addWidget(QLabel("Arka plan türü"))
        extra.addWidget(self.bg_mode)
        self.bg_color = "#ffffff"
        color = AnimatedButton("Arka plan rengi")
        color.clicked.connect(self.choose_color)
        extra.addWidget(color)
        self.extra_controls.hide()
        self.advanced.toggled.connect(self.extra_controls.setVisible)
        reset = AnimatedButton("Orijinali yükle")
        reset.clicked.connect(self.reset)
        controls.addWidget(reset)
        controls.addStretch()
        scroll.setWidget(panel)
        self.controls_scroll = scroll
        side.addWidget(scroll, 1)
        self.status = QLabel("Hazır")
        side.addWidget(self.status)
        export = AnimatedButton("Fotoğrafı dışa aktar", True)
        export.clicked.connect(self.export)
        self.export_button = export
        side.addWidget(export)
        root.addWidget(rail)
        preview_panel = QWidget()
        preview_layout = QVBoxLayout(preview_panel)
        preview_layout.setContentsMargins(0, 0, 0, 0)
        preview_tools = QHBoxLayout()
        for label, action in (("Sığdır", self.fit_view), ("1:1", self.actual_view)):
            button = AnimatedButton(label)
            button.clicked.connect(action)
            preview_tools.addWidget(button)
        self.before = AnimatedButton("Basılı tut: orijinal")
        self.before.pressed.connect(self.show_original)
        self.before.released.connect(self.show_preview)
        preview_tools.addWidget(self.before)
        preview_tools.addStretch()
        preview_layout.addLayout(preview_tools)
        self.canvas = Canvas()
        self.canvas.setBackgroundBrush(QColor("#0c0c0f"))
        self.canvas.cropped.connect(self.crop)
        preview_layout.addWidget(self.canvas, 1)
        root.addWidget(preview_panel, 1)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setInterval(120)
        self.timer.timeout.connect(self.request_preview)
        self.task_labels = {}
        self._processing = False
        self.tasks.idle.connect(self.update_buttons)
        self.tasks.error.connect(self.status.setText)
        self.update_buttons()

    def update_buttons(self):
        self.undo_button.setEnabled(self.position > 0)
        self.redo_button.setEnabled(self.position+1 < len(self.history))

    def commit(self):
        super().commit()
        self.update_buttons()

    def restore(self):
        super().restore()
        self.update_buttons()

    def black_white(self):
        self.values["Saturation"] = 1.0 if self.values["Saturation"] == 0 else 0.0
        self.sync_sliders()
        self.commit()
        self.request_preview()

    def load_source(self, source, remote=False):
        self.load(source, remote)
        return True

    def loaded(self, result):
        if result[0] != self.load_revision:
            return
        super().loaded(result)
        self.photo_ready.emit()

    def apply_preset(self, index):
        self.values = DEFAULTS | list(PRESETS.values())[index]
        self.sync_sliders()
        self.commit()
        self.request_preview()

    def crop(self, rect):
        self.crop_button.setChecked(False)
        ratio = self.ratio.currentText()
        x1, y1, x2, y2 = rect
        if ratio != "Serbest kırpma" and self.preview is not None:
            a, b = map(int, ratio.split(":"))
            width, height = self.preview.size
            target = a/b * height/width
            if (x2-x1)/max(y2-y1, .000001) > target:
                x2 = x1 + (y2-y1)*target
            else:
                y2 = y1 + (x2-x1)/target
        self.transform("crop", (max(0, x1), max(0, y1), min(1, x2), min(1, y2)))

    def load(self, source, remote=False):
        self.load_revision += 1
        task = Task(tagged, load_image, self.load_revision, (source, remote))
        task.signals.result.connect(self.loaded)
        self.start_named(task, "Fotoğraf yükleniyor")

    def start_named(self, task, label):
        self.task_labels[task] = {"label": label, "fraction": None}
        task.signals.progress.connect(lambda f, m, t=task: self.task_progress(t, f, m))
        task.signals.finished.connect(lambda t=task: self.task_labels.pop(t, None))
        self.tasks.start(task)

    def task_progress(self, task, fraction, message):
        if task in self.task_labels:
            # Background removal has no reliable per-pixel progress from rembg.
            if self.task_labels[task]["label"] != "Arka plan kaldırılıyor":
                self.task_labels[task]["fraction"] = fraction if 0 < fraction < 1 else None

    def update_processing(self):
        busy = bool(self.task_labels)
        if busy == self._processing:
            return
        self._processing = busy
        self.controls_scroll.setEnabled(not busy)
        self.export_button.setEnabled(not busy)
        removing = any(v["label"] == "Arka plan kaldırılıyor" for v in self.task_labels.values())
        self.remove_button.set_liquid_progress(removing, .35, "Arka plan kaldırılıyor…")

    def export(self):
        if self.source is None or self.task_labels:
            return
        path, selected = QFileDialog.getSaveFileName(
            self, "Fotoğrafı dışa aktar", "photo.png", "PNG (*.png);;JPEG (*.jpg);;WebP (*.webp)")
        if not path:
            return
        if Path(path).suffix.lower() not in (".png", ".jpg", ".jpeg", ".webp"):
            path += {"PNG": ".png", "JPEG": ".jpg", "WebP": ".webp"}.get(selected.split()[0], ".png")
        quality, ok = QInputDialog.getInt(self, "Dışa aktar", "Kalite", 95, 1, 100)
        if not ok:
            return
        width, ok = QInputDialog.getInt(self, "Dışa aktar", "Genişlik (0 = orijinal)", 0, 0, 32768)
        if ok:
            self.start_named(Task(export_image, self.source, self.operations.copy(), self.values.copy(),
                                  path, quality, width), "Fotoğraf dışa aktarılıyor")

    def remove_bg(self):
        if self.source is None or self.task_labels:
            return
        task = Task(tagged, photo_studio.remove_background, self.revision,
                    (self.source, self.operations.copy(), self.values.copy(),
                     self.bg_mode.currentData(), self.bg_color))
        task.signals.result.connect(self.replace_tagged)
        self.start_named(task, "Arka plan kaldırılıyor")

    def upscale(self, factor):
        if self.source is None or self.task_labels:
            return
        task = Task(tagged, photo_studio.upscale_image, self.revision,
                    (self.source, self.operations.copy(), self.values.copy(), factor))
        task.signals.result.connect(self.replace_tagged)
        self.start_named(task, f"Fotoğraf büyütülüyor {factor}×")
