from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from config import DATABASE


class MediaDatabase:
    def __init__(self, path: Path = DATABASE) -> None:
        self.path = path

    @contextmanager
    def connection(self) -> Iterator[sqlite3.Connection]:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.path, timeout=30)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("""CREATE TABLE IF NOT EXISTS media (
                root TEXT NOT NULL, path TEXT NOT NULL, kind TEXT NOT NULL,
                size INTEGER NOT NULL, mtime INTEGER NOT NULL, width INTEGER NOT NULL,
                height INTEGER NOT NULL, embedding BLOB NOT NULL,
                PRIMARY KEY(root, path))""")
            yield conn
            conn.commit()
        finally:
            conn.close()

    def signatures(self, root: Path) -> dict[str, tuple[int, int]]:
        with self.connection() as conn:
            return {r["path"]: (r["size"], r["mtime"]) for r in conn.execute(
                "SELECT path,size,mtime FROM media WHERE root=?", (str(root),))}

    def put(self, root: Path, rows: list[tuple]) -> None:
        with self.connection() as conn:
            conn.executemany("INSERT OR REPLACE INTO media VALUES (?,?,?,?,?,?,?,?)",
                             [(str(root), *row) for row in rows])

    def prune(self, root: Path, paths: set[str]) -> None:
        with self.connection() as conn:
            conn.executemany("DELETE FROM media WHERE root=? AND path=?",
                             [(str(root), p) for p in paths])

    def rows(self, root: Path) -> list[sqlite3.Row]:
        with self.connection() as conn:
            return conn.execute("SELECT * FROM media WHERE root=?", (str(root),)).fetchall()
