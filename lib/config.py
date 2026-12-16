"""Paths, environment loading, ID hashing, and text length classification."""

from __future__ import annotations

import hashlib
import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

REPO_ROOT = Path(__file__).resolve().parent.parent
CONFIG_DIR = REPO_ROOT / "config"
ROLES_DIR = REPO_ROOT / "roles"
CURATED_DIR = REPO_ROOT / "curated"
QC_DIR = REPO_ROOT / "qc"
QC_REPORTS_DIR = QC_DIR / "reports"
QC_ORIGINALS_DIR = QC_DIR / "originals"
SITE_DIR = REPO_ROOT / "site"
DATA_DIR = REPO_ROOT / "data"
TRACES_DIR = DATA_DIR / "traces"

FEEDS_PATH = CONFIG_DIR / "feeds.json"
CRITERIA_PATH = CONFIG_DIR / "criteria.md"
MODELS_PATH = CONFIG_DIR / "models.json"
ENV_PATH = REPO_ROOT / ".env"

INBOX_PATH = REPO_ROOT / "inbox.json"
META_PATH = REPO_ROOT / "curated_meta.json"
QC_STATUS_PATH = QC_DIR / "status.json"
HISTORY_DB_PATH = DATA_DIR / "history.db"

DEFAULT_SITE_URL = "https://forensics-os.github.io/brief/"

TRACKING_PARAMS = {
    "utm_source",
    "utm_medium",
    "utm_campaign",
    "utm_term",
    "utm_content",
    "utm_id",
    "fbclid",
    "gclid",
    "mc_cid",
    "mc_eid",
    "spm",
    "from",
    "isappinstalled",
}


def curated_summary_path(item_id: str) -> Path:
    return CURATED_DIR / f"{item_id}.txt"


def curated_transcript_path(item_id: str) -> Path:
    return CURATED_DIR / f"{item_id}.transcript.txt"


def curated_source_path(item_id: str) -> Path:
    return CURATED_DIR / f"{item_id}.source.txt"


def curated_images_dir(item_id: str) -> Path:
    return CURATED_DIR / f"{item_id}.images"


def load_curated_images(item_id: str) -> list[Path]:
    img_dir = curated_images_dir(item_id)
    if not img_dir.is_dir():
        return []
    exts = {".png", ".jpg", ".jpeg", ".webp"}
    return sorted(p for p in img_dir.iterdir() if p.is_file() and p.suffix.lower() in exts)


def qc_report_path(item_id: str) -> Path:
    return QC_REPORTS_DIR / f"{item_id}.json"


def qc_original_path(item_id: str) -> Path:
    return QC_ORIGINALS_DIR / f"{item_id}.md"


def load_dotenv(path: Path = ENV_PATH) -> None:
    """Load key=value pairs from .env without overriding existing process env."""
    if not path.exists():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = val


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def canonicalize_url(url: str) -> str:
    """Normalize URL before sha1 hashing so tracking parameters do not create duplicates."""
    url = url.strip()
    parsed = urlparse(url)
    scheme = (parsed.scheme or "https").lower()
    netloc = parsed.netloc.lower()
    path = parsed.path or "/"
    if path != "/" and path.endswith("/"):
        path = path.rstrip("/")
    kept_query = [
        (k, v)
        for k, v in parse_qsl(parsed.query, keep_blank_values=False)
        if k.lower() not in TRACKING_PARAMS
    ]
    kept_query.sort()
    query = urlencode(kept_query)
    return urlunparse((scheme, netloc, path, "", query, ""))


def make_item_id(url: str) -> str:
    """Deterministic 12-char item ID from sha1(canonical_url)."""
    canon = canonicalize_url(url)
    return hashlib.sha1(canon.encode("utf-8")).hexdigest()[:12]


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def sha256_file(path: Path) -> str:
    if not path.exists():
        return ""
    return hashlib.sha256(path.read_bytes()).hexdigest()


def ensure_dirs() -> None:
    CURATED_DIR.mkdir(parents=True, exist_ok=True)
    QC_REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    QC_ORIGINALS_DIR.mkdir(parents=True, exist_ok=True)
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    TRACES_DIR.mkdir(parents=True, exist_ok=True)


def load_models_config() -> dict:
    return json.loads(MODELS_PATH.read_text(encoding="utf-8"))


def load_feeds_config() -> list[dict]:
    load_dotenv()
    raw = json.loads(FEEDS_PATH.read_text(encoding="utf-8"))
    feeds = []
    for feed in raw.get("feeds", []):
        item = dict(feed)
        # Keep backward-compatible aliases so callers can read title/name and topic/category_hint
        if not item.get("title") and item.get("name"):
            item["title"] = item["name"]
        if not item.get("name") and item.get("title"):
            item["name"] = item["title"]
        if not item.get("topic") and item.get("category_hint"):
            item["topic"] = item["category_hint"]
        if not item.get("category_hint") and item.get("topic"):
            item["category_hint"] = item["topic"]
        feeds.append(item)
    return feeds


def analyze_text_stats(text: str) -> dict:
    cjk_chars = len(re.findall(r"[\u4e00-\u9fff]", text))
    latin_words = len(re.findall(r"\b[A-Za-z][A-Za-z0-9_-]*\b", text))
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", text.strip()) if p.strip()]
    if cjk_chars >= latin_words and cjk_chars >= 80:
        lang = "zh"
    elif latin_words > 0:
        lang = "en"
    else:
        lang = "unknown"
    return {
        "lang": lang,
        "cjk_chars": cjk_chars,
        "latin_words": latin_words,
        "paragraphs": len(paragraphs),
        "total_chars": len(text),
    }


def classify_length_tier(stats: dict, is_media: bool = False) -> dict:
    """Map source length to target summary character range (Chinese characters)."""
    cjk = stats["cjk_chars"]
    latin = stats["latin_words"]
    if is_media or cjk > 6000 or latin > 4000:
        return {
            "tier": "long",
            "label": "超长特稿/音视频",
            "target_min": 1500,
            "target_max": 2000,
            "hard_min": 1200,
            "hard_max": 2400,
        }
    if cjk >= 2500 or latin >= 1500:
        return {
            "tier": "medium",
            "label": "中长篇",
            "target_min": 1100,
            "target_max": 1800,
            "hard_min": 900,
            "hard_max": 2100,
        }
    return {
        "tier": "short",
        "label": "短篇",
        "target_min": 800,
        "target_max": 1100,
        "hard_min": 550,
        "hard_max": 1400,
    }


def count_chinese_body_chars(text: str) -> int:
    """Count Chinese characters plus alphanumeric tokens for summary length gating."""
    cjk = len(re.findall(r"[\u4e00-\u9fff]", text))
    nums_and_terms = len(re.findall(r"[A-Za-z0-9]+", text))
    return cjk + nums_and_terms
