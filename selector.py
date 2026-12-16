#!/usr/bin/env python3
"""
【角色 1：选刊（Selector）】
唯一选题方（发布由选刊的 build.py 执行）：
- 扫描 config/feeds.json -> URL sha1[:12] 去重 -> deepseek-v4.1-flash 依据 config/criteria.md 打分入 inbox.json
- 人工点选后在 curated_meta.json 标记 ready 交给精读
- 接收直投链接（ingest），分配 sha1[:12] ID 直接标为 ready
- 不写稿、不改稿、不代替审稿作结论、不自行 approve
"""

from __future__ import annotations

import argparse
import concurrent.futures
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from lib.config import (
    CRITERIA_PATH,
    TRACES_DIR,
    canonicalize_url,
    ensure_dirs,
    load_dotenv,
    load_feeds_config,
    make_item_id,
    now_iso,
)
from lib.feishu import format_inbox_digest, send_markdown
from lib.fetcher import FeedEntry, fetch_article_fulltext, fetch_feed
from lib.harness import (
    Role,
    RunStatus,
    ToolAccess,
    TraceRecorder,
    compose_prompt,
)
from lib.llm import OpenCodeGoClient
from lib.state import load_inbox, load_meta, load_qc_status, save_inbox, save_meta

SCORING_ROLE = Role(
    identity="你是电子数据取证情报系统的【选刊】初筛打分器。",
    directives=(
        "严格依据用户提供的打分标准（criteria.md），对每条候选资讯打分、归类、提取核心实体并写一句客观中文看点（不超过 45 字）。",
        "质量判断必须看正文内容（content），不得只凭标题或摘要给高分：若 is_full_text 为 true 且正文空洞无技术参数、属于政务/品牌通稿、或核心实测结果依赖缺失图片（如仅有“如下图所示”或空白指标标签），必须压低至 45 分以下并归为“低价值剔除”。",
        "使用简体中文，平实客观，不使用营销词、免责词、夸张修辞，避免单字动词（碰、落、跑、按、别、再），只陈述条目本身包含的事实主题。",
    ),
    output_contract=(
        "只输出严格 JSON 数组，不要输出任何额外文字或解释。格式如下：\n"
        "[\n"
        "  {\n"
        '    "id": "12位条目ID",\n'
        '    "score": 82,\n'
        '    "category": "厂商动态|技术研究|政策合规|招投标线索|低价值剔除",\n'
        '    "entities": ["实体1", "实体2"],\n'
        '    "reason": "一句话客观中文看点"\n'
        "  }\n"
        "]"
    ),
)
SCORING_SYSTEM_PROMPT = compose_prompt(role=SCORING_ROLE)

ALLOWED_CATEGORIES = ("厂商动态", "技术研究", "政策合规", "招投标线索", "低价值剔除")


def _normalize_category(raw: str | None, fallback: str) -> str:
    val = (raw or "").strip()
    if val in ALLOWED_CATEGORIES:
        return val
    for prefix, target in (
        ("厂商", "厂商动态"),
        ("技术", "技术研究"),
        ("政策", "政策合规"),
        ("合规", "政策合规"),
        ("招标", "招投标线索"),
        ("招投标", "招投标线索"),
        ("低价", "低价值剔除"),
        ("剔除", "低价值剔除"),
    ):
        if prefix in val:
            return target
    return fallback if fallback in ALLOWED_CATEGORIES else "技术研究"


def _round_robin_limit(items: list[dict], limit: int) -> list[dict]:
    if not limit or len(items) <= limit:
        return items
    buckets: dict[str, list[dict]] = {}
    for it in items:
        buckets.setdefault(it["feed_id"], []).append(it)
    out: list[dict] = []
    keys = list(buckets.keys())
    while len(out) < limit and keys:
        next_keys: list[str] = []
        for k in keys:
            if buckets[k] and len(out) < limit:
                out.append(buckets[k].pop(0))
            if buckets[k]:
                next_keys.append(k)
        keys = next_keys
    return out


def _content_window(text: str, head: int = 3000, tail: int = 1500) -> str:
    if len(text) <= head + tail:
        return text
    return text[:head] + "\n...\n" + text[-tail:]


def _score_batch(client: OpenCodeGoClient, criteria_text: str, batch: list[dict]) -> dict[str, dict]:
    compact = [
        {
            "id": x["id"],
            "source": x["feed_name"],
            "region": x["region"],
            "topic": x["category_hint"],
            "published": x["published"],
            "title": x["title"],
            "is_full_text": bool((x.get("feed_full_content") or "").strip()),
            "content": _content_window((x.get("feed_full_content") or x["summary_snippet"]).strip()),
        }
        for x in batch
    ]
    user_prompt = (
        f"## 打分标准\n{criteria_text}\n\n"
        f"## 待评候选（共 {len(compact)} 条）\n"
        f"{json.dumps(compact, ensure_ascii=False, indent=2)}"
    )
    parsed, resp = client.call_json(
        role="selector",
        system_prompt=SCORING_SYSTEM_PROMPT,
        user_prompt=user_prompt,
        max_tokens=4096,
    )
    if not isinstance(parsed, list):
        raise RuntimeError(f"选刊打分返回非数组结构: {type(parsed).__name__}")
    result: dict[str, dict] = {}
    for row in parsed:
        if isinstance(row, dict) and row.get("id"):
            result[str(row["id"])] = row
    print(f"  [selector/{resp.model}] 批量打分 {len(batch)} 条完成（{resp.elapsed_sec:.1f}s）")
    return result


def cmd_scan(args: argparse.Namespace) -> int:
    load_dotenv()
    ensure_dirs()
    feeds = load_feeds_config()
    only_ids = {x.strip() for x in (args.feeds or "").split(",") if x.strip()}
    active_feeds = [
        f
        for f in feeds
        if f.get("enabled", False) and (not only_ids or f["id"] in only_ids)
    ]
    if not active_feeds:
        print("没有启用的订阅源，请检查 config/feeds.json")
        return 1

    recorder = TraceRecorder(agent_name="selector", prompt_version="v2")
    inbox = load_inbox()
    meta = load_meta()
    known_ids = set(inbox["items"].keys()) | set(meta["items"].keys())

    print(f"[选刊] 开始扫描 {len(active_feeds)} 个订阅源...")
    fetched_entries: list[FeedEntry] = []
    errors: list[tuple[str, str]] = []

    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
        fut_map = {
            pool.submit(
                recorder.run_tool,
                "fetch_feed",
                ToolAccess.READ,
                lambda feed=f: fetch_feed(feed),
                arguments={"feed_id": f["id"], "type": f.get("type", "rss")},
            ): f
            for f in active_feeds
        }
        for fut in concurrent.futures.as_completed(fut_map):
            feed = fut_map[fut]
            entries, err = fut.result()
            if err:
                errors.append((feed["id"], err))
            else:
                fetched_entries.extend(entries)

    if errors:
        print(f"[选刊] {len(errors)} 个源拉取异常：")
        for fid, msg in errors:
            print(f"  - {fid}: {msg}")

    new_items: list[dict] = []
    seen_this_run: set[str] = set()
    for entry in fetched_entries:
        canon_url = canonicalize_url(entry.url)
        item_id = make_item_id(canon_url)
        if item_id in known_ids or item_id in seen_this_run:
            continue
        seen_this_run.add(item_id)
        new_items.append(
            {
                "id": item_id,
                "title": entry.title,
                "url": canon_url,
                "published": entry.published,
                "author": entry.author,
                "feed_id": entry.feed_id,
                "feed_name": entry.feed_name,
                "region": entry.region,
                "category_hint": entry.category_hint,
                "entities": entry.entities,
                "lang_hint": entry.lang_hint,
                "summary_snippet": entry.summary_snippet,
                "feed_full_content": entry.full_content,
                "scanned_at": now_iso(),
                "status": "new",
            }
        )

    if args.limit and len(new_items) > args.limit:
        new_items = _round_robin_limit(new_items, args.limit)

    print(f"[选刊] 拉取 {len(fetched_entries)} 条，去重后新增 {len(new_items)} 条。")

    if new_items and not args.no_score:
        criteria_text = CRITERIA_PATH.read_text(encoding="utf-8")
        client = OpenCodeGoClient(recorder=recorder)
        batch_size = 12
        for idx in range(0, len(new_items), batch_size):
            batch = new_items[idx : idx + batch_size]
            scored_map = _score_batch(client, criteria_text, batch)
            for item in batch:
                sc = scored_map.get(item["id"], {})
                item["score"] = int(sc.get("score", 50))
                item["category"] = _normalize_category(sc.get("category"), item["category_hint"])
                ents = sc.get("entities")
                if isinstance(ents, list) and ents:
                    item["entities"] = [str(e) for e in ents]
                item["reason"] = str(sc.get("reason") or item["summary_snippet"][:60]).strip()
                if item["category"] == "低价值剔除":
                    item["status"] = "filtered"

        # Fetch full original text for shortlisted candidates lacking feed_full_content and re-score on real originals
        need_full = [
            it
            for it in new_items
            if it.get("status") == "new"
            and int(it.get("score", 0)) >= args.min_score
            and it.get("category") != "低价值剔除"
            and len((it.get("feed_full_content") or "").strip()) < 200
        ]
        if need_full:
            print(f"[选刊] 对 {len(need_full)} 条高分候选补抓原文并按原文复评...")
            rescored: list[dict] = []
            with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
                fut_map = {
                    pool.submit(
                        recorder.run_tool,
                        "fetch_article_fulltext",
                        ToolAccess.READ,
                        lambda item=it: fetch_article_fulltext(item["url"], item.get("summary_snippet", "")),
                        arguments={"id": it["id"], "url": it["url"]},
                    ): it
                    for it in need_full
                }
                for fut in concurrent.futures.as_completed(fut_map):
                    it = fut_map[fut]
                    try:
                        fetched = fut.result()
                    except Exception:
                        continue
                    txt = (fetched.get("text") or "").strip()
                    method = fetched.get("method", "")
                    if method == "wx_deleted":
                        it["score"] = 20
                        it["category"] = "低价值剔除"
                        it["status"] = "filtered"
                        continue
                    if len(txt) >= 200 and method not in ("feed_fallback", "google_news_wrapper"):
                        it["feed_full_content"] = txt
                        rescored.append(it)
            for idx in range(0, len(rescored), batch_size):
                batch = rescored[idx : idx + batch_size]
                scored_map = _score_batch(client, criteria_text, batch)
                for item in batch:
                    sc = scored_map.get(item["id"], {})
                    item["score"] = int(sc.get("score", item["score"]))
                    item["category"] = _normalize_category(sc.get("category"), item["category"])
                    ents = sc.get("entities")
                    if isinstance(ents, list) and ents:
                        item["entities"] = [str(e) for e in ents]
                    item["reason"] = str(sc.get("reason") or item["reason"]).strip()
                    item["status"] = "filtered" if item["category"] == "低价值剔除" else "new"
    else:
        for item in new_items:
            item["score"] = 50
            item["category"] = item["category_hint"]
            item["reason"] = item["summary_snippet"][:60]

    for item in new_items:
        inbox["items"][item["id"]] = item
    save_inbox(inbox)

    candidates = [
        it
        for it in inbox["items"].values()
        if it.get("status") == "new"
        and int(it.get("score", 0)) >= args.min_score
        and it.get("category") != "低价值剔除"
    ]
    candidates.sort(key=lambda x: (int(x.get("score", 0)), x.get("scanned_at", "")), reverse=True)
    top = candidates[: args.top]

    print(f"\n[选刊] 当前可点选候选（>= {args.min_score} 分，共 {len(candidates)} 条，展示前 {len(top)} 条）：")
    for idx, it in enumerate(top, 1):
        print(
            f"  {idx:2d}. [{it['score']:3d}分 | {it['category']}] {it['id']} | {it['feed_name']}\n"
            f"      {it['title']}\n"
            f"      看点: {it.get('reason','')}\n"
            f"      链接: {it['url']}"
        )

    if args.push and top:
        md = format_inbox_digest(top, inbox["updated_at"])
        res = send_markdown(
            md,
            chat_id=args.chat_id,
            user_id=args.user_id,
            identity=args.identity,
            idempotency_seed=f"digest:{','.join(x['id'] for x in top)}:{inbox['updated_at'][:13]}",
            dry_run=args.dry_run,
        )
        mode = "演练(dry-run)" if args.dry_run else "已发送"
        print(f"\n[选刊] 飞书候选清单{mode}：{json.dumps(res, ensure_ascii=False)[:240]}")

    recorder.finalize(RunStatus.COMPLETED, save_dir=TRACES_DIR)
    return 0


def cmd_list(args: argparse.Namespace) -> int:
    inbox = load_inbox()
    items = list(inbox["items"].values())
    if args.status != "all":
        items = [x for x in items if x.get("status") == args.status]
    items = [x for x in items if int(x.get("score", 0)) >= args.min_score]
    items.sort(key=lambda x: (int(x.get("score", 0)), x.get("scanned_at", "")), reverse=True)
    for idx, it in enumerate(items[: args.limit], 1):
        print(
            f"{idx:2d}. {it['id']} | {it.get('score',0):3d}分 | {it.get('status'):8s} | "
            f"{it.get('category','')} | {it.get('feed_name','')} | {it['title']}"
        )
    if not items:
        print("没有符合条件的候选条目。")
    return 0


def cmd_pick(args: argparse.Namespace) -> int:
    inbox = load_inbox()
    meta = load_meta()
    picked = 0
    for item_id in args.ids:
        item_id = item_id.strip()
        src = inbox["items"].get(item_id)
        if not src:
            print(f"[选刊] 未在 inbox.json 找到 ID: {item_id}")
            continue
        src["status"] = "picked"
        existing = meta["items"].get(item_id, {})
        meta["items"][item_id] = {
            **existing,
            "id": item_id,
            "title": src["title"],
            "url": src["url"],
            "published": src.get("published", ""),
            "author": src.get("author", ""),
            "feed_id": src.get("feed_id", ""),
            "feed_name": src.get("feed_name", ""),
            "region": src.get("region", ""),
            "category": src.get("category", src.get("category_hint", "")),
            "entities": src.get("entities", []),
            "lang_hint": src.get("lang_hint", ""),
            "score": src.get("score", 0),
            "reason": src.get("reason", ""),
            "feed_full_content": src.get("feed_full_content", ""),
            "status": "ready",
            "picked_at": now_iso(),
            "updated_at": now_iso(),
        }
        picked += 1
        print(f"[选刊] 已标记 ready: {item_id} | {src['title']}")

    if picked:
        save_inbox(inbox)
        save_meta(meta)
        print(f"[选刊] 共 {picked} 条交由精读处理（运行 `python3 writer.py run`）。")
    return 0 if picked else 1


def cmd_ingest(args: argparse.Namespace) -> int:
    canon_url = canonicalize_url(args.url)
    item_id = make_item_id(canon_url)
    meta = load_meta()
    existing = meta["items"].get(item_id, {})
    meta["items"][item_id] = {
        **existing,
        "id": item_id,
        "title": args.title or existing.get("title") or canon_url,
        "url": canon_url,
        "published": args.date or existing.get("published") or now_iso()[:10],
        "author": args.author or existing.get("author") or "",
        "feed_id": "manual-ingest",
        "feed_name": args.source or existing.get("feed_name") or "人工直投",
        "region": "domestic" if "weixin.qq.com" in canon_url else "overseas",
        "category": args.category or existing.get("category") or "技术研究",
        "entities": [e.strip() for e in (args.entities or "").split(",") if e.strip()]
        or existing.get("entities")
        or [],
        "lang_hint": "",
        "score": 90,
        "reason": "人工直接投喂精读",
        "feed_full_content": "",
        "status": "ready",
        "picked_at": now_iso(),
        "updated_at": now_iso(),
    }
    save_meta(meta)
    print(f"[选刊] 直投链接已入队并标记 ready: {item_id} | {canon_url}")
    return 0


def cmd_status(_args: argparse.Namespace) -> int:
    inbox = load_inbox()
    meta = load_meta()
    qc_status = load_qc_status()
    inbox_counts: dict[str, int] = {}
    for it in inbox["items"].values():
        st = it.get("status", "unknown")
        inbox_counts[st] = inbox_counts.get(st, 0) + 1
    meta_counts: dict[str, int] = {}
    for it in meta["items"].values():
        st = it.get("status", "unknown")
        meta_counts[st] = meta_counts.get(st, 0) + 1
    print(f"Inbox ({len(inbox['items'])}): {json.dumps(inbox_counts, ensure_ascii=False)}")
    print(f"Curated ({len(meta['items'])}): {json.dumps(meta_counts, ensure_ascii=False)}")
    print(f"QC Records ({len(qc_status['items'])})")
    for item_id, it in meta["items"].items():
        qc_v = (qc_status["items"].get(item_id) or {}).get("verdict", "-")
        print(
            f"  - {item_id} | {it.get('status'):11s} | qc={qc_v:17s} | "
            f"{it.get('category',''):6s} | {it.get('title_zh') or it.get('title')}"
        )
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="【选刊】扫描订阅源、初筛打分与点选入队（发布使用 build.py）")
    sub = p.add_subparsers(dest="cmd", required=True)

    p_scan = sub.add_parser("scan", help="扫描 config/feeds.json，去重并打分入 inbox.json")
    p_scan.add_argument("--feeds", help="仅扫描指定 feed id（逗号分隔）")
    p_scan.add_argument("--limit", type=int, default=0, help="最多打分的新增条数（0 为不限）")
    p_scan.add_argument("--min-score", type=int, default=65, help="候选展示最低分（默认 65）")
    p_scan.add_argument("--top", type=int, default=15, help="展示/推送前 N 条候选")
    p_scan.add_argument("--no-score", action="store_true", help="仅抓取去重不调用模型打分")
    p_scan.add_argument("--push", action="store_true", help="将候选清单推送到飞书")
    p_scan.add_argument("--dry-run", action="store_true", help="飞书仅演练不真实发送")
    p_scan.add_argument("--chat-id", help="指定飞书群 chat_id")
    p_scan.add_argument("--user-id", help="指定飞书私聊 open_id")
    p_scan.add_argument("--as", dest="identity", choices=["bot", "user"], help="飞书发送身份")
    p_scan.set_defaults(func=cmd_scan)

    p_list = sub.add_parser("list", help="查看 inbox.json 候选列表")
    p_list.add_argument("--status", default="new", choices=["new", "picked", "filtered", "all"])
    p_list.add_argument("--min-score", type=int, default=0)
    p_list.add_argument("--limit", type=int, default=30)
    p_list.set_defaults(func=cmd_list)

    p_pick = sub.add_parser("pick", help="点选 inbox 条目标记 ready 交给精读")
    p_pick.add_argument("ids", nargs="+", help="一个或多个 12 位条目 ID")
    p_pick.set_defaults(func=cmd_pick)

    p_ingest = sub.add_parser("ingest", help="直接投喂外部链接标记 ready")
    p_ingest.add_argument("url", help="文章链接")
    p_ingest.add_argument("--title", default="", help="可选标题")
    p_ingest.add_argument("--source", default="", help="可选来源名")
    p_ingest.add_argument("--author", default="", help="可选作者")
    p_ingest.add_argument("--date", default="", help="可选发布日期 YYYY-MM-DD")
    p_ingest.add_argument("--category", default="技术研究", help="分类")
    p_ingest.add_argument("--entities", default="", help="相关厂商或实体（逗号分隔）")
    p_ingest.set_defaults(func=cmd_ingest)

    p_st = sub.add_parser("status", help="查看全流程状态总览")
    p_st.set_defaults(func=cmd_status)

    return p


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
