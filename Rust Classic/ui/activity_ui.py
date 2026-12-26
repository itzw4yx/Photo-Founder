"""Background activity indicator and navigation while work is running."""
import math
import os
from pathlib import Path

from PySide6.QtCore import Qt, QTimer, QPointF, QRectF
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QMenu)

import legacy_app as ui
from simple_video import SimpleVideoStudio
from workers import TaskPool


class LiquidBubble(QPushButton):
    def __init__(self, parent):
        super().__init__(parent)
        self.setFixedSize(268, 46)
        self.setCursor(Qt.PointingHandCursor)
        self.fraction = None
        self.phase = 0.0
        self.timer = QTimer(self)
        self.timer.setInterval(32)
        self.timer.timeout.connect(self.tick)
        self.hide()

    def tick(self):
        self.phase += .12
        self.update()

    def display(self, text, fraction):
        self.setText(text)
        self.fraction = fraction
        if not self.timer.isActive():
            self.timer.start()
        self.show()
        self.raise_()
        self.update()

    def dismiss(self):
        self.timer.stop()
        self.hide()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        rect = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        clip = QPainterPath()
        clip.addRoundedRect(rect, 20, 20)
        p.setClipPath(clip)
        p.fillPath(clip, QColor("#151519"))
        f = self.fraction if self.fraction is not None else .40 + .12*math.sin(self.phase*.35)
        level = rect.bottom() - rect.height()*max(0, min(1, f))
        wave = QPainterPath(QPointF(0, rect.bottom()+2))
        wave.lineTo(0, level)
        for x in range(0, self.width()+5, 4):
            wave.lineTo(x, level + 2.8*math.sin(x*.045+self.phase))
        wave.lineTo(self.width()+2, rect.bottom()+2)
        wave.closeSubpath()
        gradient = QLinearGradient(0, level, 0, rect.bottom())
        gradient.setColorAt(0, QColor("#38bdf8"))
        gradient.setColorAt(1, QColor("#0369a1"))
        p.fillPath(wave, gradient)
        p.save()
        p.setClipPath(clip.intersected(wave))
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(255, 255, 255, 95))
        for i in range(9):
            x = 14 + ((i*43 + 11*math.sin(self.phase*.4+i)) % (self.width()-28))
            y = rect.bottom() - ((self.phase*7 + i*13) % int(rect.height()))
            r = 2 + i%3
            p.drawEllipse(QPointF(x, y), r, r)
        p.restore()
        p.setClipping(False)
        p.setPen(QPen(QColor("#38bdf8"), 1.2))
        p.setBrush(Qt.NoBrush)
        p.drawPath(clip)
        p.setPen(QColor("#ffffff"))
        font = self.font()
        font.setBold(True)
        font.setPixelSize(12)
        p.setFont(font)
        p.drawText(rect, Qt.AlignCenter, self.text())


class VideoPage(QWidget):
    back = None

    def __init__(self, parent=None):
        super().__init__(parent)
        self.source = None
        self.fraction = None
        self.message = ""
        self.tasks = TaskPool(self)
        root = QVBoxLayout(self)
        bar = QHBoxLayout()
        self.back_button = ui.AnimatedButton("← Geri")
        bar.addWidget(self.back_button)
        bar.addStretch()
        root.addLayout(bar)
        self.studio = SimpleVideoStudio(self.tasks)
        root.addWidget(self.studio, 1)
        self.tasks.progress.connect(self.progress)
        self.tasks.error.connect(lambda msg: self.studio.status.setText(msg))
        self.tasks.idle.connect(self.idle)

    def progress(self, fraction, message):
        self.fraction = fraction if 0 < fraction < 1 else None
        self.message = message

    def idle(self):
        self.fraction = None

    def load(self, source, remote):
        self.source = (source, remote)
        self.message = "Video yükleniyor"
        self.tasks.cancel_all() if self.tasks.tasks else None
        self.studio.player.stop()
        self.studio.source = ""
        self.studio.load(source, remote)


class ActivityUXMixin:
    def install_activity_ui(self):
        self._index_fraction = None
        self._photo_source = None
        self._photo_ready = False
        self.editor_page.photo_ready.connect(self.mark_photo_ready)
        self.video_page = VideoPage(self)
        self.video_page.back_button.clicked.connect(lambda: self.switch_page(1))
        self.stack.addWidget(self.video_page)
        self.activity_bubble = LiquidBubble(self.container)
        self.activity_bubble.clicked.connect(self.activity_menu)
        self.stack.currentChanged.connect(lambda _: self.refresh_busy())
        self.refresh_busy()

    def mark_photo_ready(self):
        self._photo_ready = True

    def activity_entries(self):
        entries = []
        for name, label in (("indexer", "Klasör indeksleniyor"),
                            ("offline_worker", "Yerel arama"),
                            ("online_worker", "Web araması"),
                            ("_image_worker", "Fotoğraf yükleniyor")):
            worker = getattr(self, name, None)
            if worker is not None and worker.isRunning():
                entries.append((label, self._index_fraction if name == "indexer" else None, name))
        editor = getattr(self, "editor_page", None)
        for info in list(getattr(editor, "task_labels", {}).values()):
            entries.append((info["label"], info["fraction"], "photo"))
        video = getattr(self, "video_page", None)
        if video and video.tasks.tasks:
            entries.append((video.message or "Video işleniyor", video.fraction, "video"))
        if getattr(self, "_modal_busy", 0):
            entries.append(("Video oynatıcı açık", None, "player"))
        return entries

    def active_work(self):
        return bool(self.activity_entries())

    def refresh_busy(self):
        entries = self.activity_entries()
        busy = bool(entries)
        button = getattr(self, "mode_button_top", None)
        if button:
            button.setEnabled(not busy)
            button.setToolTip("İşlem bitene kadar kullanılamaz" if busy else "Mode")
        self._busy_state = busy
        editor = getattr(self, "editor_page", None)
        if hasattr(editor, "update_processing"):
            editor.update_processing()
        video = getattr(self, "video_page", None)
        if video:
            video.studio.setEnabled(not bool(video.tasks.tasks))
        self.update_inline_activity(entries)
        bubble = getattr(self, "activity_bubble", None)
        if bubble:
            away = [entry for entry in entries if self.activity_is_away(entry[2])]
            if away:
                label, fraction, _ = away[0]
                suffix = f" · %{round(fraction*100)}" if fraction is not None else ""
                if len(away) > 1:
                    suffix += f" · +{len(away)-1}"
                bubble.display(label + suffix, fraction)
                self.position_bubble()
            else:
                bubble.dismiss()
        return busy

    def activity_is_away(self, kind):
        page = self.stack.currentIndex()
        if kind == "player":
            return False
        if kind == "photo":
            return page != 2
        if kind == "video":
            return page != 3
        if kind in ("indexer", "offline_worker"):
            return page != 1 or self.source_mode != "LOCAL"
        if kind == "online_worker":
            return page != 1 or self.source_mode != "ONLINE"
        if kind == "_image_worker":
            return page != 1
        return True

    def update_inline_activity(self, entries):
        button = getattr(self, "btn_search", None)
        if button is None:
            return
        visible = {kind: fraction for _, fraction, kind in entries
                   if not self.activity_is_away(kind)}
        if "offline_worker" in visible or "online_worker" in visible:
            state = "search"
            ratio, label, percent = .38, "Aranıyor…", False
        elif "indexer" in visible:
            state = "index"
            ratio, label, percent = visible["indexer"] or 0, "İndeksleniyor…", True
        else:
            state = None
        if state is None:
            if getattr(self, "_inline_state", None) is not None:
                button.set_liquid_progress(False)
            self._inline_state = None
            return
        self._inline_state = state
        button.set_liquid_progress(True, ratio, label, percent)

    def position_bubble(self):
        bubble = getattr(self, "activity_bubble", None)
        if bubble:
            bubble.move(max(8, self.container.width()-bubble.width()-18),
                        max(48, self.container.height()-bubble.height()-16))
            bubble.raise_()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.position_bubble()

    def activity_menu(self):
        menu = QMenu(self)
        menu.setAttribute(Qt.WA_DeleteOnClose)
        for label, fraction, kind in self.activity_entries():
            suffix = f" · %{round(fraction*100)}" if fraction is not None else " · sürüyor"
            action = menu.addAction(label + suffix)
            if kind in ("photo", "video"):
                page = 2 if kind == "photo" else 3
                action.triggered.connect(lambda _, p=page: self.switch_page(p))
            else:
                action.setEnabled(False)
        menu.popup(self.activity_bubble.mapToGlobal(QPointF(0, 0).toPoint())
                   - self.activity_bubble.rect().bottomLeft())

    def switch_page(self, index):
        if index == 0 and self.active_work():
            return
        ui.MediaFinderApp.switch_page(self, index)

    def editing_allowed(self, kind, source, remote):
        if not self.active_work():
            return True
        current = self._photo_source if kind == "photo" else getattr(self.video_page, "source", None)
        if current == (source, remote):
            self.switch_page(2 if kind == "photo" else 3)
        else:
            self.status_lbl.setText("Başka bir işlem sürüyor. Düzenlemek için bitmesini bekleyin.")
        return False

    def open_editor(self, source, is_url):
        if self.editing_allowed("photo", source, is_url):
            if self._photo_source == (source, is_url) and self._photo_ready:
                self.switch_page(2)
                return
            self._photo_source = (source, is_url)
            self._photo_ready = False
            super().open_editor(source, is_url)

    def navigate_editor_photo(self, delta):
        if self.editable_sources:
            index = (self.current_edit_idx + delta) % len(self.editable_sources)
            self.open_editor(*self.editable_sources[index])

    def open_video_editor(self, source, is_url):
        if self.editing_allowed("video", source, is_url):
            if self.video_page.source == (source, is_url) and self.video_page.studio.source:
                self.switch_page(3)
                return
            self.video_page.load(source, is_url)
            self.switch_page(3)
            self.refresh_busy()

    def open_video_player(self, source, is_local):
        from video_player import VideoPlayer
        with self.modal_busy():
            dialog = VideoPlayer(source, not is_local, self)
            dialog.exec()
        if dialog.edit_requested:
            self.open_video_editor(source, not is_local)

    def start_indexing(self):
        typed = self.path_input.text().strip()
        if os.path.isdir(typed):
            self.selected_folder = os.path.normpath(typed)
        if not self.selected_folder or not os.path.isdir(self.selected_folder):
            self.status_lbl.setText("Geçerli bir klasör seçin.")
            return
        if self.indexer and self.indexer.isRunning():
            return
        self._index_fraction = None
        self.btn_index.setEnabled(False)
        self.btn_index.set_liquid_progress(False)
        self.indexer = ui.IndexerWorker(self.selected_folder, self.engine)
        self.indexer.progress.connect(self.on_index_progress)
        self.indexer.finished.connect(self.on_index_done)
        self.indexer.start()
        self.refresh_busy()

    def on_index_progress(self, message, ratio):
        self._index_fraction = max(0, min(1, ratio))
        self.status_lbl.setText(message)

    def on_index_done(self, count, message):
        self._index_fraction = None
        self.status_lbl.setText(message)
        self.btn_index.setEnabled(True)
        self.refresh_busy()

    def search_media(self):
        if self.source_mode == "ONLINE":
            return super().search_media()
        if self.offline_worker and self.offline_worker.isRunning():
            return
        typed = self.path_input.text().strip()
        if os.path.isdir(typed):
            self.selected_folder = os.path.normpath(typed)
        if not self.selected_folder:
            self.status_lbl.setText("Önce bir klasör seçin.")
            return
        extensions = set()
        for box, kinds in ((self.chk_img, ui.IMAGE_EXTS), (self.chk_gif, ui.GIF_EXTS),
                           (self.chk_vid, ui.VIDEO_EXTS)):
            if box.isChecked():
                extensions |= kinds
        if not extensions:
            self.status_lbl.setText("En az bir dosya türü seçin.")
            return
        self.clear_grid()
        self.search_spinner.start()
        self.status_lbl.setText("Yerel arama sürüyor…")
        pixels = [0, 1280*720, 1920*1080, 2560*1440][self.combo_res.currentIndex()]
        self.offline_worker = ui.OfflineSearchWorker(self.selected_folder, self.query_input.text().strip(),
                                                      extensions, pixels, self.aspect_mode, None, self.engine)
        self.offline_worker.done.connect(self.on_offline_results)
        self.offline_worker.start()
        self.refresh_busy()

    def on_offline_results(self, items, message):
        if self.source_mode == "LOCAL":
            super().on_offline_results(items, message)
        else:
            self.search_spinner.stop()

    def web_batch(self, batch):
        if self.source_mode == "ONLINE":
            super().web_batch(batch)

    def web_completed(self, message):
        if self.source_mode == "ONLINE":
            super().web_completed(message)

    def closeEvent(self, event):
        pools = [self.editor_page.tasks, self.video_page.tasks]
        workers = [getattr(self, name, None) for name in
                   ("indexer", "offline_worker", "online_worker", "_image_worker")]
        if any(pool.tasks for pool in pools) or any(w and w.isRunning() for w in workers):
            event.ignore()
            for pool in pools:
                pool.cancel_all()
            for worker in workers:
                if worker and worker.isRunning() and hasattr(worker, "stop"):
                    worker.stop()
            self.status_lbl.setText("İşlemler durduruluyor…")
            QTimer.singleShot(150, self.finish_activity_close)
            return
        ui.MediaFinderApp.closeEvent(self, event)

    def finish_activity_close(self):
        pools = [self.editor_page.tasks, self.video_page.tasks]
        workers = [getattr(self, name, None) for name in
                   ("indexer", "offline_worker", "online_worker", "_image_worker")]
        if any(pool.tasks for pool in pools) or any(w and w.isRunning() for w in workers):
            QTimer.singleShot(150, self.finish_activity_close)
        else:
            self.close()
