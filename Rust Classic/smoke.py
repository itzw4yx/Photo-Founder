import os
import sys
import tempfile
import subprocess
from pathlib import Path


root = Path(__file__).resolve().parent
sys.path.insert(0, str(root / "ui"))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
with tempfile.TemporaryDirectory(prefix="founder-smoke-") as temp:
    os.environ["PHOTO_FOUNDER_DATA"] = str(Path(temp) / "index")
    import app
    import rust_bridge
    from PIL import Image
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication
    app.install_backend(app.ui)
    errors = []
    sys.excepthook = lambda typ, value, tb: errors.append(str(value))
    qt = QApplication([])
    win = app.FounderWindow()
    win.show()
    def pages():
        try:
            for i in range(win.stack.count()):
                win.stack.setCurrentIndex(i)
                qt.processEvents()
        except Exception as exc:
            errors.append(str(exc))
        qt.quit()
    QTimer.singleShot(100, pages)
    qt.exec()
    if errors:
        raise RuntimeError(errors)
    media = Path(temp) / "media"
    media.mkdir()
    Image.new("RGB", (224, 224), "red").save(media / "red.png")
    engine = rust_bridge.RustEngine()
    print("Starting index", flush=True)
    stats = engine.index(str(media), lambda *_: None)
    print("Starting search", flush=True)
    rows = engine.search(str(media), "red image", "all", 0, "Any", lambda *_: None)
    assert stats["processed"] == 1 and len(rows) == 1, (stats, rows)
    print("Starting render", flush=True)
    image = rust_bridge.render_image(Image.new("RGBA", (30, 20), "red"),
                                     [("rotate", 90)], {"Saturation": 0}, False, lambda *_: None)
    assert image.size == (20, 30) and image.getpixel((0, 0))[0] == image.getpixel((0, 0))[1]
    ffmpeg = rust_bridge.core_env()["PHOTO_FOUNDER_FFMPEG"]
    source, output = Path(temp) / "source.mp4", Path(temp) / "output.mp4"
    subprocess.run([ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=c=red:s=64x64:d=1",
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", str(source)], check=True,
                   creationflags=rust_bridge.CREATE_NO_WINDOW)
    rust_bridge.export_video(str(source), str(output), {
        "start": 0.0, "end": 0.8, "speed": 1.0, "brightness": 0.0,
        "contrast": 1.0, "saturation": 1.0, "rotation": 0, "aspect": "Original",
        "height": 0, "mute": True, "volume": 100, "music": "", "music_volume": 100, "crf": 23,
    }, lambda *_: None)
    assert output.stat().st_size > 0
    print("Stopping cores", flush=True)
    rust_bridge.ai_core.stop()
    rust_bridge.render_core.stop()
    rust_bridge.video_core.stop()
    print("Qt pages, Rust indexing/search, image and video rendering: passed")
