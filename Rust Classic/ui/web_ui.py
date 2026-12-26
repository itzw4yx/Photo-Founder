"""Progressive web search controls and Qt worker for the Rust web service."""
from __future__ import annotations

import base64
from contextlib import contextmanager
import json
import os
import hashlib
import re
import tempfile
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit

from PySide6.QtCore import Qt, QThread, QTimer, Signal, QStringListModel
from PySide6.QtGui import QImage
from PySide6.QtWidgets import (QCheckBox, QComboBox, QCompleter, QHBoxLayout, QLabel, QLineEdit,
                               QPushButton, QToolButton, QVBoxLayout, QWidget)

import legacy_app as ui
from rust_bridge import preview_core, web_core
from workers import Cancelled


class StreamingWebWorker(QThread):
    batch_ready = Signal(list)
    progress_text = Signal(str)
    completed = Signal(str)

    def __init__(self, query, site, kinds, pixels, aspect, parent=None):
        super().__init__(parent)
        self.query, self.custom_site = query, site
        self.kinds, self.pixels, self.aspect = set(kinds), pixels, aspect
        self.category = "videos"
        self.cancelled = threading.Event()

    @staticmethod
    def _extract_domain(value):
        try:
            value = value.strip()
            parsed = urlsplit(value if "://" in value else "https://" + value)
            host = (parsed.hostname or "").lower().rstrip(".")
            if parsed.scheme not in ("http", "https") or parsed.username or parsed.password:
                return ""
            if not re.fullmatch(r"[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?\.[a-z]{2,}", host):
                return ""
            return host.removeprefix("www.")
        except ValueError:
            return ""

    def stop(self):
        self.cancelled.set()

    def run(self):
        pending, seen = [], set()
        last_flush = time.monotonic()
        count = 0

        def check(fraction, message):
            if self.cancelled.is_set():
                raise Cancelled()
            if message.startswith("Searching"):
                self.progress_text.emit("Web üzerinde aranıyor…")
            elif "results found" in message:
                self.progress_text.emit(f"{count} sonuç bulundu · Arama sürüyor")

        def receive(row):
            nonlocal last_flush, count
            check(0, "")
            if row["kind"] not in self.kinds or row["url"] in seen:
                return
            image = QImage.fromData(base64.b64decode(row["preview"]))
            if image.isNull():
                return
            w, h = row["width"], row["height"]
            if self.aspect == "PFP" and not .85 <= w / max(h, 1) <= 1.15:
                return
            if self.aspect == "BANNER" and w / max(h, 1) < 1.5:
                return
            seen.add(row["url"])
            pending.append((row["url"], w, h, image, row["kind"] == "video"))
            count += 1
            if count == 1 or len(pending) >= 8 or time.monotonic() - last_flush > .25:
                self.batch_ready.emit(pending.copy())
                pending.clear()
                last_flush = time.monotonic()

        try:
            domain = self._extract_domain(self.custom_site)
            if domain == "youtube.com" and "video" in self.kinds:
                requests = ["video"] + (["all"] if self.kinds - {"video"} else [])
            else:
                requests = ["all"] if len(self.kinds) > 1 else list(self.kinds)
            for kind in requests:
                web_core.request({"op": "web_stream", "site": self.custom_site, "query": self.query,
                                  "kind": kind, "pixels": self.pixels, "aspect": "Any",
                                  "category": self.category},
                                 check, on_item=receive)
            message = f"Arama tamamlandı · {count} sonuç"
        except Cancelled:
            message = f"Arama durduruldu · {count} sonuç"
        except Exception as exc:
            message = f"Web araması başarısız · {count} sonuç · {exc}"
        if pending:
            self.batch_ready.emit(pending)
        self.completed.emit(message)


class ImageLoadWorker(QThread):
    loaded = Signal(str, str)
    failed = Signal(str)

    def __init__(self, source, destination, parent=None):
        super().__init__(parent)
        self.source, self.destination = source, destination

    def run(self):
        try:
            if not Path(self.destination).is_file():
                preview_core.request({"op": "fetch_image", "source": self.source,
                                      "output": self.destination})
            self.loaded.emit(self.source, self.destination)
        except Exception as exc:
            self.failed.emit(f"Görüntü yüklenemedi · {exc}")


class WebPanel(QWidget):
    def __init__(self, owner):
        super().__init__()
        self.owner = owner
        self.setStyleSheet("""
            QWidget { border: none; background: transparent; }
            QLabel { color: #a1a1aa; font-size: 11px; }
            QPushButton, QToolButton { color: #e4e4e7; background: #18181b;
                border: 1px solid #27272a; border-radius: 6px; padding: 5px; font-size: 11px; }
            QPushButton:hover, QToolButton:hover { border-color: #38bdf8; }
            QPushButton:checked { color: #09090b; background: #38bdf8; }
            QLineEdit, QComboBox { color: #fafafa; background: #121215;
                border: 1px solid #27272a; border-radius: 6px; padding: 7px; }
            QLineEdit:focus { border-color: #38bdf8; }
            QComboBox QAbstractItemView { color: #fafafa; background: #18181b; }
            QCheckBox { color: #fafafa; spacing: 4px; font-size: 11px; }
        """)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 4, 0, 4)
        layout.setSpacing(7)
        layout.addWidget(self.heading("1. Site seç"))
        self.presets = QComboBox()
        self.presets.activated.connect(self.choose_preset)
        layout.addWidget(self.presets)
        self.site = QLineEdit()
        self.site.setPlaceholderText("veya site adresi yazın")
        self.site.setText(owner.site_input.text())
        self.site.textChanged.connect(owner.site_input.setText)
        owner.site_input.textChanged.connect(self.sync_site)
        layout.addWidget(self.site)
        layout.addWidget(self.heading("2. Ne arıyorsunuz?"))
        self.query = QLineEdit()
        self.query.setPlaceholderText("Örn. gece şehir manzarası")
        self.history_file = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "PhotoFounderClassicRust" / "web_recent.json"
        try:
            data = json.loads(self.history_file.read_text(encoding="utf-8"))
            self.history = data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            self.history = {}
        self.history_model = QStringListModel(self)
        completer = QCompleter(self.history_model, self)
        completer.setCaseSensitivity(Qt.CaseInsensitive)
        self.query.setCompleter(completer)
        self.query.setText(owner.query_input.text())
        self.query.textChanged.connect(owner.query_input.setText)
        owner.query_input.textChanged.connect(self.query.setText)
        self.query.returnPressed.connect(owner.search_media)
        layout.addWidget(self.query)
        layout.addWidget(self.heading("3. Sonuç türleri"))
        row = QHBoxLayout()
        row.setSpacing(6)
        for label, original in (("Fotoğraf", owner.chk_img), ("GIF", owner.chk_gif), ("Video", owner.chk_vid)):
            box = QCheckBox(label)
            box.setChecked(original.isChecked())
            box.toggled.connect(original.setChecked)
            original.toggled.connect(box.setChecked)
            original.toggled.connect(self.refresh_presets)
            row.addWidget(box)
        layout.addLayout(row)
        self.youtube_options = QWidget()
        yt_layout = QVBoxLayout(self.youtube_options)
        yt_layout.setContentsMargins(0, 0, 0, 0)
        yt_layout.addWidget(QLabel("YouTube video türü"))
        self.youtube_category = QComboBox()
        self.youtube_category.addItems(["Normal videolar", "Shorts", "Canlı yayın kayıtları"])
        yt_layout.addWidget(self.youtube_category)
        layout.addWidget(self.youtube_options)
        self.refresh_presets()
        self.advanced = QToolButton()
        self.advanced.setText("Gelişmiş filtreler")
        self.advanced.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.advanced.setArrowType(Qt.RightArrow)
        self.advanced.setCheckable(True)
        layout.addWidget(self.advanced)
        self.filters = QWidget()
        fl = QVBoxLayout(self.filters)
        fl.setContentsMargins(0, 0, 0, 0)
        fl.addWidget(QLabel("En düşük çözünürlük"))
        self.resolution = QComboBox()
        for i in range(owner.combo_res.count()):
            self.resolution.addItem(owner.combo_res.itemText(i))
        self.resolution.setCurrentIndex(owner.combo_res.currentIndex())
        self.resolution.currentIndexChanged.connect(owner.combo_res.setCurrentIndex)
        owner.combo_res.currentIndexChanged.connect(self.resolution.setCurrentIndex)
        fl.addWidget(self.resolution)
        fl.addWidget(QLabel("Oran"))
        self.aspect = QComboBox()
        self.aspect.addItems(["Her oran", "Profil (1:1)", "Banner (geniş)"])
        self.aspect.currentIndexChanged.connect(lambda i: owner.set_mode(("ALL", "PFP", "BANNER")[i]))
        fl.addWidget(self.aspect)
        hint = QLabel("Çözünürlüğü bilinmeyen videolar, çözünürlük filtresinde gösterilmez.")
        hint.setWordWrap(True)
        fl.addWidget(hint)
        layout.addWidget(self.filters)
        self.filters.hide()
        self.advanced.toggled.connect(self.toggle_filters)
        self.direct = QWidget()
        dl = QVBoxLayout(self.direct)
        dl.setContentsMargins(0, 0, 0, 0)
        self.direct_link = QLineEdit()
        self.direct_link.setPlaceholderText("YouTube video bağlantısı")
        self.direct_link.textChanged.connect(owner.yt_url_input.setText)
        owner.yt_url_input.textChanged.connect(self.direct_link.setText)
        dl.addWidget(self.direct_link)
        open_button = QPushButton("Bağlantıyı aç")
        open_button.clicked.connect(owner.open_direct_yt)
        dl.addWidget(open_button)
        layout.addWidget(self.direct)
        self.direct.hide()
        owner.chk_vid.toggled.connect(lambda _: self.sync_site(self.site.text()))
        self.sync_site(self.site.text())

    @staticmethod
    def heading(text):
        label = QLabel(text)
        label.setStyleSheet("color:#fafafa; font-size:12px; font-weight:600;")
        return label

    def toggle_filters(self, shown):
        self.filters.setVisible(shown)
        self.advanced.setArrowType(Qt.DownArrow if shown else Qt.RightArrow)

    def select_site(self, domain, video):
        self.site.setText(domain)
        self.owner.chk_img.setChecked(not video)
        self.owner.chk_gif.setChecked(not video)
        self.owner.chk_vid.setChecked(video)
        self.query.setFocus()

    def refresh_presets(self, *_):
        video = self.owner.chk_vid.isChecked()
        sites = ([("YouTube", "youtube.com", True), ("Vimeo", "vimeo.com", True)] if video else
                 [("Unsplash", "unsplash.com", False), ("Pexels", "pexels.com", False),
                  ("Pinterest", "pinterest.com", False), ("Wikimedia", "commons.wikimedia.org", False)])
        sites += [("Pixabay", "pixabay.com", video)]
        self.presets.blockSignals(True)
        self.presets.clear()
        self.presets.addItem("Site kısayolu seç…", None)
        for label, domain, is_video in sites:
            self.presets.addItem(label, (domain, is_video))
        self.presets.blockSignals(False)

    def choose_preset(self, index):
        value = self.presets.itemData(index)
        if value:
            self.select_site(*value)
        self.presets.setCurrentIndex(0)

    def sync_site(self, text):
        if self.site.text() != text:
            self.site.setText(text)
        domain = StreamingWebWorker._extract_domain(text)
        self.direct.setVisible(domain == "youtube.com")
        self.youtube_options.setVisible(domain == "youtube.com" and self.owner.chk_vid.isChecked())
        previous = self.history.get(domain, [])
        self.history_model.setStringList([s for s in previous if isinstance(s, str)] if isinstance(previous, list) else [])

    def remember(self, site, query):
        domain = StreamingWebWorker._extract_domain(site)
        previous = self.history.get(domain, [])
        if not isinstance(previous, list):
            previous = []
        self.history[domain] = ([query] + [s for s in previous if isinstance(s, str) and s != query])[:12]
        self.history_model.setStringList(self.history[domain])
        try:
            self.history_file.parent.mkdir(parents=True, exist_ok=True)
            self.history_file.write_text(json.dumps(self.history, ensure_ascii=False), encoding="utf-8")
        except OSError:
            pass


class WebUXMixin:
    def __init__(self, *args, **kwargs):
        self.web_panel = None
        self._shared_visibility = None
        self._busy_state = False
        self._modal_busy = 0
        self._web_count = 0
        self._image_worker = None
        self._image_cache = None
        super().__init__(*args, **kwargs)
        self.mode_button_top = next((b for b in self.findChildren(QPushButton) if b.text() == "Mode"), None)
        if self.mode_button_top:
            self.mode_button_top.setStyleSheet(self.mode_button_top.styleSheet() +
                "QPushButton:disabled {background:#141417; color:#71717a; border:1px solid #27272a;}")
        self._busy_timer = QTimer(self)
        self._busy_timer.setInterval(80)
        self._busy_timer.timeout.connect(self.refresh_busy)
        self._busy_timer.start()

    def build_main_page(self):
        page = super().build_main_page()
        layout = self.query_input.parentWidget().layout()
        index = layout.indexOf(self.lbl_prompt_sec)
        self._web_shared = [self.lbl_prompt_sec, self.query_input, layout.itemAt(index + 2).widget(),
                            self.combo_res, self.file_types_container, self.aspect_container]
        self.web_panel = WebPanel(self)
        self.website_prompt.setWordWrap(True)
        layout.insertWidget(index, self.web_panel)
        self.web_panel.hide()
        return page

    def set_source(self, src):
        if self.web_panel and src == "ONLINE" and self.source_mode != "ONLINE":
            self._shared_visibility = [not w.isHidden() for w in self._web_shared]
        super().set_source(src)
        if not self.web_panel:
            return
        self.online_box.hide()
        self.web_panel.setVisible(src == "ONLINE")
        if src == "ONLINE":
            for widget in self._web_shared:
                widget.hide()
            self.web_panel.aspect.setCurrentIndex({"ALL": 0, "PFP": 1, "BANNER": 2}.get(self.aspect_mode, 0))
            self.btn_search.setText("Web'de ara")
            self.web_empty_state()
        else:
            if self._shared_visibility is not None:
                for widget, visible in zip(self._web_shared, self._shared_visibility):
                    widget.setVisible(visible)
            self._shared_visibility = None
            self.btn_search.setText("Instant Search")
            self.website_prompt.hide()
            self.scroll.show()

    def web_empty_state(self):
        if self.source_mode != "ONLINE":
            return
        self.website_prompt.setText("Bir site seçin, arama terimini yazın ve Web'de ara düğmesine basın.")
        self.website_prompt.setVisible(True)
        self.scroll.hide()

    def update_website_prompt(self):
        super().update_website_prompt()
        if self.web_panel and self.source_mode == "ONLINE":
            self.web_empty_state()

    def active_work(self):
        workers = [getattr(self, name, None) for name in ("indexer", "offline_worker", "online_worker", "_image_worker")]
        editor = getattr(self, "editor_page", None)
        if editor:
            workers.extend(getattr(editor, name, None) for name in ("up_worker", "bg_worker"))
        return any(w is not None and w.isRunning() for w in workers)

    def refresh_busy(self):
        busy = self._modal_busy > 0 or self.active_work()
        if busy != self._busy_state:
            self._busy_state = busy
            if self.mode_button_top:
                self.mode_button_top.setEnabled(not busy)
                self.mode_button_top.setToolTip("İşlem tamamlanana kadar kullanılamaz" if busy else "Mode")
            self.btn_src_local.setEnabled(not busy)
            self.btn_src_online.setEnabled(not busy)
            if self.web_panel:
                self.web_panel.setEnabled(not busy)
        return busy

    @contextmanager
    def modal_busy(self):
        self._modal_busy += 1
        self.refresh_busy()
        try:
            yield
        finally:
            self._modal_busy -= 1
            self.refresh_busy()

    def open_video_player(self, source, is_local):
        from video_player import VideoPlayer
        with self.modal_busy():
            dialog = VideoPlayer(source, not is_local, self)
            dialog.exec()
            if dialog.edit_requested:
                self.open_video_editor(source, not is_local)

    def open_direct_yt(self):
        from urllib.parse import urlsplit
        source = self.yt_url_input.text().strip()
        host = (urlsplit(source).hostname or "").lower()
        if host not in ("youtube.com", "www.youtube.com", "m.youtube.com", "youtu.be"):
            self.status_lbl.setText("Geçerli bir YouTube video bağlantısı girin.")
            return
        self.open_video_player(source, False)

    def open_editor(self, source, is_url):
        if not is_url:
            with self.modal_busy():
                return super().open_editor(source, False)
        if self._image_worker and self._image_worker.isRunning():
            return
        if self._image_cache is None:
            self._image_cache = tempfile.TemporaryDirectory(prefix="founder-web-preview-")
        name = hashlib.sha256(source.encode("utf-8")).hexdigest() + ".img"
        target = str(Path(self._image_cache.name) / name)
        worker = ImageLoadWorker(source, target, self)
        self._image_worker = worker
        worker.loaded.connect(self.image_loaded)
        worker.failed.connect(self.status_lbl.setText)
        worker.finished.connect(lambda: self.image_worker_finished(worker))
        worker.start()
        self.status_lbl.setText("Görüntü yükleniyor…")
        self.refresh_busy()

    def image_worker_finished(self, worker):
        if self._image_worker is worker:
            self._image_worker = None
        worker.deleteLater()
        self.refresh_busy()

    def image_loaded(self, source, path):
        if self.editor_page.load_source(path, False):
            for i, (src, _) in enumerate(self.editable_sources):
                if src == source:
                    self.current_edit_idx = i
                    break
            self.switch_page(2)

    def navigate_editor_photo(self, delta):
        if self.editable_sources:
            i = (self.current_edit_idx + delta) % len(self.editable_sources)
            self.open_editor(*self.editable_sources[i])

    def switch_page(self, index):
        if self.active_work() and index == 0:
            return
        super().switch_page(index)

    def closeEvent(self, event):
        if self.active_work():
            event.ignore()
            self.status_lbl.setText("İşlemler durduruluyor…")
            workers = [getattr(self, name, None) for name in ("indexer", "offline_worker", "online_worker")]
            workers.extend(getattr(self.editor_page, name, None) for name in ("up_worker", "bg_worker"))
            for worker in workers:
                if worker is not None and worker.isRunning() and hasattr(worker, "stop"):
                    worker.stop()
            QTimer.singleShot(150, self.finish_close)
            return
        super().closeEvent(event)

    def finish_close(self):
        if self.active_work():
            QTimer.singleShot(150, self.finish_close)
        else:
            self.close()

    def start_indexing(self):
        super().start_indexing()
        if hasattr(self, "_busy_timer"):
            self.refresh_busy()

    def search_media(self):
        if self.source_mode != "ONLINE":
            super().search_media()
            self.refresh_busy()
            return
        if self.online_worker and self.online_worker.isRunning():
            self.online_worker.stop()
            self.status_lbl.setText("Arama durduruluyor…")
            self.btn_search.setEnabled(False)
            return
        site = self.site_input.text().strip()
        query = self.query_input.text().strip()
        kinds = [k for k, box in (("photo", self.chk_img), ("gif", self.chk_gif),
                                  ("video", self.chk_vid)) if box.isChecked()]
        if not StreamingWebWorker._extract_domain(site):
            self.status_lbl.setText("Geçerli bir site adresi girin.")
            self.web_panel.site.setFocus()
            return
        if not query:
            self.status_lbl.setText("Aramak istediğiniz içeriği yazın.")
            self.web_panel.query.setFocus()
            return
        if not kinds:
            self.status_lbl.setText("En az bir sonuç türü seçin.")
            return
        if StreamingWebWorker._extract_domain(site) == "youtube.com" and kinds != ["video"]:
            self.status_lbl.setText("YouTube yalnızca Video türünde kullanılabilir.")
            self.web_panel.site.setFocus()
            return
        self.clear_grid()
        self.editable_sources = []
        self._web_count = 0
        self.website_prompt.hide()
        self.scroll.show()
        pixels = [0, 1280 * 720, 1920 * 1080, 2560 * 1440][self.combo_res.currentIndex()]
        worker = StreamingWebWorker(query, site, kinds, pixels, self.aspect_mode, self)
        worker.category = ("videos", "shorts", "recordings")[self.web_panel.youtube_category.currentIndex()]
        self.online_worker = worker
        worker.batch_ready.connect(self.web_batch)
        worker.progress_text.connect(self.status_lbl.setText)
        worker.completed.connect(self.web_completed)
        self.btn_search.setText("Aramayı durdur")
        self.status_lbl.setText("Web üzerinde aranıyor…")
        worker.start()
        self.refresh_busy()

    def web_batch(self, batch):
        self._web_count += len(batch)
        for url, w, h, image, video in batch:
            if not video:
                self.editable_sources.append((url, True))
            self._render_items.append((url, w, h, True, image, video))
        if self._render_count < 48:
            self.render_more_results()
        self.status_lbl.setText(f"{self._web_count} sonuç bulundu · Arama sürüyor")

    def web_completed(self, message):
        self.status_lbl.setText(message)
        self.btn_search.setText("Web'de ara")
        self.btn_search.setEnabled(True)
        if self._web_count:
            self.web_panel.remember(self.online_worker.custom_site, self.online_worker.query)
        if not self._web_count:
            self.website_prompt.setText("Sonuç bulunamadı. Başka bir terim veya site deneyin.")
            self.website_prompt.show()
            self.scroll.hide()
