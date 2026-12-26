from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import numpy as np
from PIL import Image

from ai_engine import AIEngine
from database import MediaDatabase
from photo_studio import DEFAULTS, render_image
from video_studio import tempo_filters
from web_scraper import belongs_to, matches, website_domain


def report(fraction: float, message: str) -> None:
    return None


class FakeEngine(AIEngine):
    def _load(self) -> None:
        self.model = True

    def encode(self, inputs: list) -> np.ndarray:
        vectors = np.zeros((len(inputs), 512), dtype=np.float32)
        vectors[:, 0] = 1
        return vectors


class CoreTests(unittest.TestCase):
    def test_domain_and_filters(self) -> None:
        self.assertEqual(website_domain("https://www.example.com/page"), "example.com")
        self.assertTrue(belongs_to("https://media.example.com/page", "example.com"))
        self.assertFalse(belongs_to("https://example.com.other.test", "example.com"))
        self.assertFalse(matches(100, 200, 0, "Landscape"))

    def test_incremental_index_and_search(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            media = root/"media"
            media.mkdir()
            Image.new("RGB", (80, 60), "red").save(media/"test.png")
            engine = FakeEngine(MediaDatabase(root/"index.db"))
            self.assertEqual(engine.index(str(media), report)["processed"], 1)
            self.assertEqual(engine.index(str(media), report)["processed"], 0)
            self.assertEqual(len(engine.search(str(media), "red", "photo", 0, "Any", report)), 1)

    def test_photo_transform(self) -> None:
        source = Image.new("RGBA", (100, 80), "red")
        result = render_image(source, [("rotate", 90), ("crop", (.1, .1, .9, .9))],
                              DEFAULTS.copy(), False, report)
        self.assertEqual(result.size, (64, 80))

    def test_audio_tempo_chain(self) -> None:
        self.assertIn("atempo=0.5", tempo_filters(.25))
        self.assertIn("atempo=2", tempo_filters(4))


if __name__ == "__main__":
    unittest.main()
