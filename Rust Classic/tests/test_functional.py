import os, sys, tempfile, unittest
from pathlib import Path
from unittest.mock import patch
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "ui"))
from PIL import Image
import rust_bridge as bridge

class FunctionalTests(unittest.TestCase):
    def test_rotation_matches_editor_convention(self):
        image = Image.new("RGBA", (2, 3))
        image.putdata([(i*30, 0, 0, 255) for i in range(6)])
        result = bridge.render_image(image, [("rotate", 90)], {}, False, lambda *_: None)
        self.assertEqual(result.tobytes(), image.rotate(90, expand=True).tobytes())

    def test_failed_reindex_does_not_return_stale_media(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            media = root / "media"; media.mkdir()
            image = media / "valid.png"; Image.new("RGB", (20, 20), "red").save(image)
            (media / "broken.png").write_bytes(b"not an image")
            with patch.dict(os.environ, {"PHOTO_FOUNDER_DATA": str(root / "db")}):
                engine = bridge.RustEngine()
                stats = engine.index(str(media), lambda *_: None)
                self.assertEqual((stats["processed"], stats["failed"], stats["total"]), (1, 1, 2))
                image.write_bytes(b"invalid changed image")
                stats = engine.index(str(media), lambda *_: None)
                self.assertEqual(stats["processed"], 0)
                self.assertEqual(engine.search(str(media), "", "all", 0, "Any", lambda *_: None), [])
            bridge.ai_core.stop(); bridge.search_core.stop()

    def test_search_filters(self):
        rows = [{"kind":"photo","width":100,"height":100,"path":"a"},
                {"kind":"photo","width":200,"height":100,"path":"b"},
                {"kind":"video","width":100,"height":100,"path":"c"}]
        with patch.object(bridge.search_core, "request", return_value=rows):
            self.assertEqual([r["path"] for r in bridge.RustEngine().search("", "", "image", 0, "PFP", lambda *_: None)], ["a"])

    def test_cancelled_task_never_runs(self):
        from workers import Task
        called = []
        task = Task(lambda report: called.append(True))
        task.cancel(); task.run()
        self.assertEqual(called, [])

if __name__ == "__main__":
    unittest.main()
