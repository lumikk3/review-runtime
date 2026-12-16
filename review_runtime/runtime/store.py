from __future__ import annotations

import hashlib
import json
import os
import sqlite3
from contextlib import closing
from pathlib import Path

from review_runtime.models import ToolResult


class ContentStore:
    def __init__(self, db_path: str | Path | None = None) -> None:
        if db_path is None:
            data_dir = Path(os.getenv("REVIEW_DATA_DIR", "./.review_data"))
            db_path = data_dir / "content.sqlite3"
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.db_path)) as connection, connection:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS contents (
                    ref_id TEXT PRIMARY KEY,
                    text TEXT NOT NULL
                )
                """
            )
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS applied_ops (
                    op_id TEXT PRIMARY KEY,
                    result TEXT NOT NULL
                )
                """
            )

    def put(self, text: str) -> str:
        ref_id = hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]
        with closing(sqlite3.connect(self.db_path)) as connection, connection:
            connection.execute(
                "INSERT OR IGNORE INTO contents (ref_id, text) VALUES (?, ?)",
                (ref_id, text),
            )
        return ref_id

    def get(self, ref_id: str) -> str | None:
        with closing(sqlite3.connect(self.db_path)) as connection, connection:
            row = connection.execute(
                "SELECT text FROM contents WHERE ref_id = ?", (ref_id,)
            ).fetchone()
        return None if row is None else row[0]

    def get_applied_op(self, op_id: str) -> ToolResult | None:
        with closing(sqlite3.connect(self.db_path)) as connection, connection:
            row = connection.execute(
                "SELECT result FROM applied_ops WHERE op_id = ?", (op_id,)
            ).fetchone()
        return None if row is None else ToolResult(**json.loads(row[0]))

    def put_applied_op(self, op_id: str, result: ToolResult) -> None:
        payload = json.dumps({
            "ok": result.ok,
            "content": result.content,
            "truncated": result.truncated,
            "full_size": result.full_size,
            "ref_id": result.ref_id,
            "error": result.error,
        }, ensure_ascii=False, sort_keys=True)
        with closing(sqlite3.connect(self.db_path)) as connection, connection:
            connection.execute(
                "INSERT OR IGNORE INTO applied_ops (op_id, result) VALUES (?, ?)",
                (op_id, payload),
            )
