"""Qt adapter for the Rust core. The original widgets and animations remain unchanged."""
from __future__ import annotations

import base64
import atexit
import os
import queue
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
ORIGINAL = Path.home() / "Desktop" / "Photo Founder"
CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def model_path() -> str:
    if os.environ.get("PHOTO_FOUNDER_MODEL"):
        return os.environ["PHOTO_FOUNDER_MODEL"]
    for folder in (ROOT / "local_model", ROOT.parent / "local_model", ORIGINAL / "local_model"):
        if (folder / "model.safetensors").is_file():
            return str(folder)
    return str(ROOT / "local_model")


def core_env() -> dict:
    env = os.environ.copy()
    env.setdefault("PHOTO_FOUNDER_DATA", str(Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "PhotoFounderClassicRust"))
    scripts = Path(sys.executable).parent
    for name in ("yt-dlp.exe", "yt-dlp"):
        if (scripts / name).is_file():
            env.setdefault("PHOTO_FOUNDER_YTDLP", str(scripts / name))
            break
    if not env.get("PHOTO_FOUNDER_FFMPEG"):
        try:
            import imageio_ffmpeg
            env["PHOTO_FOUNDER_FFMPEG"] = imageio_ffmpeg.get_ffmpeg_exe()
        except ImportError:
            pass
    return env


class Core:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.process = None
        self.messages = None

    def stop(self) -> None:
        p = self.process
        self.process = None
        if p is None:
            return
        if p.poll() is None:
            if os.name == "nt":
                try:
                    subprocess.run(["taskkill", "/PID", str(p.pid), "/T", "/F"],
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                   creationflags=CREATE_NO_WINDOW, check=False, timeout=5)
                except (OSError, subprocess.TimeoutExpired):
                    pass
            else:
                p.kill()
            if p.poll() is None:
                p.kill()
        p.wait(timeout=5)
        if p.stdin:
            p.stdin.close()
        if p.stdout:
            p.stdout.close()

    def start(self) -> None:
        import json
        exe = ROOT / "bin" / ("photo-founder-core-web2.exe" if os.name == "nt" else "photo-founder-core-web2")
        if not exe.is_file():
            exe = ROOT / "bin" / ("photo-founder-core.exe" if os.name == "nt" else "photo-founder-core")
        if not exe.is_file():
            raise FileNotFoundError(f"Rust core missing: {exe}")
        p = subprocess.Popen([str(exe)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                             stderr=subprocess.DEVNULL, text=True, encoding="utf-8",
                             env=core_env(), creationflags=CREATE_NO_WINDOW)
        messages = queue.Queue()
        self.process, self.messages = p, messages
        def reader():
            try:
                for line in p.stdout:
                    try:
                        messages.put(json.loads(line))
                    except ValueError:
                        messages.put({"event": "error", "message": "Invalid core response"})
            finally:
                messages.put({"event": "eof"})
        threading.Thread(target=reader, daemon=True).start()

    def request(self, data: dict, report=lambda *_: None, on_item=None):
        import json
        while not self.lock.acquire(timeout=.3):
            report(0, "Waiting for Rust core")
        fraction, message = 0.0, "Working"
        try:
            if self.process is None or self.process.poll() is not None:
                self.stop()
                self.start()
            self.process.stdin.write(json.dumps(data, ensure_ascii=False) + "\n")
            self.process.stdin.flush()
            while True:
                try:
                    event = self.messages.get(timeout=.3)
                except queue.Empty:
                    report(fraction, message)
                    continue
                kind = event.get("event")
                if kind == "progress":
                    fraction = event.get("fraction", 0)
                    message = event.get("message", "Working")
                    report(fraction, message)
                elif kind == "item" and on_item is not None:
                    on_item(event["value"])
                elif kind == "result":
                    return event.get("value")
                elif kind == "error":
                    raise RuntimeError(event.get("message", "Rust core failed"))
                elif kind == "eof":
                    raise RuntimeError("Rust core stopped unexpectedly")
        except BaseException:
            self.stop()
            raise
        finally:
            self.lock.release()


ai_core = Core()
render_core = Core()
web_core = Core()
video_core = Core()
preview_core = Core()
_import_lock = threading.Lock()
_imported = False


@atexit.register
def close_cores():
    for core in (ai_core, render_core, web_core, video_core, preview_core):
        process = core.process
        if process is not None and process.poll() is None:
            try:
                process.stdin.close()
                process.wait(timeout=1)
            except (OSError, subprocess.TimeoutExpired):
                pass
        core.stop()


class RustEngine:
    def migrate(self):
        global _imported
        from config import DATA
        with _import_lock:
            if not _imported:
                old = DATA / "pro_index.db"
                if old.is_file():
                    try:
                        ai_core.request({"op": "import", "path": str(old)})
                    except RuntimeError:
                        # An older incompatible database is left untouched.
                        pass
                _imported = True

    def index(self, folder, report):
        return ai_core.request({"op": "index", "folder": str(folder), "model": model_path()}, report)

    def search(self, folder, query, kind, pixels, aspect, report):
        rows = ai_core.request({"op": "search", "folder": str(folder), "query": query,
                                "model": model_path()}, report)
        for row in rows:
            path = row["path"]
            if path.startswith("\\\\?\\UNC\\"):
                row["path"] = "\\\\" + path[8:]
            elif path.startswith("\\\\?\\"):
                row["path"] = path[4:]
        return [r for r in rows if (kind == "all" or r["kind"] == kind)
                and r["width"] * r["height"] >= pixels]


def _raw_operation(image, data, report):
    image = image.convert("RGBA")
    with tempfile.TemporaryDirectory(prefix="founder-render-") as tmp:
        source, output = Path(tmp) / "in.rgba", Path(tmp) / "out.rgba"
        source.write_bytes(image.tobytes())
        result = render_core.request({**data, "input": str(source), "output": str(output),
                                     "width": image.width, "height": image.height}, report)
        return Image.frombytes("RGBA", (result["width"], result["height"]), output.read_bytes())


def render_image(source, operations, values, preview, report):
    report(0, "Rendering image")
    image = source.copy()
    start = 0
    for i, (action, value) in enumerate(operations):
        if action == "replace":
            image = value.copy()
            start = i + 1
    if preview:
        image.thumbnail((1600, 1600))
    ops = [(a, v) for a, v in operations[start:] if a != "replace"]
    result = _raw_operation(image, {"op": "render", "operations": ops,
                                   "values": {k: float(v) for k, v in values.items()}}, report)
    report(1, "Image ready")
    return result


def upscale_image(source, operations, values, factor, report):
    image = render_image(source, operations, values, False, report)
    if max(image.size) * factor > 16384:
        raise ValueError("Upscaled image exceeds 16384 pixels")
    return _raw_operation(image, {"op": "resize", "target_width": image.width*factor,
                                  "target_height": image.height*factor, "sharpen": True}, report)


def search_web(site, query, kind, pixels, aspect, report):
    rows = web_core.request({"op": "web", "site": site, "query": query, "kind": kind,
                             "pixels": pixels, "aspect": aspect}, report)
    for row in rows:
        row["preview"] = base64.b64decode(row["preview"])
    return rows


def download_video(source, destination, report):
    return video_core.request({"op": "download", "source": source, "destination": destination}, report)


def export_video(source, output, settings, report):
    return video_core.request({"op": "video", "source": source, "output": output,
                               "settings": settings}, report)


def install_backend(ui):
    import backend_bridge
    import photo_studio
    import video_studio
    backend_bridge.search_web = search_web
    backend_bridge.upscale_image = upscale_image
    photo_studio.render_image = render_image
    photo_studio.upscale_image = upscale_image
    video_studio.export_video = export_video
    original_prepare = video_studio.prepare_video
    def prepare_video(source, remote, directory, report):
        if remote and not source.split("?")[0].lower().endswith(".gif"):
            source = download_video(source, str(Path(directory) / "source"), report)
            remote = False
        return original_prepare(source, remote, directory, report)
    video_studio.prepare_video = prepare_video
    ui.AIEngine = RustEngine
    for name in ("IndexerWorker", "OfflineSearchWorker", "OnlineSearchWorker",
                 "RemoveBgWorker", "UpscaleWorker"):
        setattr(ui, name, getattr(backend_bridge, name))
