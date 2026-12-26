"""A guided video editor using the existing export pipeline."""
from __future__ import annotations

import time

from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QCheckBox, QComboBox, QHBoxLayout, QLabel, QPushButton, QScrollArea, QWidget

from video_studio import VideoStudio


class SimpleVideoStudio(VideoStudio):
    def __init__(self, tasks):
        super().__init__(tasks)
        self._last_frame_time = 0.0
        root = self.layout()
        toolbar = root.itemAt(0).layout()
        names = {"Open video": "Video aç", "Play / Pause": "Oynat / Duraklat",
                 "Export": "Dışa aktar", "Cancel render": "İptal"}
        for i in range(toolbar.count()):
            button = toolbar.itemAt(i).widget()
            if isinstance(button, QPushButton):
                text = button.text()
                if "Frame" in text:
                    button.hide()
                else:
                    button.setText(names.get(text, text))
        header = QWidget()
        row = QHBoxLayout(header)
        row.setContentsMargins(0, 0, 0, 4)
        row.addWidget(QLabel("Çıktı biçimi"))
        self.output_preset = QComboBox()
        self.output_preset.addItems(["Orijinal oran", "YouTube video · 16:9",
                                     "YouTube Shorts · 9:16", "Canlı kayıt · 16:9"])
        row.addWidget(self.output_preset)
        self.quick_mute = QCheckBox("Sesi kapat")
        self.quick_mute.setChecked(self.mute.isChecked())
        self.quick_mute.toggled.connect(self.mute.setChecked)
        self.mute.toggled.connect(self.quick_mute.setChecked)
        row.addWidget(self.quick_mute)
        row.addStretch()
        self.advanced = QPushButton("Gelişmiş ayarlar")
        self.advanced.setCheckable(True)
        row.addWidget(self.advanced)
        root.insertWidget(0, header)
        self.settings_panel = self.findChildren(QScrollArea)[0]
        self.settings_panel.hide()
        self.advanced.toggled.connect(self.settings_panel.setVisible)
        labels = {"Brightness": "Parlaklık", "Contrast": "Kontrast", "Saturation": "Doygunluk",
                  "Speed": "Hız", "Rotation": "Döndürme", "Flip horizontal": "Yatay çevir",
                  "Flip vertical": "Dikey çevir", "Aspect": "Görüntü oranı", "Height": "Çözünürlük",
                  "Mute": "Sesi kapat", "Volume %": "Ses seviyesi %",
                  "Music volume %": "Müzik seviyesi %", "Background audio": "Arka plan sesi",
                  "Selected": "Seçilen", "Quality": "Kalite"}
        for label in self.settings_panel.findChildren(QLabel):
            if label.text() in labels:
                label.setText(labels[label.text()])
        for button in self.settings_panel.findChildren(QPushButton):
            if button.text() == "Choose audio":
                button.setText("Ses dosyası seç")
            elif button.text() == "Clear audio":
                button.setText("Sesi kaldır")
        for i, label in enumerate(("Yüksek", "Orta", "Düşük")):
            self.quality.setItemText(i, label)
        self.output_preset.currentIndexChanged.connect(self.apply_preset)
        self.trim_start.setSuffix(" sn")
        self.trim_end.setSuffix(" sn")
        self.status.setText("1. Video açın · 2. Başlangıç ve bitişi seçin · 3. Dışa aktarın")
        for label in self.findChildren(QLabel):
            if label.text() == "In (s)":
                label.setText("Başlangıç")
            elif label.text() == "Out (s)":
                label.setText("Bitiş")

    def apply_preset(self, index):
        self.aspect.setCurrentText(("Original", "16:9", "9:16", "16:9")[index])
        self.height.setCurrentText("Original" if index == 0 else "1080")
        self.quality.setCurrentIndex(1)
        self.preview_timer.start()

    def frame_changed(self, frame):
        now = time.monotonic()
        if now - self._last_frame_time < 1 / 30:
            return
        self._last_frame_time = now
        super().frame_changed(frame)

    def refresh_frame(self):
        image = self.last_frame
        if image.isNull():
            return
        if (self.brightness.value() == 0 and self.contrast.value() == 1
                and self.saturation.value() == 1 and self.rotation.currentText() == "0"
                and not self.flip_h.isChecked() and not self.flip_v.isChecked()
                and self.aspect.currentText() == "Original"):
            self.canvas.setPixmap(QPixmap.fromImage(image).scaled(
                self.canvas.size(), Qt.KeepAspectRatio, Qt.SmoothTransformation))
        else:
            super().refresh_frame()
