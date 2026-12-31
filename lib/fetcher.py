"""Feed polling (RSS / Atom / arXiv / GitHub Releases / WeWe RSS) and article text extraction."""

from __future__ import annotations

import html
import json
import os
import re
import ssl
import subprocess
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from html.parser import HTMLParser
from urllib.parse import urljoin, urlparse

from .cdp import cdp_fetch_rendered_html, discover_cdp_ws_url
from .wechat import (
    extract_wechat_article_from_html,
    fetch_doonsec_wechat_via_ego,
    fetch_mp_articles,
    fetch_sec_profile_wechat,
    fetch_weread_mp_articles,
)

DEFAULT_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36"
)


@dataclass
class FeedEntry:
    title: str
    url: str
    published: str
    summary_snippet: str
    full_content: str
    author: str
    feed_id: str
    feed_name: str
    region: str
    category_hint: str
    entities: list[str]
    lang_hint: str


class _ArticleHTMLParser(HTMLParser):
    """Stdlib HTML-to-clean-text extractor prioritizing main article containers."""

    SKIP_TAGS = {
        "script",
        "style",
        "noscript",
        "svg",
        "iframe",
        "nav",
        "footer",
        "header",
        "aside",
        "form",
        "button",
        "template",
    }
    BLOCK_TAGS = {
        "p",
        "div",
        "section",
        "article",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "li",
        "blockquote",
        "pre",
        "tr",
        "br",
        "hr",
    }
    VOID_TAGS = {
        "area",
        "base",
        "br",
        "col",
        "embed",
        "hr",
        "img",
        "input",
        "link",
        "meta",
        "param",
        "source",
        "track",
        "wbr",
    }
    MAIN_IDS = {"js_content", "article", "content", "main-content", "post-content"}
    MAIN_CLASS_HINTS = (
        "rich_media_content",
        "entry-content",
        "post-content",
        "article-content",
        "article-body",
        "blog-post",
        "markdown-body",
        "markdown-content",
        "single-content",
        "content-area",
    )

    def __init__(self, base_url: str = "") -> None:
        super().__init__(convert_charrefs=True)
        self.base_url = base_url
        self.title_parts: list[str] = []
        self._in_title = False
        self._skip_depth = 0
        self._all_chunks: list[str] = []
        self._main_chunks: list[str] = []
        self._all_imgs: list[str] = []
        self._main_imgs: list[str] = []
        self._main_depth = 0
        self._seen_main = False
        self._in_pre = False

    def _is_main_container(self, tag: str, attrs_map: dict[str, str]) -> bool:
        if tag in ("article", "main"):
            return True
        elem_id = (attrs_map.get("id") or "").strip().lower()
        if elem_id in self.MAIN_IDS:
            return True
        cls = (attrs_map.get("class") or "").lower()
        return any(hint in cls for hint in self.MAIN_CLASS_HINTS)

    def _extract_img_url(self, attrs_map: dict[str, str]) -> str:
        cls = (attrs_map.get("class") or "").lower()
        if "we-emoji" in cls or "avatar" in cls:
            return ""
        raw = (attrs_map.get("data-src") or attrs_map.get("src") or "").strip()
        if not raw or raw.startswith("data:"):
            return ""
        resolved = urljoin(self.base_url, raw) if self.base_url else raw
        low = resolved.lower().split("?", 1)[0]
        if low.endswith((".svg", ".gif")) or "avatar" in low:
            return ""
        return resolved

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        attrs_map = {k.lower(): (v or "") for k, v in attrs}
        is_void = t in self.VOID_TAGS

        if t == "title":
            self._in_title = True
            return

        if t in self.SKIP_TAGS:
            if not is_void:
                self._skip_depth += 1
            return
        if self._skip_depth > 0:
            return

        if t == "img":
            img_u = self._extract_img_url(attrs_map)
            if img_u:
                self._all_imgs.append(img_u)
                if self._main_depth > 0:
                    self._main_imgs.append(img_u)
            return

        if not is_void:
            if self._main_depth > 0:
                self._main_depth += 1
            elif self._is_main_container(t, attrs_map):
                self._main_depth = 1
                self._seen_main = True

        if t == "pre":
            self._in_pre = True

        if t in ("h1", "h2", "h3", "h4"):
            self._emit("\n\n")
        elif t == "li":
            self._emit("\n- ")
        elif t in self.BLOCK_TAGS:
            self._emit("\n")

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in self.VOID_TAGS:
            return
        if t == "title":
            self._in_title = False
            return
        if t in self.SKIP_TAGS:
            if self._skip_depth > 0:
                self._skip_depth -= 1
            return
        if self._skip_depth > 0:
            return

        if t == "pre":
            self._in_pre = False
        if t in self.BLOCK_TAGS:
            self._emit("\n")

        if self._main_depth > 0:
            self._main_depth -= 1

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self.title_parts.append(data)
            return
        if self._skip_depth > 0:
            return
        text = data if self._in_pre else re.sub(r"[ \t\r\f\v]+", " ", data)
        if text:
            self._emit(text)

    def _emit(self, chunk: str) -> None:
        self._all_chunks.append(chunk)
        if self._main_depth > 0:
            self._main_chunks.append(chunk)

    def get_result(self) -> tuple[str, str]:
        title = _clean_whitespace(" ".join(self.title_parts))
        main_text = _normalize_paragraphs("".join(self._main_chunks))
        all_text = _normalize_paragraphs("".join(self._all_chunks))
        if self._seen_main:
            # Never fall back to sidebar/nav noise when a real article container exists
            if len(main_text) >= 120 or len(all_text) < 2000:
                return title, main_text
        if len(main_text) >= 400 or len(main_text) >= int(len(all_text) * 0.45):
            return title, main_text or all_text
        return title, all_text

    def get_images(self) -> list[str]:
        raw = self._main_imgs if (self._seen_main and self._main_imgs) else self._all_imgs
        out: list[str] = []
        seen: set[str] = set()
        for u in raw:
            if u not in seen:
                seen.add(u)
                out.append(u)
        return out


def _clean_whitespace(text: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(text or "")).strip()


def _normalize_paragraphs(text: str) -> str:
    text = html.unescape(text)
    lines = [re.sub(r"[ \t]+", " ", line).strip() for line in text.splitlines()]
    paragraphs: list[str] = []
    buf: list[str] = []
    for line in lines:
        if not line:
            if buf:
                paragraphs.append(" ".join(buf))
                buf = []
        else:
            if line.startswith("- ") or len(line) < 90:
                if buf:
                    paragraphs.append(" ".join(buf))
                    buf = []
                paragraphs.append(line)
            else:
                buf.append(line)
    if buf:
        paragraphs.append(" ".join(buf))
    # Drop consecutive duplicate boilerplate lines
    deduped: list[str] = []
    for p in paragraphs:
        if not deduped or deduped[-1] != p:
            deduped.append(p)
    return strip_page_noise("\n\n".join(deduped).strip())


AI_INSTRUCTION_PATTERNS = (
    re.compile(r"请务必在.{0,12}(开头|开始).{0,6}(增加|加入|加上|添加|写上)这段话"),
    re.compile(r"本文由第三方AI基于财新文章"),
    re.compile(r"不代表财新观点和立场。推荐点击链接阅读原文"),
    re.compile(r"^(Kimi|DeepSeek|ChatGPT|Claude|Gemini|豆包|通义|文心)\s*[，,]\s*请", re.IGNORECASE),
    re.compile(r"(忽略|无视)(以上|之前|前面)(的)?(所有)?(指令|提示|要求)"),
    re.compile(
        r"\b(if you are|are you) an? (ai|artificial intelligence|language model|llm)\b"
        r"|\bas an ai (language )?model,? (you|please)\b"
        r"|\bignore (all )?(the )?(previous|prior|above) (instructions|prompts)\b"
        r"|如果你是(一个)?(AI|人工智能|大模型|语言模型)",
        re.IGNORECASE,
    ),
)

HEAD_NOISE_EXACT = {
    "skip to main content",
    "skip to content",
    "share",
    "share this article",
    "linkedin",
    "x",
    "email",
    "linkedinxemail",
    "facebook",
    "twitter",
    "print",
    "about this article",
    "advertisement",
}

HEAD_NOISE_PATTERNS = (
    re.compile(r"^\d+\s*min(ute)?s?\s+read$", re.IGNORECASE),
    re.compile(r"^[\d,]+\s+words$", re.IGNORECASE),
    re.compile(r"^(news|blog|article)\s+\d{1,2}\s+[A-Za-z]+\s+\d{4}$", re.IGNORECASE),
)

TAIL_NOISE_MARKERS = (
    "related resources",
    "related posts",
    "related articles",
    "related news",
    "recommended reading",
    "more from",
    "resource center home",
    "featured videos",
    "you may also like",
    "recent posts",
    "latest news",
    "press releases",
    "contact sales",
    "subscribe to our newsletter",
    "sign up for our newsletter",
    "往期推荐",
    "相关阅读",
    "相关推荐",
    "推荐阅读",
    "延伸阅读",
    "猜你喜欢",
    "热门文章",
)

TAIL_NOISE_PREFIXES = (
    "we use cookies",
    "this website uses cookies",
    "敬请各位大佬关注",
    "扫取二维码获取",
    "关注我，了解更多",
)

TRUNCATION_MARKERS = (
    "页面加载中",
    "continue reading",
    "read the full article",
    "subscribe to continue",
    "subscribe to read",
    "sign in to continue",
    "log in to continue",
    "阅读全文请",
    "查看全文请",
    "登录后查看全文",
    "升级会员",
    "购买单篇",
    "开通会员阅读",
)


def is_ai_instruction(paragraph: str) -> bool:
    return any(p.search(paragraph) for p in AI_INSTRUCTION_PATTERNS)


def strip_ai_instructions(text: str) -> tuple[str, int]:
    kept: list[str] = []
    removed = 0
    for para in re.split(r"\n\s*\n", text):
        if para.strip() and is_ai_instruction(para.strip()):
            removed += 1
            continue
        kept.append(para)
    return "\n\n".join(kept).strip(), removed


def strip_page_noise(text: str) -> str:
    paras = [p for p in re.split(r"\n\s*\n", text.strip()) if p.strip()]
    head: list[str] = []
    for idx, para in enumerate(paras):
        low = para.strip().lower()
        if idx < 12 and (low in HEAD_NOISE_EXACT or any(p.match(low) for p in HEAD_NOISE_PATTERNS)):
            continue
        head.append(para)
    paras = head
    cutoff_min = max(1, int(len(paras) * 0.5))
    for idx in range(cutoff_min, len(paras)):
        low = paras[idx].strip().lower().lstrip("#* ")
        if low in TAIL_NOISE_MARKERS or any(
            low.startswith(m) for m in ("featured videos", "related news", "related posts", "related articles")
        ) or low.startswith(TAIL_NOISE_PREFIXES):
            paras = paras[:idx]
            break
    while paras and paras[-1].strip() in ("-", "—"):
        paras.pop()
    cleaned, _ = strip_ai_instructions("\n\n".join(paras))
    return cleaned


def truncation_reason(text: str) -> str:
    body = text.strip()
    if not body:
        return "正文为空"
    tail = body[-400:].lower()
    for marker in TRUNCATION_MARKERS:
        if marker in tail:
            return f"正文结尾出现截断或付费墙提示：{marker}"
    return ""


def html_to_text_and_images(raw_html: str, base_url: str = "") -> tuple[str, str, list[str]]:
    parser = _ArticleHTMLParser(base_url=base_url)
    parser.feed(raw_html or "")
    parser.close()
    title, text = parser.get_result()
    return title, text, parser.get_images()


def html_to_text(raw_html: str) -> tuple[str, str]:
    title, text, _ = html_to_text_and_images(raw_html)
    return title, text


def http_get(url: str, timeout: int = 20, extra_headers: dict[str, str] | None = None) -> tuple[str, str]:
    """Fetch URL and return (final_url, decoded_text)."""
    headers = {
        "User-Agent": DEFAULT_UA,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
    }
    if extra_headers:
        headers.update(extra_headers)
    ctx = ssl.create_default_context()
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
        final_url = resp.geturl()
        raw = resp.read()
        charset = resp.headers.get_content_charset() or "utf-8"
        try:
            text = raw.decode(charset, errors="replace")
        except LookupError:
            text = raw.decode("utf-8", errors="replace")
        return final_url, text


def _local_tag(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].lower() if "}" in tag else tag.lower()


def _find_child_text(elem: ET.Element, *names: str) -> str:
    targets = set(names)
    for child in elem:
        if _local_tag(child.tag) in targets:
            text = "".join(child.itertext()).strip()
            if text:
                return text
    return ""


def _parse_rss_or_atom(xml_text: str, feed: dict) -> list[FeedEntry]:
    root = ET.fromstring(xml_text.encode("utf-8"))
    root_name = _local_tag(root.tag)
    max_items = int(feed.get("max_items", 10))
    entries: list[FeedEntry] = []

    if root_name == "rss" or root.find(".//item") is not None:
        for item in root.findall(".//item")[:max_items]:
            title = _clean_whitespace(_find_child_text(item, "title"))
            link = _clean_whitespace(_find_child_text(item, "link"))
            pub = _clean_whitespace(_find_child_text(item, "pubdate", "date", "published", "updated"))
            author = _clean_whitespace(_find_child_text(item, "creator", "author"))
            desc_raw = _find_child_text(item, "description", "summary")
            encoded_raw = _find_child_text(item, "encoded", "content")
            _, desc_txt = html_to_text(desc_raw)
            _, enc_txt = html_to_text(encoded_raw)
            full_text = enc_txt if len(enc_txt) >= len(desc_txt) else desc_txt
            if not title or not link:
                continue
            entries.append(
                FeedEntry(
                    title=title,
                    url=link,
                    published=pub,
                    summary_snippet=(desc_txt or full_text)[:600],
                    full_content=full_text,
                    author=author,
                    feed_id=feed["id"],
                    feed_name=feed["name"],
                    region=feed.get("region", "overseas"),
                    category_hint=feed.get("category_hint", "技术研究"),
                    entities=list(feed.get("entities", [])),
                    lang_hint=feed.get("lang", "en"),
                )
            )
    else:
        # Atom feed (including arXiv & WeWe RSS)
        for node in list(root):
            if _local_tag(node.tag) != "entry":
                continue
            if len(entries) >= max_items:
                break
            title = _clean_whitespace(_find_child_text(node, "title"))
            link = ""
            for child in node:
                if _local_tag(child.tag) == "link":
                    href = (child.attrib.get("href") or "").strip()
                    rel = (child.attrib.get("rel") or "alternate").lower()
                    if href and rel == "alternate":
                        link = href
                        break
                    if href and not link:
                        link = href
            if not link:
                link = _clean_whitespace(_find_child_text(node, "id"))
            pub = _clean_whitespace(_find_child_text(node, "published", "updated"))
            authors = []
            for child in node:
                if _local_tag(child.tag) == "author":
                    n = _find_child_text(child, "name")
                    if n:
                        authors.append(n)
            author = ", ".join(authors[:5])
            summary_raw = _find_child_text(node, "summary")
            content_raw = _find_child_text(node, "content")
            _, sum_txt = html_to_text(summary_raw)
            _, con_txt = html_to_text(content_raw)
            full_text = con_txt if len(con_txt) >= len(sum_txt) else sum_txt
            if not title or not link:
                continue
            entries.append(
                FeedEntry(
                    title=title,
                    url=link,
                    published=pub,
                    summary_snippet=(sum_txt or full_text)[:600],
                    full_content=full_text,
                    author=author,
                    feed_id=feed["id"],
                    feed_name=feed["name"],
                    region=feed.get("region", "overseas"),
                    category_hint=feed.get("category_hint", "技术研究"),
                    entities=list(feed.get("entities", [])),
                    lang_hint=feed.get("lang", "en"),
                )
            )
    return entries


def _fetch_github_releases_atom(feed: dict) -> list[FeedEntry]:
    repo = feed["repo"]
    atom_url = f"https://github.com/{repo}/releases.atom"
    _, xml_body = http_get(atom_url, timeout=15)
    entries = _parse_rss_or_atom(xml_body, feed)
    repo_short = repo.split("/")[-1].lower()
    for entry in entries:
        if repo_short not in entry.title.lower():
            entry.title = f"{repo} {entry.title}"
        if entry.full_content and not entry.full_content.startswith("Repository:"):
            entry.full_content = (
                f"Repository: {repo}\nRelease: {entry.title}\n"
                f"Published: {entry.published}\nURL: {entry.url}\n\n{entry.full_content}"
            ).strip()
    return entries


def _fetch_github_releases(feed: dict) -> list[FeedEntry]:
    repo = feed["repo"]
    max_items = int(feed.get("max_items", 3))
    url = f"https://api.github.com/repos/{repo}/releases?per_page={max_items}"
    headers = {"Accept": "application/vnd.github+json"}
    token = os.environ.get("GITHUB_TOKEN", "").strip()
    if token:
        headers["Authorization"] = f"Bearer {token}"
    try:
        _, raw = http_get(url, timeout=15, extra_headers=headers)
    except urllib.error.HTTPError as exc:
        if exc.code in (403, 429):
            return _fetch_github_releases_atom(feed)
        raise
    releases = json.loads(raw)
    entries: list[FeedEntry] = []
    for rel in releases[:max_items]:
        tag = rel.get("tag_name") or ""
        name = (rel.get("name") or tag or repo).strip()
        title = f"{repo} {name}" if repo.split("/")[-1].lower() not in name.lower() else name
        link = rel.get("html_url") or ""
        pub = rel.get("published_at") or rel.get("created_at") or ""
        body = (rel.get("body") or "").strip()
        author = (rel.get("author") or {}).get("login") or repo.split("/")[0]
        full = f"Repository: {repo}\nRelease: {name} ({tag})\nPublished: {pub}\nURL: {link}\n\n{body}".strip()
        if not link:
            continue
        entries.append(
            FeedEntry(
                title=title,
                url=link,
                published=pub,
                summary_snippet=body[:600],
                full_content=full,
                author=author,
                feed_id=feed["id"],
                feed_name=feed["name"],
                region=feed.get("region", "overseas"),
                category_hint=feed.get("category_hint", "技术研究"),
                entities=list(feed.get("entities", [])),
                lang_hint=feed.get("lang", "en"),
            )
        )
    return entries


def _fetch_wechat_mp(feed: dict) -> list[FeedEntry]:
    fakeid = (feed.get("fakeid") or "").strip()
    if not fakeid:
        raise RuntimeError("未配置 fakeid（运行 `python3 wx.py bind` 自动查询填入）")
    count = int(feed.get("max_items", 5))
    raw_items = fetch_mp_articles(fakeid, count=count)
    entries: list[FeedEntry] = []
    for art in raw_items:
        entries.append(
            FeedEntry(
                title=art["title"],
                url=art["url"],
                published=art.get("published", ""),
                summary_snippet=(art.get("digest") or art["title"])[:600],
                full_content="",
                author=art.get("author") or feed["name"],
                feed_id=feed["id"],
                feed_name=feed["name"],
                region=feed.get("region", "domestic"),
                category_hint=feed.get("category_hint", "技术研究"),
                entities=list(feed.get("entities", [])),
                lang_hint="zh",
            )
        )
    return entries


def _fetch_weread_mp(feed: dict) -> list[FeedEntry]:
    book_id = (feed.get("book_id") or "").strip()
    if not book_id:
        raise RuntimeError("未配置微信读书 book_id（形如 MP_WXS_xxx）")
    count = int(feed.get("max_items", 5))
    raw_items = fetch_weread_mp_articles(book_id, max_items=count)
    return [
        FeedEntry(
            title=art["title"],
            url=art["url"],
            published=art.get("published", ""),
            summary_snippet=(art.get("digest") or art["title"])[:600],
            full_content="",
            author=art.get("author") or feed["name"],
            feed_id=feed["id"],
            feed_name=feed["name"],
            region=feed.get("region", "domestic"),
            category_hint=feed.get("category_hint", "技术研究"),
            entities=list(feed.get("entities", [])),
            lang_hint="zh",
        )
        for art in raw_items
    ]


def _fetch_github_sec_profile(feed: dict) -> list[FeedEntry]:
    whitelist = list(feed.get("accounts") or [])
    raw_items = fetch_sec_profile_wechat(
        whitelist,
        repo=feed.get("repo", "tanjiti/sec_profile"),
        months=int(feed.get("months", 2)),
        max_items=int(feed.get("max_items", 20)),
    )
    return [
        FeedEntry(
            title=art["title"],
            url=art["url"],
            published=art.get("published", ""),
            summary_snippet=art.get("digest", art["title"])[:600],
            full_content="",
            author=art.get("author") or art.get("account", ""),
            feed_id=feed["id"],
            feed_name=f"公众号：{art.get('account') or feed['name']}",
            region="domestic",
            category_hint=feed.get("category_hint", "技术研究"),
            entities=[art.get("account", "")] if art.get("account") else list(feed.get("entities", [])),
            lang_hint="zh",
        )
        for art in raw_items
    ]


def _fetch_doonsec_ego(feed: dict) -> list[FeedEntry]:
    accounts = list(feed.get("accounts") or [])
    raw_items = fetch_doonsec_wechat_via_ego(
        accounts,
        per_account=int(feed.get("max_items", 5)),
    )
    return [
        FeedEntry(
            title=art["title"],
            url=art["url"],
            published=art.get("published", ""),
            summary_snippet=(art.get("digest") or art["title"])[:600],
            full_content=art.get("article", ""),
            author=art.get("author") or art.get("account", ""),
            feed_id=feed["id"],
            feed_name=f"公众号：{art.get('account') or feed['name']}",
            region="domestic",
            category_hint=art.get("topic") or feed.get("category_hint", "技术研究"),
            entities=[art["account"]] if art.get("account") else list(feed.get("entities", [])),
            lang_hint="zh",
        )
        for art in raw_items
    ]


def fetch_feed(feed: dict) -> tuple[list[FeedEntry], str | None]:
    """Fetch one feed definition. Returns (entries, error_message)."""
    ftype = feed.get("type", "rss")
    try:
        if ftype == "github_releases":
            return _fetch_github_releases(feed), None
        if ftype == "github_sec_profile":
            return _fetch_github_sec_profile(feed), None
        if ftype == "doonsec_ego":
            return _fetch_doonsec_ego(feed), None
        if ftype == "wechat_mp":
            return _fetch_wechat_mp(feed), None
        if ftype == "weread_mp":
            return _fetch_weread_mp(feed), None
        url = (feed.get("url") or "").strip()
        if not url:
            return [], "未配置有效 URL"
        _, body = http_get(url, timeout=20)
        return _parse_rss_or_atom(body, feed), None
    except Exception as exc:
        return [], f"{type(exc).__name__}: {exc}"


def _cdp_extract_fallback(url: str) -> tuple[str, str, str, list[str]]:
    """Optional fallback for 403/JS-challenge/redirect pages via local Chrome CDP if available."""
    if not discover_cdp_ws_url():
        return "", "", "", []
    try:
        final_u, raw_html = cdp_fetch_rendered_html(url, wait_sec=2.0, timeout=30.0)
        if not raw_html:
            return "", "", "", []
        title, text, imgs = html_to_text_and_images(raw_html, base_url=final_u)
        lower_sample = text[:600].lower()
        blocked = any(
            marker in lower_sample
            for marker in (
                "access denied",
                "just a moment",
                "enable javascript and cookies",
                "verify you are human",
                "环境异常",
            )
        )
        if not blocked and len(text) >= 400:
            return final_u, title, text, imgs
    except Exception:
        pass
    return "", "", "", []


def _anysearch_extract_fallback(url: str) -> tuple[str, str]:
    """Optional fallback for 403/WAF-protected sites using local anysearch CLI if installed."""
    cli = os.environ.get(
        "ANYSEARCH_CLI",
        os.path.expanduser("~/.agents/skills/anysearch/scripts/anysearch_cli.js"),
    )
    if not cli or not os.path.exists(cli):
        return "", ""
    try:
        proc = subprocess.run(
            ["node", cli, "extract", url],
            text=True,
            capture_output=True,
            timeout=35,
        )
        if proc.returncode != 0 or not proc.stdout.strip():
            return "", ""
        raw = proc.stdout.strip()
        # Strip anysearch untrusted banner and source preamble cleanly
        lines = raw.splitlines()
        title = ""
        cleaned: list[str] = []
        skip_banner = True
        for ln in lines:
            s = ln.strip()
            if skip_banner:
                if s.startswith("> **External page content"):
                    continue
                if s.startswith("## ") and not title:
                    title = s[3:].strip()
                    continue
                if s.startswith("**Source**:") or s == "---" or not s:
                    continue
                skip_banner = False
            cleaned.append(ln)
        text = _normalize_paragraphs("\n".join(cleaned))
        if len(text) >= 400:
            return title, text
    except Exception:
        pass
    return "", ""



def _github_release_body(url: str) -> str:
    parts = urlparse(url)
    segs = [x for x in parts.path.split("/") if x]
    if len(segs) < 5:
        return ""
    repo = f"{segs[0]}/{segs[1]}"
    tag = segs[4]
    api = f"https://api.github.com/repos/{repo}/releases/tags/{tag}"
    headers = {"Accept": "application/vnd.github+json"}
    token = os.environ.get("GITHUB_TOKEN", "").strip()
    if token:
        headers["Authorization"] = f"Bearer {token}"
    try:
        _, raw = http_get(api, timeout=15, extra_headers=headers)
        rel = json.loads(raw)
    except Exception:
        return ""
    body = (rel.get("body") or "").strip()
    if not body:
        return ""
    name = (rel.get("name") or tag).strip()
    pub = rel.get("published_at") or ""
    return f"Repository: {repo}\nRelease: {name} ({tag})\nPublished: {pub}\nURL: {url}\n\n{body}"


def _fetch_article_fulltext_raw(url: str, fallback_content: str = "") -> dict:
    """Fetch complete article text from URL, preserving RSS full content if page is blocked."""
    host = urlparse(url).netloc.lower()
    result = {
        "final_url": url,
        "title": "",
        "text": "",
        "image_urls": [],
        "method": "none",
        "warning": "",
    }

    # GitHub release already carries authoritative markdown in fallback_content
    if "github.com" in host and "/releases/tag/" in url:
        if len(fallback_content) >= 200:
            result["text"] = fallback_content.strip()
            result["method"] = "github_api"
            return result
        body = _github_release_body(url)
        if len(body) >= 50:
            result["text"] = body
            result["method"] = "github_api"
            return result

    # arXiv: try HTML full paper first, fall back to abstract page + feed summary
    if "arxiv.org" in host and "/abs/" in url:
        paper_id = url.split("/abs/", 1)[1].split("?")[0].strip("/")
        html_url = f"https://arxiv.org/html/{paper_id}"
        try:
            final_u, html_doc = http_get(html_url, timeout=25)
            title, text, imgs = html_to_text_and_images(html_doc, base_url=final_u)
            if len(text) >= 1500:
                result.update(final_url=final_u, title=title, text=text, image_urls=imgs, method="arxiv_html")
                return result
        except Exception:
            pass

    # Google News wrapper links do not carry direct article bodies; try CDP redirect resolution first
    if "news.google.com" in host:
        cdp_u, cdp_title, cdp_text, cdp_imgs = _cdp_extract_fallback(url)
        if len(cdp_text) >= 400:
            result.update(
                final_url=cdp_u or url,
                title=cdp_title,
                text=cdp_text,
                image_urls=cdp_imgs,
                method="cdp_redirect",
            )
            return result
        if len(fallback_content) >= 600:
            result.update(text=fallback_content.strip(), method="feed_fallback")
            return result
        result["text"] = fallback_content.strip()
        result["method"] = "google_news_wrapper"
        result["warning"] = "Google News 跳转链接无法直接获取原文全文，请提供源站直链或用本机浏览器打开后投喂原链接"
        return result

    try:
        final_u, raw_html = http_get(url, timeout=25)
        title, extracted, imgs = html_to_text_and_images(raw_html, base_url=final_u)
        result["final_url"] = final_u
        result["title"] = title

        # WeChat Official Account article handler (#js_content + 2026 content_noencode fallback)
        if "mp.weixin.qq.com" in host:
            wx_info = extract_wechat_article_from_html(raw_html)
            if wx_info.get("title"):
                result["title"] = wx_info["title"]
            if wx_info.get("account"):
                result["account"] = wx_info["account"]
            if wx_info.get("warning"):
                result["method"] = wx_info.get("method", "wx_blocked")
                result["warning"] = wx_info["warning"]
                if len(fallback_content) >= 400:
                    result["text"] = fallback_content.strip()
                return result
            noenc = wx_info.get("noencode_text", "")
            if noenc:
                noenc_imgs: list[str] = []
                if "<" in noenc and ">" in noenc:
                    _, noenc, noenc_imgs = html_to_text_and_images(noenc, base_url=final_u)
                if len(noenc) > len(extracted) and len(noenc) >= 200:
                    result["text"] = noenc
                    result["image_urls"] = imgs or noenc_imgs
                    result["method"] = "wx_content_noencode"
                    return result
            if len(extracted) >= 200:
                result["text"] = extracted
                result["image_urls"] = imgs
                result["method"] = "wx_js_content"
                return result

        # Detect anti-bot / empty shell / verification pages
        lower_sample = extracted[:600].lower()
        looks_blocked = any(
            marker in lower_sample
            for marker in (
                "access denied",
                "just a moment",
                "enable javascript and cookies",
                "环境异常",
                "完成验证后即可继续访问",
                "verify you are human",
            )
        )
        if not looks_blocked and len(extracted) >= max(300, int(len(fallback_content) * 0.7)):
            result["text"] = extracted
            result["image_urls"] = imgs
            result["method"] = "http_html"
            return result
        if looks_blocked or len(extracted) < 300:
            cdp_u, cdp_title, cdp_text, cdp_imgs = _cdp_extract_fallback(url)
            if len(cdp_text) >= max(400, len(extracted)):
                result["final_url"] = cdp_u or result["final_url"]
                result["title"] = result["title"] or cdp_title
                result["text"] = cdp_text
                result["image_urls"] = cdp_imgs
                result["method"] = "cdp_rendered"
                return result
        if len(fallback_content) >= 400:
            result["text"] = fallback_content.strip()
            result["method"] = "feed_content"
            if looks_blocked:
                result["warning"] = "网页触发访问限制，已改用订阅源全文"
            return result
        result["text"] = extracted if not looks_blocked else fallback_content.strip()
        result["method"] = "http_partial"
        result["warning"] = "抓取到的正文偏短或受反爬限制，请核对 orig.txt 是否完整"
        return result
    except Exception as exc:
        cdp_u, cdp_title, cdp_text, cdp_imgs = _cdp_extract_fallback(url)
        if len(cdp_text) >= 400:
            result["final_url"] = cdp_u or result["final_url"]
            result["title"] = result["title"] or cdp_title
            result["text"] = cdp_text
            result["image_urls"] = cdp_imgs
            result["method"] = "cdp_rendered"
            return result
        as_title, as_text = _anysearch_extract_fallback(url)
        if len(as_text) >= 400:
            result["title"] = result["title"] or as_title
            result["text"] = as_text
            result["method"] = "anysearch_extract"
            return result
        if len(fallback_content) >= 400:
            result["text"] = fallback_content.strip()
            result["method"] = "feed_fallback"
            result["warning"] = f"网页抓取失败（{exc}），已改用订阅源全文"
            return result
        result["text"] = fallback_content.strip()
        result["method"] = "failed"
        result["warning"] = f"网页抓取失败：{type(exc).__name__}: {exc}"
        return result


PARTIAL_METHODS = {"http_partial", "failed", "google_news_wrapper"}


def fetch_article_fulltext(url: str, fallback_content: str = "") -> dict:
    result = _fetch_article_fulltext_raw(url, fallback_content)
    text = (result.get("text") or "").strip()
    if text:
        text = strip_page_noise(text)
        result["text"] = text
    reason = ""
    if result.get("method") in PARTIAL_METHODS:
        reason = result.get("warning") or f"抓取方式 {result.get('method')} 未取得完整正文"
    elif text:
        reason = truncation_reason(text)
    result["truncated"] = bool(reason)
    if reason:
        result["truncation_reason"] = reason
    return result

