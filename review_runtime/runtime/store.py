from __future__ import annotations

import hashlib
import os
import sqlite3
from pathlib import Path


class ContentStore:
    def __init__(self, db_path: str | Path | None = None) -> None:
        if db_path is None:
            data_dir = Path(os.getenv("REVIEW_DATA_DIR", "./.review_data"))
            db_path = data_dir / "content.sqlite3"
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(self.db_path) as connection:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS contents (
                    ref_id TEXT PRIMARY KEY,
                    text TEXT NOT NULL
                )
                """
            )

    def put(self, text: str) -> str:
        ref_id = hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]
        with sqlite3.connect(self.db_path) as connection:
            connection.execute(
                "INSERT OR IGNORE INTO contents (ref_id, text) VALUES (?, ?)",
                (ref_id, text),
            )
        return ref_id

    def get(self, ref_id: str) -> str | None:
        with sqlite3.connect(self.db_path) as connection:
            row = connection.execute(
                "SELECT text FROM contents WHERE ref_id = ?", (ref_id,)
            ).fetchone()
        return None if row is None else row[0]
