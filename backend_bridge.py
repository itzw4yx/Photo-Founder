from __future__ import annotations

import sqlite3
import threading
from pathlib import Path

import numpy as np
from PySide6.QtCore import QThread, Signal
from PySide6.QtGui import QImage

from ai_engine import AIEngine
from config import media_kind
from photo_studio import DEFAULTS, remove_background, upscale_image
from web_scraper import search_web, website_domain
from workers import Cancelled


class BackendEngine(AIEngine):
    def __init__(self) -> None:
        super().__init__()
        self.legacy_path: Path | None = None
        self.migration_lock = threading.Lock()
        self.migrated = False

    def migrate(self) -> None:
        with self.migration_lock:
            if self.migrated:
                return
            if self.legacy_path and self.legacy_path.is_file():
                uri = self.legacy_path.resolve().as_uri() + "?mode=ro"
                with sqlite3.connect(uri, uri=True) as conn:
                    conn.row_factory = sqlite3.Row
                    columns = {r[1] for r in conn.execute("PRAGMA table_info(media)")}
                    if "mtime" in columns:
                        rows = conn.execute("SELECT path,folder,width,height,embedding,mtime FROM media").fetchall()
                    else:
                        rows = []
                groups: dict[Path, list[tuple]] = {}
                for row in rows:
                    path = Path(row["path"])
                    kind = media_kind(path)
                    blob = row["embedding"]
                    if not kind or not blob or len(blob) not in (1024, 2048):
                        continue
                    try:
                        stat = path.stat()
                    except OSError:
                        continue
                    if row["mtime"] is None or abs(stat.st_mtime-row["mtime"]) > .01:
                        continue
                    root = Path(row["folder"]).resolve()
                    if len(blob) == 2048:
                        blob = np.frombuffer(blob, dtype=np.float32).astype(np.float16).tobytes()
                    groups.setdefault(root, []).append((str(path.resolve()), kind, stat.st_size,
                                                         stat.st_mtime_ns, row["width"], row["height"], blob))
                for root, batch in groups.items():
                    existing = self.database.signatures(root)
                    self.database.put(root, [r for r in batch if r[0] not in existing])
            self.migrated = True


class BridgeThread(QThread):
    def __init__(self) -> None:
        super().__init__()
        self.running = True

    def stop(self) -> None:
        self.running = False

    def report(self, fraction: float, message: str) -> None:
        if not self.running:
            raise Cancelled()


class IndexerWorker(BridgeThread):
    progress = Signal(str, float)
    finished = Signal(int, str)

    def __init__(self, folder: str, engine: BackendEngine) -> None:
        super().__init__()
        self.folder, self.engine = folder, engine

    def report(self, fraction: float, message: str) -> None:
        super().report(fraction, message)
        self.progress.emit(message, fraction)

    def run(self) -> None:
        try:
            self.engine.migrate()
            stats = self.engine.index(self.folder, self.report)
            self.finished.emit(stats["processed"], f"Indexed {stats['processed']} files, {stats['failed']} unreadable.")
        except Cancelled:
            self.finished.emit(0, "Indexing cancelled.")
        except Exception as exc:
            self.finished.emit(0, f"Index error: {exc}")


class OfflineSearchWorker(BridgeThread):
    done = Signal(list, str)

    def __init__(self, folder: str, query: str, extensions: set, min_pixels: int,
                 mode: str, limit: int | None, engine: BackendEngine) -> None:
        super().__init__()
        self.folder, self.query, self.extensions = folder, query, extensions
        self.min_pixels, self.mode, self.limit, self.engine = min_pixels, mode, limit, engine

    def run(self) -> None:
        try:
            self.engine.migrate()
            rows = self.engine.search(self.folder, self.query, "all", self.min_pixels, "Any", self.report)
            results = []
            for row in rows:
                if Path(row["path"]).suffix.lower() not in self.extensions:
                    continue
                w, h = row["width"], row["height"]
                if self.mode == "PFP" and not .85 <= w/max(h, 1) <= 1.15:
                    continue
                if self.mode == "BANNER" and w/max(h, 1) < 1.5:
                    continue
                results.append((row["path"], w, h))
            self.done.emit(results[:self.limit], f"{len(results[:self.limit])} local results loaded.")
        except Cancelled:
            self.done.emit([], "Search cancelled.")
        except Exception as exc:
            self.done.emit([], f"Search error: {exc}")


class OnlineSearchWorker(BridgeThread):
    result_ready = Signal(list)
    error = Signal(str)

    def __init__(self, query: str, custom_site: str, limit: int | None, want_video: bool,
                 want_images: bool = True, want_gifs: bool = False, min_pixels: int = 0,
                 mode: str = "ALL") -> None:
        super().__init__()
        self.query, self.custom_site, self.limit = query, custom_site, limit
        self.kinds = [kind for kind, enabled in (("photo", want_images), ("gif", want_gifs),
                                                  ("video", want_video)) if enabled]
        self.min_pixels, self.mode = min_pixels, mode

    @staticmethod
    def _extract_domain(value: str) -> str:
        try:
            return website_domain(value)
        except ValueError:
            return ""

    def run(self) -> None:
        try:
            results, seen = [], set()
            for kind in self.kinds:
                rows = search_web(self.custom_site, self.query, kind, self.min_pixels, "Any", self.report)
                for row in rows:
                    self.report(0, "Preparing results")
                    url = row["url"]
                    w, h = row["width"], row["height"]
                    if url in seen or self.mode == "PFP" and not .85 <= w/max(h, 1) <= 1.15:
                        continue
                    if self.mode == "BANNER" and w/max(h, 1) < 1.5:
                        continue
                    image = QImage.fromData(row["preview"])
                    if image.isNull():
                        continue
                    seen.add(url)
                    results.append((url, w, h, image, kind == "video"))
            self.result_ready.emit(results[:self.limit])
        except Cancelled:
            self.result_ready.emit([])
        except Exception as exc:
            self.error.emit(f"Search error: {exc}")


class RemoveBgWorker(BridgeThread):
    progress = Signal(float)
    done = Signal(object, str)

    def __init__(self, image) -> None:
        super().__init__()
        self.image = image

    def report(self, fraction: float, message: str) -> None:
        super().report(fraction, message)
        self.progress.emit(fraction)

    def run(self) -> None:
        try:
            result = remove_background(self.image.convert("RGBA"), [], DEFAULTS.copy(),
                                       "Transparent", "#ffffff", self.report)
            self.done.emit(result, "Background removed.")
        except Cancelled:
            self.done.emit(None, "Cancelled.")
        except Exception as exc:
            self.done.emit(None, f"Background removal failed: {exc}")


class UpscaleWorker(BridgeThread):
    done = Signal(object, int)

    def __init__(self, image, factor: int) -> None:
        super().__init__()
        self.image, self.factor = image, factor

    def run(self) -> None:
        try:
            result = upscale_image(self.image, [], DEFAULTS.copy(), self.factor, self.report)
            self.done.emit(result, self.factor)
        except Exception:
            self.done.emit(None, self.factor)


def install_backend(ui) -> None:
    legacy_database = Path(ui.DB_PATH)
    class ConfiguredEngine(BackendEngine):
        def __init__(self) -> None:
            super().__init__()
            self.legacy_path = legacy_database
    ui.AIEngine = ConfiguredEngine
    ui.IndexerWorker = IndexerWorker
    ui.OfflineSearchWorker = OfflineSearchWorker
    ui.OnlineSearchWorker = OnlineSearchWorker
    ui.RemoveBgWorker = RemoveBgWorker
    ui.UpscaleWorker = UpscaleWorker
