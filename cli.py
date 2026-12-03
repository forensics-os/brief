#!/usr/bin/env python3
"""
统一控制入口（面向人工、定时任务与上层 AI Agent / 技能调用）。
底层依然严格经由 selector.py / writer.py / qc.py / build.py 隔离执行，不绕过质量门禁与哈希校验。
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from lib.config import (
    DEFAULT_SITE_URL,
    FEEDS_PATH,
    SITE_DIR,
    canonicalize_url,
    curated_summary_path,
    load_dotenv,
    make_item_id,
    qc_report_path,
)
from lib.state import load_inbox, load_meta, load_qc_status


def _run_step(script: str, args: list[str]) -> tuple[int, str, str]:
    proc = subprocess.run(
        [sys.executable, str(ROOT / script)] + args,
        text=True,
        capture_output=True,
    )
    return proc.returncode, proc.stdout.strip(), proc.stderr.strip()


def _emit(payload: dict, as_json: bool, fallback_text: str = "") -> None:
    if as_json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    elif fallback_text:
        print(fallback_text)


def cmd_status(args: argparse.Namespace) -> int:
    inbox = load_inbox()
    meta = load_meta()
    qc_status = load_qc_status()
    inbox_items = list(inbox["items"].values())
    meta_items = list(meta["items"].values())

    inbox_counts: dict[str, int] = {}
    for it in inbox_items:
        st = it.get("status", "unknown")
        inbox_counts[st] = inbox_counts.get(st, 0) + 1

    meta_counts: dict[str, int] = {}
    for it in meta_items:
        st = it.get("status", "unknown")
        meta_counts[st] = meta_counts.get(st, 0) + 1

    top_candidates = sorted(
        [
            {
                "id": it["id"],
                "score": int(it.get("score", 0)),
                "category": it.get("category", ""),
                "source": it.get("feed_name", ""),
                "title": it.get("title", ""),
                "reason": it.get("reason", ""),
                "url": it.get("url", ""),
            }
            for it in inbox_items
            if it.get("status") == "new" and it.get("category") != "低价值剔除"
        ],
        key=lambda x: x["score"],
        reverse=True,
    )[: args.top]

    curated_summary = [
        {
            "id": it["id"],
            "status": it.get("status", ""),
            "category": it.get("category", ""),
            "source": it.get("feed_name", ""),
            "title": it.get("title_zh") or it.get("title", ""),
            "url": it.get("url", ""),
            "lang": it.get("lang", ""),
            "published_at": it.get("published_at", ""),
            "summary_path": str(curated_summary_path(it["id"]).relative_to(ROOT))
            if curated_summary_path(it["id"]).exists()
            else "",
            "qc_verdict": (qc_status["items"].get(it["id"]) or it.get("qc") or {}).get("verdict", ""),
        }
        for it in sorted(meta_items, key=lambda x: x.get("updated_at", ""), reverse=True)
    ]

    payload = {
        "ok": True,
        "site_url": os.environ.get("SITE_BASE_URL", DEFAULT_SITE_URL),
        "site_index": str(SITE_DIR / "index.html"),
        "inbox_total": len(inbox_items),
        "inbox_counts": inbox_counts,
        "curated_total": len(meta_items),
        "curated_counts": meta_counts,
        "top_candidates": top_candidates,
        "curated": curated_summary,
    }
    if args.json:
        _emit(payload, True)
    else:
        lines = [
            f"Inbox ({len(inbox_items)}): {json.dumps(inbox_counts, ensure_ascii=False)}",
            f"Curated ({len(meta_items)}): {json.dumps(meta_counts, ensure_ascii=False)}",
            f"Site: {payload['site_url']} (local: {SITE_DIR / 'index.html'})",
            "",
            "已入库条目：",
        ]
        for row in curated_summary:
            lines.append(
                f"  - {row['id']} | {row['status']:11s} | {row['category']:4s} | {row['source']} | {row['title']}"
            )
        if top_candidates:
            lines.append("\n待点选高分候选：")
            for c in top_candidates[:10]:
                lines.append(f"  - {c['id']} | {c['score']:3d}分 | {c['category']} | {c['source']} | {c['title']}")
        _emit(payload, False, "\n".join(lines))
    return 0


def cmd_feeds(args: argparse.Namespace) -> int:
    raw = json.loads(FEEDS_PATH.read_text(encoding="utf-8"))
    feeds = raw.get("feeds", [])
    changed = False

    if args.enable:
        targets = {x.strip() for x in args.enable.split(",") if x.strip()}
        for f in feeds:
            if f["id"] in targets:
                f["enabled"] = True
                changed = True
    if args.disable:
        targets = {x.strip() for x in args.disable.split(",") if x.strip()}
        for f in feeds:
            if f["id"] in targets:
                f["enabled"] = False
                changed = True

    if changed:
        FEEDS_PATH.write_text(json.dumps(raw, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    summary = [
        {
            "id": f["id"],
            "title": f.get("title") or f.get("name", ""),
            "type": f.get("type", "rss"),
            "region": f.get("region", ""),
            "topic": f.get("topic") or f.get("category_hint", ""),
            "url": f.get("url", ""),
            "enabled": bool(f.get("enabled", False)),
        }
        for f in feeds
    ]
    payload = {"ok": True, "changed": changed, "total": len(summary), "feeds": summary}
    if args.json:
        _emit(payload, True)
    else:
        for f in summary:
            flag = "ON " if f["enabled"] else "OFF"
            print(f"[{flag}] {f['id']:24s} | {f['type']:18s} | {f['title']}")
    return 0


def cmd_monitor(args: argparse.Namespace) -> int:
    scan_args = ["scan", "--min-score", str(args.min_score), "--top", str(args.top)]
    if args.feeds:
        scan_args.extend(["--feeds", args.feeds])
    if args.limit:
        scan_args.extend(["--limit", str(args.limit)])
    if args.no_score:
        scan_args.append("--no-score")
    if args.push:
        scan_args.append("--push")
    if args.dry_run:
        scan_args.append("--dry-run")
    if args.chat_id:
        scan_args.extend(["--chat-id", args.chat_id])
    if args.identity:
        scan_args.extend(["--as", args.identity])

    rc, out, err = _run_step("selector.py", scan_args)
    inbox = load_inbox()
    candidates = sorted(
        [
            {
                "id": it["id"],
                "score": int(it.get("score", 0)),
                "category": it.get("category", ""),
                "source": it.get("feed_name", ""),
                "title": it.get("title", ""),
                "reason": it.get("reason", ""),
                "url": it.get("url", ""),
            }
            for it in inbox["items"].values()
            if it.get("status") == "new"
            and int(it.get("score", 0)) >= args.min_score
            and it.get("category") != "低价值剔除"
        ],
        key=lambda x: x["score"],
        reverse=True,
    )[: args.top]

    payload = {
        "ok": rc == 0,
        "exit_code": rc,
        "candidate_count": len(candidates),
        "candidates": candidates,
        "stdout": out,
        "stderr": err,
    }
    _emit(payload, args.json, out if rc == 0 else f"{out}\n{err}".strip())
    return rc


def cmd_update_one(args: argparse.Namespace) -> int:
    target = args.target.strip()
    is_url = target.startswith("http://") or target.startswith("https://")
    logs: dict[str, dict] = {}

    if is_url:
        canon = canonicalize_url(target)
        item_id = make_item_id(canon)
        ing_args = ["ingest", canon]
        if args.title:
            ing_args.extend(["--title", args.title])
        if args.source:
            ing_args.extend(["--source", args.source])
        if args.category:
            ing_args.extend(["--category", args.category])
        rc, out, err = _run_step("selector.py", ing_args)
        logs["ingest"] = {"rc": rc, "stdout": out, "stderr": err}
        if rc != 0:
            _emit({"ok": False, "id": item_id, "stage": "ingest", "logs": logs}, args.json, err or out)
            return rc
    else:
        item_id = target.lower()
        meta = load_meta()
        if item_id not in meta["items"]:
            rc, out, err = _run_step("selector.py", ["pick", item_id])
            logs["pick"] = {"rc": rc, "stdout": out, "stderr": err}
            if rc != 0:
                _emit({"ok": False, "id": item_id, "stage": "pick", "logs": logs}, args.json, err or out)
                return rc

    w_args = ["run", "--id", item_id]
    if args.refetch:
        w_args.append("--refetch")
    rc_w, out_w, err_w = _run_step("writer.py", w_args)
    logs["writer"] = {"rc": rc_w, "stdout": out_w, "stderr": err_w}
    if rc_w != 0:
        _emit({"ok": False, "id": item_id, "stage": "writer", "logs": logs}, args.json, f"{out_w}\n{err_w}".strip())
        return rc_w

    q_args = ["review", item_id]
    if args.push:
        q_args.append("--push")
    if args.dry_run:
        q_args.append("--dry-run")
    rc_q, out_q, err_q = _run_step("qc.py", q_args)
    logs["qc"] = {"rc": rc_q, "stdout": out_q, "stderr": err_q}

    rep_file = qc_report_path(item_id)
    qc_report = json.loads(rep_file.read_text(encoding="utf-8")) if rep_file.exists() else {}

    if rc_q != 0:
        payload = {"ok": False, "id": item_id, "stage": "qc_blocked", "qc": qc_report, "logs": logs}
        _emit(payload, args.json, out_q or err_q)
        return rc_q

    b_args = [item_id]
    if args.deploy:
        b_args.append("--deploy")
    if args.push:
        b_args.append("--push")
    if args.dry_run:
        b_args.append("--dry-run")
    rc_b, out_b, err_b = _run_step("build.py", b_args)
    logs["build"] = {"rc": rc_b, "stdout": out_b, "stderr": err_b}

    meta = load_meta()
    entry = meta["items"].get(item_id, {})
    sum_path = curated_summary_path(item_id)
    payload = {
        "ok": rc_b == 0,
        "id": item_id,
        "stage": "published" if rc_b == 0 else "build_failed",
        "title": entry.get("title_zh") or entry.get("title", ""),
        "source": entry.get("feed_name", ""),
        "category": entry.get("category", ""),
        "url": entry.get("url", ""),
        "summary_path": str(sum_path) if sum_path.exists() else "",
        "site_url": os.environ.get("SITE_BASE_URL", DEFAULT_SITE_URL),
        "qc": qc_report,
        "logs": logs,
    }
    _emit(payload, args.json, "\n".join(x for x in [out_w, out_q, out_b] if x))
    return rc_b


def cmd_deploy(args: argparse.Namespace) -> int:
    b_args = ["--deploy"]
    if args.push:
        b_args.append("--push")
    if args.dry_run:
        b_args.append("--dry-run")
    rc, out, err = _run_step("build.py", b_args)
    payload = {
        "ok": rc == 0,
        "site_url": os.environ.get("SITE_BASE_URL", DEFAULT_SITE_URL),
        "stdout": out,
        "stderr": err,
    }
    _emit(payload, args.json, out if rc == 0 else f"{out}\n{err}".strip())
    return rc


def main() -> int:
    load_dotenv()
    p = argparse.ArgumentParser(description="Forensics Brief 统一控制入口（人工 / 定时任务 / Agent 技能）")
    sub = p.add_subparsers(dest="cmd", required=True)

    p_st = sub.add_parser("status", help="查看当前候选、已入库条目与站点信息")
    p_st.add_argument("--top", type=int, default=20)
    p_st.add_argument("--json", action="store_true")
    p_st.set_defaults(func=cmd_status)

    p_fd = sub.add_parser("feeds", help="查看或启停 config/feeds.json 订阅源")
    p_fd.add_argument("--enable", help="启用指定 feed id（逗号分隔）")
    p_fd.add_argument("--disable", help="停用指定 feed id（逗号分隔）")
    p_fd.add_argument("--json", action="store_true")
    p_fd.set_defaults(func=cmd_feeds)

    p_mon = sub.add_parser("monitor", help="执行每日自动监控：拉取启用源、去重并打分")
    p_mon.add_argument("--feeds", help="仅扫指定 feed id（逗号分隔）")
    p_mon.add_argument("--limit", type=int, default=0)
    p_mon.add_argument("--min-score", type=int, default=65)
    p_mon.add_argument("--top", type=int, default=15)
    p_mon.add_argument("--no-score", action="store_true")
    p_mon.add_argument("--push", action="store_true")
    p_mon.add_argument("--dry-run", action="store_true")
    p_mon.add_argument("--chat-id")
    p_mon.add_argument("--as", dest="identity", choices=["bot", "user"])
    p_mon.add_argument("--json", action="store_true")
    p_mon.set_defaults(func=cmd_monitor)

    p_one = sub.add_parser("update-one", help="指定单个 ID 或链接执行入队 -> 精读 -> 审稿 -> 构建/部署")
    p_one.add_argument("target", help="12 位条目 ID 或完整 http/https 链接")
    p_one.add_argument("--title", default="")
    p_one.add_argument("--source", default="")
    p_one.add_argument("--category", default="技术研究")
    p_one.add_argument("--refetch", action="store_true")
    p_one.add_argument("--deploy", action="store_true", help="过审后同时部署至 GitHub Pages")
    p_one.add_argument("--push", action="store_true")
    p_one.add_argument("--dry-run", action="store_true")
    p_one.add_argument("--json", action="store_true")
    p_one.set_defaults(func=cmd_update_one)

    p_dep = sub.add_parser("deploy", help="执行 build.py --deploy 发布全部合格条目到 GitHub Pages")
    p_dep.add_argument("--push", action="store_true")
    p_dep.add_argument("--dry-run", action="store_true")
    p_dep.add_argument("--json", action="store_true")
    p_dep.set_defaults(func=cmd_deploy)

    args = p.parse_args()
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
