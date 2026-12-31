"""Atomic state storage for inbox.json, curated_meta.json and qc/status.json."""

from __future__ import annotations

import json
import os
from pathlib import Path

from .config import (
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
