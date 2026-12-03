#!/usr/bin/env python3
"""
微信公众号采集助手（纯 Python 3 标准库，零第三方依赖）：
1. search <关键词>   调用公众平台 /cgi-bin/searchbiz 查询公众号 fakeid
2. bind              批量查询 config/feeds.json 中 wechat_mp 条目的 fakeid 并自动启用
3. pull <文章URL>    免登录直抓单篇 mp.weixin.qq.com/s/... 原文（支持 #js_content 与 2026 content_noencode），
                     加 --run 可直接依次执行精读、审稿与 build.py 构建
4. verify            实调业务接口验活公众平台或微信读书 Cookie
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from lib.config import (
    FEEDS_PATH,
    canonicalize_url,
    curated_source_path,
    ensure_dirs,
    load_dotenv,
    make_item_id,
)
from lib.fetcher import fetch_article_fulltext
from lib.wechat import (
    fetch_mp_articles,
    search_mp_accounts,
    verify_mp_session,
    verify_weread_cookie,
)


def cmd_search(args: argparse.Namespace) -> int:
    rows = search_mp_accounts(args.keyword, limit=args.limit)
    if not rows:
        print(f"未查到与「{args.keyword}」匹配的公众号。")
        return 1
    for idx, r in enumerate(rows, 1):
        alias = f" ({r['alias']})" if r.get("alias") else ""
        print(f"{idx}. {r['nickname']}{alias}")
        print(f"   fakeid: {r['fakeid']}")
        if r.get("signature"):
            print(f"   简介: {r['signature'][:90]}")
    return 0


def cmd_bind(args: argparse.Namespace) -> int:
    raw = json.loads(FEEDS_PATH.read_text(encoding="utf-8"))
    updated = 0
    for feed in raw.get("feeds", []):
        if feed.get("type") != "wechat_mp":
            continue
        if feed.get("fakeid") and not args.force:
            print(f"[跳过] {feed['id']} 已有 fakeid={feed['fakeid']}")
            continue
        kw = (feed.get("query") or feed.get("title") or "").strip()
        print(f"[查询] {feed['id']} ({kw})...")
        try:
            rows = search_mp_accounts(kw, limit=5)
        except Exception as exc:
            print(f"  失败: {exc}")
            return 1
        if not rows:
            print("  未找到匹配公众号，可用 `python3 wx.py search` 查询精确名称")
        else:
            best = next((r for r in rows if r["nickname"].lower() == kw.lower()), rows[0])
            feed["fakeid"] = best["fakeid"]
            feed["enabled"] = True
            updated += 1
            print(f"  绑定 -> {best['nickname']} (fakeid={best['fakeid']})")
            if args.verify:
                time.sleep(args.interval)
                arts = fetch_mp_articles(best["fakeid"], count=2)
                print(f"  实测拉取最近 {len(arts)} 篇：{arts[0]['title'][:48] if arts else '无文章'}")
        time.sleep(args.interval)

    if updated:
        FEEDS_PATH.write_text(json.dumps(raw, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"\n已更新 {updated} 个公众号到 {FEEDS_PATH}。下一步可执行 `python3 selector.py scan --feeds wx-xiaoxie`。")
    else:
        print("\n未变更任何公众号配置。")
    return 0


def cmd_pull(args: argparse.Namespace) -> int:
    ensure_dirs()
    url = canonicalize_url(args.url)
    res = fetch_article_fulltext(url)
    text = (res.get("text") or "").strip()
    title = args.title or res.get("title") or url
    account = args.source or res.get("account") or "微信公众号"
    pub_date = (res.get("published") or "")[:10]
    print(f"[抓取] 方式={res.get('method')} | 标题={title} | 公众号={account} | 字数={len(text)}")
    if res.get("warning"):
        print(f"[提示] {res['warning']}")
    if len(text) < 200:
        print("[失败] 未抓到有效正文（可能触发微信验证或文章已删）。")
        return 1

    if args.preview_only:
        print("\n--- 正文前 500 字 ---")
        print(text[:500])
        return 0

    item_id = make_item_id(url)
    ingest_cmd = [
        sys.executable,
        str(ROOT / "selector.py"),
        "ingest",
        url,
        "--title",
        title,
        "--source",
        account,
        "--category",
        args.category,
    ]
    if pub_date:
        ingest_cmd.extend(["--date", pub_date])
    subprocess.run(ingest_cmd, check=True)

    src_path = curated_source_path(item_id)
    src_path.write_text(text + "\n", encoding="utf-8")
    print(f"[原文] 已写入 {src_path.relative_to(ROOT)}")

    if args.run:
        subprocess.run([sys.executable, str(ROOT / "writer.py"), "run", "--id", item_id], check=True)
        rc_qc = subprocess.run([sys.executable, str(ROOT / "qc.py"), "review", item_id]).returncode
        if rc_qc == 0:
            build_cmd = [sys.executable, str(ROOT / "build.py"), item_id]
            if args.deploy:
                build_cmd.append("--deploy")
            subprocess.run(build_cmd, check=True)
        else:
            print(f"[审稿拦截] {item_id} 未发布，请执行 `python3 qc.py report` 查看具体段落。")
            return rc_qc
    return 0


def cmd_verify(args: argparse.Namespace) -> int:
    ok_any = False
    if args.mode in ("mp", "all"):
        try:
            res = verify_mp_session()
            print(f"[mp] 登录态有效: {json.dumps(res, ensure_ascii=False)}")
            ok_any = True
        except Exception as exc:
            print(f"[mp] 不可用: {exc}")
    if args.mode in ("weread", "all"):
        try:
            res = verify_weread_cookie()
            print(f"[weread] Cookie 有效: {json.dumps(res, ensure_ascii=False)}")
            ok_any = True
        except Exception as exc:
            print(f"[weread] 不可用: {exc}")
    return 0 if ok_any else 1


def main() -> int:
    load_dotenv()
    p = argparse.ArgumentParser(description="微信公众号采集与单篇免登录直抓工具")
    sub = p.add_subparsers(dest="cmd", required=True)

    p_s = sub.add_parser("search", help="查询公众号 fakeid（需 WECHAT_MP_COOKIE 与 WECHAT_MP_TOKEN）")
    p_s.add_argument("keyword", help="公众号名称关键词")
    p_s.add_argument("--limit", type=int, default=5)
    p_s.set_defaults(func=cmd_search)

    p_b = sub.add_parser("bind", help="批量查询并绑定 config/feeds.json 中的 wechat_mp 公众号")
    p_b.add_argument("--force", action="store_true", help="覆盖已有 fakeid")
    p_b.add_argument("--verify", action="store_true", help="绑定后顺带拉取最近 2 篇文章验证")
    p_b.add_argument("--interval", type=float, default=3.0, help="请求间隔秒数（默认 3 秒防频控）")
    p_b.set_defaults(func=cmd_bind)

    p_p = sub.add_parser("pull", help="免登录直抓单篇公众号文章原文，可选连续执行精读、审稿与构建")
    p_p.add_argument("url", help="mp.weixin.qq.com/s/... 文章链接")
    p_p.add_argument("--title", default="")
    p_p.add_argument("--source", default="")
    p_p.add_argument("--category", default="技术研究")
    p_p.add_argument("--preview-only", action="store_true", help="仅抓正文查看，不入库")
    p_p.add_argument("--run", action="store_true", help="抓完原文后依次执行精读、审稿与 build.py")
    p_p.add_argument("--deploy", action="store_true", help="配合 --run 同时部署至 GitHub Pages")
    p_p.set_defaults(func=cmd_pull)

    p_v = sub.add_parser("verify", help="实调业务接口验活公众平台或微信读书 Cookie")
    p_v.add_argument("--mode", choices=["mp", "weread", "all"], default="all")
    p_v.set_defaults(func=cmd_verify)

    args = p.parse_args()
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
