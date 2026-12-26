from pathlib import Path
from PySide6.QtCore import QThread, Signal
from photo_studio import DEFAULTS, remove_background, upscale_image
from workers import Cancelled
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

    def __init__(self, folder: str, engine) -> None:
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
                 mode: str, limit: int | None, engine) -> None:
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



