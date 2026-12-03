"""Atomic state storage (inbox.json, curated_meta.json, qc/status.json) and SQLite FTS5 history index."""

from __future__ import annotations

import json
import os
import re
import sqlite3
from pathlib import Path

from .config import (
    HISTORY_DB_PATH,
    INBOX_PATH,
    META_PATH,
    QC_STATUS_PATH,
    ensure_dirs,
    now_iso,
)


def read_json(path: Path, default):
    if not path.exists():
        return default
    return json.loads(path.read_text(encoding="utf-8"))


def write_json_atomic(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def load_inbox() -> dict:
    ensure_dirs()
    return read_json(INBOX_PATH, {"updated_at": "", "items": {}})


def save_inbox(inbox: dict) -> None:
    inbox["updated_at"] = now_iso()
    write_json_atomic(INBOX_PATH, inbox)


def load_meta() -> dict:
    ensure_dirs()
    return read_json(META_PATH, {"updated_at": "", "items": {}})


def save_meta(meta: dict) -> None:
    meta["updated_at"] = now_iso()
    write_json_atomic(META_PATH, meta)


def load_qc_status() -> dict:
    ensure_dirs()
    return read_json(QC_STATUS_PATH, {"updated_at": "", "items": {}})


def save_qc_status(status: dict) -> None:
    status["updated_at"] = now_iso()
    write_json_atomic(QC_STATUS_PATH, status)


def _open_history_db() -> sqlite3.Connection:
    ensure_dirs()
    conn = sqlite3.connect(HISTORY_DB_PATH)
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS items (
            id TEXT PRIMARY KEY,
            title TEXT NOT NULL,
            source TEXT NOT NULL,
            category TEXT NOT NULL,
            entities TEXT NOT NULL,
            url TEXT NOT NULL,
            published_at TEXT NOT NULL,
            summary TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE VIRTUAL TABLE IF NOT EXISTS items_fts USING fts5(
            id UNINDEXED,
            title,
            entities,
            summary,
            tokenize='unicode61'
        )
        """
    )
    return conn


def upsert_history_item(
    *,
    item_id: str,
    title: str,
    source: str,
    category: str,
    entities: list[str],
    url: str,
    published_at: str,
    summary: str,
) -> None:
    conn = _open_history_db()
    try:
        ent_str = ", ".join(entities)
        with conn:
            conn.execute(
                """
                INSERT INTO items (id, title, source, category, entities, url, published_at, summary)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    title=excluded.title,
                    source=excluded.source,
                    category=excluded.category,
                    entities=excluded.entities,
                    url=excluded.url,
                    published_at=excluded.published_at,
                    summary=excluded.summary
                """,
                (item_id, title, source, category, ent_str, url, published_at, summary),
            )
            conn.execute("DELETE FROM items_fts WHERE id = ?", (item_id,))
            conn.execute(
                "INSERT INTO items_fts (id, title, entities, summary) VALUES (?, ?, ?, ?)",
                (item_id, title, ent_str, summary),
            )
    finally:
        conn.close()


def delete_history_item(item_id: str) -> None:
    if not HISTORY_DB_PATH.exists():
        return
    conn = _open_history_db()
    try:
        with conn:
            conn.execute("DELETE FROM items WHERE id = ?", (item_id,))
            conn.execute("DELETE FROM items_fts WHERE id = ?", (item_id,))
    finally:
        conn.close()


def search_history(terms: list[str], exclude_id: str = "", limit: int = 5) -> list[dict]:
    """Search previously published briefs for historical continuity on the same vendor/topic."""
    if not HISTORY_DB_PATH.exists():
        return []
    tokens: list[str] = []
    for t in terms:
        for tok in re.findall(r"[A-Za-z0-9_]{3,}|[\u4e00-\u9fff]{2,}", t or ""):
            low = tok.lower()
            if low not in tokens:
                tokens.append(low)
    if not tokens:
        return []

    query = " OR ".join(f'"{tok}"' for tok in tokens[:10])
    conn = _open_history_db()
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute(
            """
            SELECT i.id, i.title, i.source, i.category, i.entities, i.published_at, i.url,
                   substr(i.summary, 1, 360) AS excerpt
            FROM items_fts f
            JOIN items i ON i.id = f.id
            WHERE items_fts MATCH ? AND i.id != ?
            ORDER BY rank
            LIMIT ?
            """,
            (query, exclude_id, limit),
        ).fetchall()
        return [dict(r) for r in rows]
    except sqlite3.OperationalError:
        return []
    finally:
        conn.close()
