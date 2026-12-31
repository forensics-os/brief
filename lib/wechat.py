"""Stdlib WeChat Official Account collection & extraction engine.

Preserves battle-tested mechanisms and pitfalls distilled from we-mp-rss without any
external web framework, browser, Redis, or database dependencies:

1. Official Account backend (type="wechat_mp"):
   - Credentials: WECHAT_MP_COOKIE + WECHAT_MP_TOKEN (from browser login at mp.weixin.qq.com)
   - Account lookup: GET /cgi-bin/searchbiz
   - Article list:   GET /cgi-bin/appmsgpublish -> fallback /cgi-bin/free_publish -> /cgi-bin/appmsg
   - Error handling:
       ret=200003 -> session expired (fail fast, never hammer remaining feeds)
       ret=200013 -> rate limited (backoff retry, random request jitter)
       ret=200002 -> invalid fakeid (skip this account only)

2. WeRead web fallback (type="weread_mp", no official account needed):
   - Always use https://weread.qq.com (never i.weread.qq.com, which 401s on short wr_skey)
   - /web/shelf/sync MUST pass userVid="" (non-empty triggers false -2012)
   - Validate cookie via real API call (having wr_vid= in cookie is not proof of validity)
   - Non-retriable quota/auth errors: HTTP 499, errCode in (-2010, -2012, -2014, -2041)
   - Link reconstruction: split off `<bookId>_` prefix first, then replace `~` -> `_`

3. Zero-login community index (type="github_sec_profile"):
   - Reads monthly markdown tables from tanjiti/sec_profile and filters whitelisted DFIR accounts
   - Yields direct mp.weixin.qq.com/s/... URLs without any login or cookie maintenance

4. Zero-login article body extractor:
   - Handles both classic `#js_content` and 2026+ anonymous `content_noencode` JS payloads
   - Detects all 6 WeChat block/delete states, extracts publish timestamp `ct`, and detects
     `item_show_type` (0=article, 5=video, 7=audio, 10=image-post)
"""

from __future__ import annotations

import html as html_lib
import json
import os
import random
import re
import shutil
import ssl
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

from .cdp import cdp_open_page_and_eval, discover_cdp_ws_url, get_cdp_base_url
from .config import load_dotenv

DEFAULT_WX_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36"
)

WEREAD_WEB_BASE = "https://weread.qq.com"
WEREAD_FATAL_CODES = {-2010, -2012, -2014, -2041}

SHOW_TYPE_LABELS = {
    0: "图文",
    5: "视频",
    7: "音频",
    10: "贴图",
}

WX_UNAVAILABLE_MARKERS = (
    "该内容已被发布者删除",
    "The content has been deleted by the author.",
    "内容审核中",
    "该内容暂时无法查看",
    "违规无法查看",
    "Unable to view this content because it violates regulation",
    "发送失败无法查看",
)


class WeChatSessionExpiredError(RuntimeError):
    """Raised on ret=200003 or fatal WeRead auth/quota failure; callers must stop hammering."""


class WeChatRateLimitError(RuntimeError):
    """Raised on ret=200013 frequency control."""


class WeChatInvalidArgError(RuntimeError):
    """Raised on ret=200002 invalid fakeid/arguments."""


def _ts_to_iso(ts: int | str | None) -> str:
    try:
        val = int(ts or 0)
        if val <= 0:
            return ""
        return datetime.fromtimestamp(val, timezone.utc).astimezone().isoformat(timespec="seconds")
    except (TypeError, ValueError):
        return ""


def _http_get_raw(url: str, params: dict | None, headers: dict, timeout: int = 20) -> tuple[int, str]:
    qs = urllib.parse.urlencode({k: v for k, v in (params or {}).items() if v is not None})
    full_url = f"{url}?{qs}" if qs else url
    req = urllib.request.Request(full_url, headers=headers, method="GET")
    ctx = ssl.create_default_context()
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
            return resp.status, resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        return exc.code, body


def _http_json(url: str, params: dict | None, headers: dict, timeout: int = 20) -> tuple[int, dict]:
    status, raw = _http_get_raw(url, params, headers, timeout=timeout)
    if status == 499:
        raise WeChatSessionExpiredError("微信读书接口返回 HTTP 499（配额耗尽或风控限制）")
    if status >= 400:
        raise RuntimeError(f"HTTP {status} from {url}: {raw[:200]}")
    return status, json.loads(raw)


def _mp_creds() -> tuple[str, str]:
    load_dotenv()
    cookie = os.environ.get("WECHAT_MP_COOKIE", "").strip()
    token = os.environ.get("WECHAT_MP_TOKEN", "").strip()
    if not cookie or not token:
        raise WeChatSessionExpiredError(
            "缺少公众平台凭据：请在 .env 设置 WECHAT_MP_COOKIE 与 WECHAT_MP_TOKEN"
        )
    return cookie, token


def _mp_headers(cookie: str) -> dict[str, str]:
    return {
        "Cookie": cookie,
        "User-Agent": DEFAULT_WX_UA,
        "Referer": "https://mp.weixin.qq.com/",
        "X-Requested-With": "XMLHttpRequest",
    }


def _check_mp_ret(data: dict, context: str) -> int:
    ret = (data.get("base_resp") or {}).get("ret", -1)
    err = (data.get("base_resp") or {}).get("err_msg", "")
    if ret == 200003:
        raise WeChatSessionExpiredError(f"公众平台登录态已失效（ret=200003, {context}）：请更新 Cookie 与 token")
    if ret == 200013:
        raise WeChatRateLimitError(f"公众平台触发频控（ret=200013, {context}）：{err}")
    if ret == 200002:
        raise WeChatInvalidArgError(f"公众平台参数无效（ret=200002, {context}）：{err}")
    return ret


def verify_mp_session() -> dict:
    """Verify WECHAT_MP_COOKIE + WECHAT_MP_TOKEN against live searchbiz endpoint."""
    rows = search_mp_accounts("微信团队", limit=1)
    return {"ok": True, "sample_hit": rows[0]["nickname"] if rows else ""}


def search_mp_accounts(keyword: str, limit: int = 5, offset: int = 0) -> list[dict]:
    """Search official accounts by name via /cgi-bin/searchbiz."""
    cookie, token = _mp_creds()
    _, data = _http_json(
        "https://mp.weixin.qq.com/cgi-bin/searchbiz",
        {
            "action": "search_biz",
            "begin": offset,
            "count": limit,
            "query": keyword,
            "token": token,
            "lang": "zh_CN",
            "f": "json",
            "ajax": "1",
        },
        _mp_headers(cookie),
    )
    ret = _check_mp_ret(data, "searchbiz")
    if ret != 0:
        err = (data.get("base_resp") or {}).get("err_msg", "")
        raise RuntimeError(f"searchbiz 失败 (ret={ret}): {err}")

    return [
        {
            "fakeid": item.get("fakeid", ""),
            "nickname": item.get("nickname", ""),
            "alias": item.get("alias", ""),
            "signature": item.get("signature", ""),
        }
        for item in (data.get("list") or [])
    ]


def _parse_publish_payload(data: dict) -> list[dict]:
    """Normalize articles from appmsgpublish / free_publish / appmsg responses."""
    articles: list[dict] = []

    pub_page = data.get("publish_page")
    if isinstance(pub_page, str) and pub_page.strip():
        pub_page = json.loads(pub_page)
    if isinstance(pub_page, dict):
        for row in pub_page.get("publish_list") or []:
            info = row.get("publish_info")
            if isinstance(info, str) and info.strip():
                try:
                    info = json.loads(info)
                except json.JSONDecodeError:
                    continue
            if not isinstance(info, dict):
                continue
            for art in info.get("appmsgex") or []:
                link = (art.get("link") or "").strip()
                title = (art.get("title") or "").strip()
                if not link or not title:
                    continue
                articles.append(
                    {
                        "title": html_lib.unescape(title),
                        "url": link,
                        "digest": html_lib.unescape((art.get("digest") or "").strip()),
                        "author": (art.get("author_name") or "").strip(),
                        "published": _ts_to_iso(art.get("update_time") or art.get("create_time")),
                        "show_type": int(art.get("item_show_type") or 0),
                    }
                )
        if articles:
            return articles

    for art in data.get("app_msg_list") or []:
        link = (art.get("link") or "").strip()
        title = (art.get("title") or "").strip()
        if not link or not title:
            continue
        articles.append(
            {
                "title": html_lib.unescape(title),
                "url": link,
                "digest": html_lib.unescape((art.get("digest") or "").strip()),
                "author": (art.get("author_name") or "").strip(),
                "published": _ts_to_iso(art.get("update_time") or art.get("create_time")),
                "show_type": int(art.get("item_show_type") or 0),
            }
        )
    return articles


def fetch_mp_articles(
    fakeid: str,
    count: int = 5,
    begin: int = 0,
    *,
    jitter_range: tuple[float, float] = (0.8, 2.2),
    rate_limit_retries: int = 2,
) -> list[dict]:
    """Fetch recent articles via appmsgpublish with free_publish/appmsg fallback and rate-limit backoff."""
    cookie, token = _mp_creds()
    headers = _mp_headers(cookie)
    endpoints = [
        (
            "https://mp.weixin.qq.com/cgi-bin/appmsgpublish",
            {
                "sub": "list",
                "sub_action": "list_ex",
                "begin": begin,
                "count": count,
                "fakeid": fakeid,
                "token": token,
                "lang": "zh_CN",
                "f": "json",
                "ajax": "1",
            },
        ),
        (
            "https://mp.weixin.qq.com/cgi-bin/free_publish",
            {
                "action": "list",
                "begin": begin,
                "count": count,
                "fakeid": fakeid,
                "token": token,
                "lang": "zh_CN",
                "f": "json",
                "ajax": "1",
            },
        ),
        (
            "https://mp.weixin.qq.com/cgi-bin/appmsg",
            {
                "action": "list_ex",
                "begin": begin,
                "count": count,
                "fakeid": fakeid,
                "type": "9",
                "token": token,
                "lang": "zh_CN",
                "f": "json",
                "ajax": "1",
            },
        ),
    ]

    last_err = ""
    for idx, (url, params) in enumerate(endpoints):
        if jitter_range[1] > 0:
            time.sleep(random.uniform(jitter_range[0], jitter_range[1]))
        attempt = 0
        while True:
            try:
                _, data = _http_json(url, params, headers)
                ret = _check_mp_ret(data, url.rsplit("/", 1)[-1])
                if ret == 0:
                    items = _parse_publish_payload(data)
                    if items or idx == len(endpoints) - 1:
                        return items
                last_err = f"{url} ret={ret} {(data.get('base_resp') or {}).get('err_msg', '')}"
                break
            except WeChatRateLimitError:
                attempt += 1
                if attempt > rate_limit_retries:
                    raise
                time.sleep(30 * attempt)
    raise RuntimeError(f"拉取公众号文章列表失败: {last_err}")


# ---------------------------------------------------------------------------
# WeRead web fallback (pitfalls preserved: web domain only, userVid="", ~ -> _)
# ---------------------------------------------------------------------------

def _weread_headers() -> dict[str, str]:
    load_dotenv()
    cookie = os.environ.get("WEREAD_COOKIE", "").strip()
    if not cookie:
        raise WeChatSessionExpiredError("缺少微信读书凭据：请在 .env 设置 WEREAD_COOKIE")
    headers = {
        "Cookie": cookie,
        "User-Agent": DEFAULT_WX_UA,
        "Origin": WEREAD_WEB_BASE,
        "Referer": f"{WEREAD_WEB_BASE}/",
    }
    ticket = os.environ.get("WEREAD_TICKET", "").strip()
    if ticket:
        headers["x-wr-ticket"] = ticket
    return headers


def verify_weread_cookie() -> dict:
    """Validate WeRead Cookie against live /web/shelf/sync with userVid='' (required)."""
    headers = _weread_headers()
    _, data = _http_json(
        f"{WEREAD_WEB_BASE}/web/shelf/sync",
        {"userVid": "", "synckey": 0},
        headers,
    )
    code = int(data.get("errCode") or data.get("errcode") or 0)
    if code in WEREAD_FATAL_CODES or code != 0:
        msg = data.get("errMsg") or data.get("errmsg") or str(code)
        raise WeChatSessionExpiredError(f"微信读书 Cookie 无效或配额耗尽 (errCode={code}): {msg}")
    return {"ok": True, "books": len(data.get("books") or [])}


def build_mp_url_from_weread_id(raw_id: str, book_id: str = "") -> str:
    """Restore mp.weixin.qq.com/s/<token> from WeRead originalId/reviewId.

    Prefix stripping must happen BEFORE replacing '~' -> '_' because the prefix separator is '_'.
    """
    token = str(raw_id or "").strip()
    if not token:
        return ""
    if book_id and token.startswith(f"{book_id}_"):
        token = token[len(book_id) + 1 :]
    elif token.startswith("MP_WXS_") and "_" in token:
        token = token.split("_")[-1]
    token = token.replace("~", "_")
    return f"https://mp.weixin.qq.com/s/{urllib.parse.quote(token, safe='')}"


def fetch_weread_mp_articles(book_id: str, max_items: int = 10) -> list[dict]:
    """Fetch WeChat MP articles via WeRead web domain with /api/mp/cover fallback."""
    headers = _weread_headers()
    try:
        _, data = _http_json(
            f"{WEREAD_WEB_BASE}/web/mp/articles",
            {"bookId": book_id, "offset": 0},
            headers,
        )
        code = int(data.get("errCode") or data.get("errcode") or 0)
        if code in WEREAD_FATAL_CODES:
            raise WeChatSessionExpiredError(
                f"微信读书列表接口拒绝 (errCode={code}): {data.get('errMsg') or data.get('errmsg') or ''}"
            )
        if code == 0:
            out: list[dict] = []
            for grp in data.get("reviews") or []:
                g_time = grp.get("createTime") or 0
                for sub in grp.get("subReviews") or []:
                    rev = sub.get("review") or {}
                    mp_info = rev.get("mpInfo") or {}
                    title = (mp_info.get("title") or "").strip()
                    orig_id = mp_info.get("originalId") or rev.get("reviewId") or ""
                    link = build_mp_url_from_weread_id(orig_id, book_id=book_id)
                    if not title or not link:
                        continue
                    out.append(
                        {
                            "title": html_lib.unescape(title),
                            "url": link,
                            "digest": html_lib.unescape((mp_info.get("content") or "").strip()),
                            "author": "",
                            "published": _ts_to_iso(mp_info.get("time") or rev.get("createTime") or g_time),
                        }
                    )
                    if len(out) >= max_items:
                        return out
            if out:
                return out
    except WeChatSessionExpiredError:
        raise
    except Exception:
        pass

    _, cover = _http_json(f"{WEREAD_WEB_BASE}/api/mp/cover", {"bookId": book_id}, headers)
    code = int(cover.get("errCode") or cover.get("errcode") or 0)
    if code in WEREAD_FATAL_CODES:
        raise WeChatSessionExpiredError(f"微信读书 cover 接口拒绝 (errCode={code})")
    rev_id = (cover.get("reviewId") or "").strip()
    title = (cover.get("title") or "").strip()
    if not rev_id or not title:
        raise RuntimeError(f"微信读书未返回文章: {json.dumps(cover, ensure_ascii=False)[:200]}")
    return [
        {
            "title": html_lib.unescape(title),
            "url": build_mp_url_from_weread_id(rev_id, book_id=book_id),
            "digest": "",
            "author": (cover.get("name") or "").strip(),
            "published": "",
        }
    ]


# ---------------------------------------------------------------------------
# Zero-login community index (tanjiti/sec_profile monthly WeChat tables)
# ---------------------------------------------------------------------------

def _recent_year_months(months: int = 2) -> list[str]:
    now = datetime.now()
    y, m = now.year, now.month
    out: list[str] = []
    for _ in range(max(1, months)):
        out.append(f"{y}{m:02d}")
        m -= 1
        if m == 0:
            m = 12
            y -= 1
    return out


def fetch_sec_profile_wechat(
    account_whitelist: list[str],
    *,
    repo: str = "tanjiti/sec_profile",
    branch: str = "main",
    months: int = 2,
    max_items: int = 20,
) -> list[dict]:
    """Discover real mp.weixin.qq.com/s/... URLs for whitelisted DFIR accounts with zero login."""
    wanted = [a.strip().lower() for a in account_whitelist if a.strip()]
    results: list[dict] = []
    seen_urls: set[str] = set()
    headers = {"User-Agent": DEFAULT_WX_UA}

    for ym in _recent_year_months(months):
        url = f"https://raw.githubusercontent.com/{repo}/{branch}/README_{ym}.md"
        status, body = _http_get_raw(url, None, headers, timeout=15)
        if status != 200:
            continue
        for line in body.splitlines():
            if "mp.weixin.qq.com/s/" not in line or not line.strip().startswith("|"):
                continue
            cols = [c.strip() for c in line.strip().strip("|").split("|")]
            if len(cols) < 4:
                continue
            account_name, author_col, title, link = cols[0], cols[1], cols[2], cols[3]
            if not link.startswith("http"):
                m_link = re.search(r"https?://mp\.weixin\.qq\.com/s/[A-Za-z0-9_-]+", line)
                if not m_link:
                    continue
                link = m_link.group(0)
            if link in seen_urls:
                continue
            acc_low = account_name.lower()
            if wanted and not any(w in acc_low or acc_low in w for w in wanted):
                continue
            seen_urls.add(link)
            results.append(
                {
                    "title": html_lib.unescape(title),
                    "url": link,
                    "account": account_name,
                    "author": author_col if author_col.lower() != "none" else account_name,
                    "published": f"{ym[:4]}-{ym[4:]}",
                    "digest": f"[{account_name}] {title}",
                }
            )
            if len(results) >= max_items:
                return results
    return results


# ---------------------------------------------------------------------------
# Zero-login Doonsec WeChat index via Ego Lite (no user login / cookie)
# ---------------------------------------------------------------------------

def _normalize_doonsec_rows(
    raw_rows: dict,
    accounts: list[dict],
    per_account: int,
) -> list[dict]:
    """Parse raw Doonsec JSON payloads into normalized article dicts."""
    topic_by_biz = {a.get("biz", ""): a.get("topic", "") for a in accounts}
    name_by_biz = {a.get("biz", ""): a.get("name", "") for a in accounts}
    results: list[dict] = []
    seen_urls: set[str] = set()

    for biz, payload in (raw_rows or {}).items():
        if not isinstance(payload, dict) or payload.get("code") != 0:
            continue
        acc_name = name_by_biz.get(biz) or biz
        topic = topic_by_biz.get(biz) or ""
        added = 0
        for item in payload.get("data") or []:
            if added >= per_account:
                break
            title = html_lib.unescape((item.get("title") or "").strip())
            if not title:
                continue
            link = (item.get("short_url") or item.get("url") or "").strip()
            if not link or link in seen_urls:
                continue
            seen_urls.add(link)
            digest = html_lib.unescape((item.get("digest") or item.get("summary") or title).strip())
            article_body = (item.get("article") or "").strip()
            results.append(
                {
                    "title": title,
                    "url": link,
                    "account": (item.get("account") or acc_name).strip(),
                    "author": (item.get("author") or acc_name).strip(),
                    "published": (item.get("publish_time") or "").strip(),
                    "digest": digest,
                    "topic": topic,
                    "article": article_body,
                }
            )
            added += 1
    return results


def _fetch_doonsec_wechat_via_cdp(
    targets: list[dict],
    *,
    per_account: int = 5,
    timeout: int = 60,
    cdp_url: str | None = None,
) -> list[dict]:
    """Query public Doonsec WeChat index through Chrome CDP inside an isolated BrowserContext."""
    targets_json = json.dumps(targets, ensure_ascii=False)
    eval_js = f"""
(async (list) => {{
  const out = {{}};
  for (const acc of list) {{
    try {{
      const url = "/new/articles/?page=1&id=" + encodeURIComponent(acc.biz) + window.get_token();
      const resp = await fetch(url);
      out[acc.biz] = await resp.json();
    }} catch (err) {{
      out[acc.biz] = {{ code: -1, message: String(err), data: [] }};
    }}
  }}
  return out;
}})({targets_json})
""".strip()
    _, payload = cdp_open_page_and_eval(
        "https://wechat.doonsec.com/account/",
        eval_js,
        wait_for_js="typeof window.get_token === 'function'",
        wait_timeout=15.0,
        cdp_url=cdp_url,
        timeout=float(timeout),
    )
    if not isinstance(payload, dict):
        raise RuntimeError(f"Chrome CDP 未返回有效 Doonsec JSON: {str(payload)[:200]}")
    return _normalize_doonsec_rows(payload, targets, per_account)


def fetch_doonsec_wechat_via_ego(
    accounts: list[dict],
    *,
    per_account: int = 5,
    timeout: int = 60,
) -> list[dict]:
    """Query public Doonsec WeChat index via Ego Lite or Chrome CDP without any login or cookie."""
    targets = [
        {"name": (a.get("name") or "").strip(), "biz": (a.get("biz") or "").strip(), "topic": a.get("topic", "")}
        for a in accounts
        if (a.get("biz") or "").strip()
    ]
    if not targets:
        return []

    load_dotenv()
    backend = (os.environ.get("DOONSEC_BROWSER") or "auto").strip().lower()
    ego_bin = shutil.which("ego-browser")

    if backend == "cdp" or (backend == "auto" and not ego_bin):
        if discover_cdp_ws_url():
            return _fetch_doonsec_wechat_via_cdp(targets, per_account=per_account, timeout=timeout)
        if backend == "cdp":
            raise RuntimeError(f"DOONSEC_BROWSER=cdp 但未检测到可用 Chrome CDP 端口 ({get_cdp_base_url()})")
        raise RuntimeError(
            f"未找到 ego-browser CLI，且未检测到可用 Chrome CDP 端口 ({get_cdp_base_url()})，无法拉取 Doonsec 公众号索引"
        )

    if not ego_bin:
        raise RuntimeError("未找到 ego-browser CLI，无法拉取免登录 Doonsec 公众号索引")

    targets_json = json.dumps(targets, ensure_ascii=False)
    node_script = f"""
const targets = {targets_json};
const task = await taskSpace("forensics-brief doonsec wechat");
try {{
  const page = task.page("p1");
  await page.goto("https://wechat.doonsec.com/account/", {{ waitUntil: "domcontentloaded" }});
  await page.waitForFunction(() => typeof window.get_token === "function", undefined, {{ timeout: 15000 }});
  const payload = await page.evaluate(async (list) => {{
    const out = {{}};
    for (const acc of list) {{
      try {{
        const url = "/new/articles/?page=1&id=" + encodeURIComponent(acc.biz) + window.get_token();
        const resp = await fetch(url);
        out[acc.biz] = await resp.json();
      }} catch (err) {{
        out[acc.biz] = {{ code: -1, message: String(err), data: [] }};
      }}
    }}
    return out;
  }}, targets);
  console.log("__DOONSEC_JSON_START__");
  console.log(JSON.stringify(payload));
  console.log("__DOONSEC_JSON_END__");
}} finally {{
  await task.finish({{ keep: [] }});
}}
""".strip()

    proc = subprocess.run(
        [ego_bin, "nodejs"],
        input=node_script,
        text=True,
        capture_output=True,
        timeout=timeout,
    )
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip()[:300]
        raise RuntimeError(f"ego-browser 执行失败 (rc={proc.returncode}): {detail}")

    combined = f"{proc.stdout or ''}\n{proc.stderr or ''}"
    marker_start = "__DOONSEC_JSON_START__"
    marker_end = "__DOONSEC_JSON_END__"
    s_idx = combined.find(marker_start)
    e_idx = combined.find(marker_end)
    if s_idx < 0 or e_idx <= s_idx:
        raise RuntimeError(f"ego-browser 未返回有效 Doonsec JSON: {combined.strip()[:200]}")

    raw_json = combined[s_idx + len(marker_start) : e_idx].strip()
    return _normalize_doonsec_rows(json.loads(raw_json), targets, per_account)


# ---------------------------------------------------------------------------
# Zero-login WeChat article HTML parser (#js_content + 2026 content_noencode)
# ---------------------------------------------------------------------------

def _extract_js_single_quoted(src: str, marker: str) -> str:
    idx = src.find(marker)
    if idx < 0:
        return ""
    i = idx + len(marker)
    out: list[str] = []
    n = len(src)
    while i < n:
        ch = src[i]
        if ch == "\\" and i + 1 < n:
            out.append(src[i : i + 2])
            i += 2
            continue
        if ch == "'":
            break
        out.append(ch)
        i += 1
    return "".join(out)


def _js_unescape(s: str) -> str:
    out: list[str] = []
    i = 0
    n = len(s)
    esc_map = {"n": "\n", "t": "\t", "r": "\r", "'": "'", '"': '"', "\\": "\\"}
    while i < n:
        ch = s[i]
        if ch == "\\" and i + 1 < n:
            nxt = s[i + 1]
            if nxt == "x" and i + 3 < n:
                try:
                    out.append(chr(int(s[i + 2 : i + 4], 16)))
                    i += 4
                    continue
                except ValueError:
                    pass
            if nxt == "u" and i + 5 < n:
                try:
                    out.append(chr(int(s[i + 2 : i + 6], 16)))
                    i += 6
                    continue
                except ValueError:
                    pass
            out.append(esc_map.get(nxt, nxt))
            i += 2
        else:
            out.append(ch)
            i += 1
    return "".join(out)


def _extract_meta(raw_html: str, prop: str) -> str:
    m = re.search(
        rf'<meta[^>]+property=["\']{re.escape(prop)}["\'][^>]+content=["\']([^"\']*)["\']',
        raw_html,
        re.IGNORECASE,
    )
    if not m:
        m = re.search(
            rf'<meta[^>]+content=["\']([^"\']*)["\'][^>]+property=["\']{re.escape(prop)}["\']',
            raw_html,
            re.IGNORECASE,
        )
    return html_lib.unescape(m.group(1)).strip() if m else ""


def extract_wechat_article_from_html(raw_html: str) -> dict:
    """Extract title, account, publish time, show_type, and content_noencode from mp.weixin.qq.com HTML."""
    if "当前环境异常，完成验证后即可继续访问" in raw_html:
        return {
            "title": "",
            "account": "",
            "published": "",
            "show_type": 0,
            "noencode_text": "",
            "method": "wx_blocked",
            "warning": "触发微信环境验证，请在浏览器打开后提取",
        }
    for marker in WX_UNAVAILABLE_MARKERS:
        if marker in raw_html:
            return {
                "title": "",
                "account": "",
                "published": "",
                "show_type": 0,
                "noencode_text": "",
                "method": "wx_deleted",
                "warning": marker,
            }

    title = _extract_meta(raw_html, "og:title")
    if not title:
        m = re.search(r'var\s+msg_title\s*=\s*["\']([^"\']+)["\']', raw_html)
        if m:
            title = html_lib.unescape(m.group(1)).strip()

    account = _extract_meta(raw_html, "og:article:author")
    if not account:
        m = re.search(r'var\s+nickname\s*=\s*htmlDecode\(["\']([^"\']+)["\']\)', raw_html)
        if m:
            account = html_lib.unescape(m.group(1)).strip()

    published = ""
    m_ct = re.search(r'\bvar\s+ct\s*=\s*["\'](\d{9,11})["\']', raw_html) or re.search(
        r'\bcreate_time\s*:\s*["\']?(\d{9,11})["\']?', raw_html
    )
    if m_ct:
        published = _ts_to_iso(m_ct.group(1))

    show_type = 0
    m_st = re.search(r"item_show_type\s*[:=]\s*['\"]?(\d+)['\"]?", raw_html)
    if m_st:
        try:
            show_type = int(m_st.group(1))
        except ValueError:
            show_type = 0

    raw_js = (
        _extract_js_single_quoted(raw_html, "content_noencode: '")
        or _extract_js_single_quoted(raw_html, "content_noencode:'")
        or _extract_js_single_quoted(raw_html, "content_noencode: JsDecode('")
    )
    noencode_text = ""
    if raw_js:
        decoded = html_lib.unescape(_js_unescape(raw_js))
        paras = [re.sub(r"[ \t]+", " ", p).strip() for p in decoded.splitlines() if p.strip()]
        noencode_text = "\n\n".join(paras).strip()

    return {
        "title": title,
        "account": account,
        "published": published,
        "show_type": show_type,
        "show_type_label": SHOW_TYPE_LABELS.get(show_type, str(show_type)),
        "noencode_text": noencode_text,
        "warning": "",
    }
