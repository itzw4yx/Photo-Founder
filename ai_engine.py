from __future__ import annotations

import threading
from pathlib import Path
from typing import Callable

import numpy as np
from PIL import Image

from config import LOCAL_MODEL, MODEL_CACHE, media_kind
from database import MediaDatabase

Report = Callable[[float, str], None]


def sample_media(path: Path) -> tuple[int, int, list[Image.Image]]:
    kind = media_kind(path)
    if kind == "video":
        import cv2
        cap = cv2.VideoCapture(str(path))
        try:
            width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
            height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
            count = max(1, int(cap.get(cv2.CAP_PROP_FRAME_COUNT)))
            frames = []
            for position in sorted({0, count // 2, count - 1}):
                cap.set(cv2.CAP_PROP_POS_FRAMES, position)
                ok, frame = cap.read()
                if ok:
                    image = Image.fromarray(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))
                    image.thumbnail((256, 256))
                    frames.append(image)
            if not frames or width <= 0 or height <= 0:
                raise ValueError("Video frames could not be decoded")
            return width, height, frames
        finally:
            cap.release()
    with Image.open(path) as image:
        width, height = image.size
        count = getattr(image, "n_frames", 1) if kind == "gif" else 1
        frames = []
        for position in sorted({0, count // 2, count - 1}):
            image.seek(position)
            frame = image.convert("RGB")
            frame.thumbnail((256, 256))
            frames.append(frame)
        return width, height, frames


class AIEngine:
    def __init__(self, database: MediaDatabase | None = None) -> None:
        self.database = database or MediaDatabase()
        self.model = None
        self.lock = threading.Lock()

    def _load(self) -> None:
        if self.model is not None:
            return
        import torch
        from sentence_transformers import SentenceTransformer
        device = "cuda" if torch.cuda.is_available() else "cpu"
        if LOCAL_MODEL.is_dir() and any(LOCAL_MODEL.iterdir()):
            self.model = SentenceTransformer(str(LOCAL_MODEL), device=device, local_files_only=True)
        elif MODEL_CACHE.is_dir() and any(MODEL_CACHE.iterdir()):
            self.model = SentenceTransformer(str(MODEL_CACHE), device=device, local_files_only=True)
        else:
            self.model = SentenceTransformer("clip-ViT-B-32", device=device)
            MODEL_CACHE.parent.mkdir(parents=True, exist_ok=True)
            self.model.save(str(MODEL_CACHE))

    def encode(self, inputs: list) -> np.ndarray:
        with self.lock:
            self._load()
            return np.asarray(self.model.encode(inputs, batch_size=32, normalize_embeddings=True,
                                                show_progress_bar=False), dtype=np.float32)

    def index(self, folder: str, report: Report) -> dict[str, int]:
        root = Path(folder).resolve()
        if not root.is_dir():
            raise ValueError("Select an existing folder")
        previous = self.database.signatures(root)
        report(0, "Scanning files")
        paths = []
        def walk_error(error: OSError) -> None:
            raise error
        import os
        for directory, _, files in os.walk(root, onerror=walk_error):
            for name in files:
                path = Path(directory) / name
                if media_kind(path):
                    paths.append(path)
        seen = {str(p) for p in paths}
        changed = []
        for path in paths:
            try:
                stat = path.stat()
                if previous.get(str(path)) != (stat.st_size, stat.st_mtime_ns):
                    changed.append((path, stat.st_size, stat.st_mtime_ns))
            except OSError:
                continue
        done = failed = 0
        if changed:
            report(0, "Loading CLIP model")
            with self.lock:
                self._load()
        for offset in range(0, len(changed), 16):
            report(done / max(1, len(changed)), "Preparing media frames")
            batch, images = [], []
            for path, size, mtime in changed[offset:offset+16]:
                try:
                    width, height, frames = sample_media(path)
                    batch.append((path, size, mtime, width, height, len(frames)))
                    images.extend(frames)
                except (OSError, ValueError):
                    failed += 1
                    done += 1
            vectors = self.encode(images) if images else []
            rows, cursor = [], 0
            for path, size, mtime, width, height, count in batch:
                vector = np.asarray(vectors[cursor:cursor+count]).mean(axis=0)
                cursor += count
                vector /= max(float(np.linalg.norm(vector)), 1e-12)
                rows.append((str(path), media_kind(path), size, mtime, width, height,
                             vector.astype(np.float16).tobytes()))
                done += 1
            if rows:
                self.database.put(root, rows)
        report(1, "Finishing index")
        self.database.prune(root, set(previous) - seen)
        return {"processed": done, "failed": failed, "total": len(paths)}

    def search(self, folder: str, query: str, kind: str, pixels: int, aspect: str,
               report: Report) -> list[dict]:
        report(0, "Searching local index")
        rows = self.database.rows(Path(folder).resolve())
        vector = self.encode([query])[0] if query.strip() else None
        results = []
        for row in rows:
            if kind != "all" and row["kind"] != kind:
                continue
            w, h = row["width"], row["height"]
            if w * h < pixels or not Path(row["path"]).is_file():
                continue
            if aspect == "Landscape" and w <= h or aspect == "Portrait" and h <= w or aspect == "Square" and w != h:
                continue
            embedding = np.frombuffer(row["embedding"], dtype=np.float16).astype(np.float32)
            score = float(np.dot(embedding, vector)) if vector is not None and embedding.shape == vector.shape else 0
            results.append((score, dict(row)))
        results.sort(key=lambda pair: -pair[0])
        report(1, "Search complete")
        return [row for _, row in results]
