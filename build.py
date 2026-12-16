#!/usr/bin/env python3
"""
【选刊唯一发布程序：build.py】
- 严格校验 qc/status.json 中过审（pass / approved_by_human）且正文 SHA-256 未改动的条目
- 完整保留审稿原文（优先读取 qc/originals/<id>.md，回退 curated/<id>.source.txt），不取消原文标签
- 生成静态阅读站 site/（参照 EvilIrving/mediabrief-daily 模板：.nojekyll、index.html、items.json、sw.js、txt/）
- 更新本地 SQLite FTS5 历史脉络库 data/history.db 与 curated_meta.json
- 加 --deploy 将 site/ 提交推送至 GitHub Pages 分支（默认 gh-pages），不改动或重写 main 分支 git 历史
- 部分条目未通过时，照常发布其余合格条目并明确报告具体阻塞
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from lib.config import (
    DEFAULT_SITE_URL,
    SITE_DIR,
    TRACES_DIR,
    curated_source_path,
    curated_summary_path,
    curated_transcript_path,
    ensure_dirs,
    load_dotenv,
    now_iso,
    qc_original_path,
    sha256_file,
)
from lib.feishu import format_published_brief, send_markdown
from lib.harness import GrantKey, RunStatus, ToolAccess, TraceRecorder
from lib.site_template import SW_JS, render_index_html
from lib.state import (
    delete_history_item,
    load_meta,
    load_qc_status,
    save_meta,
    upsert_history_item,
)


def _verify_ready_for_publish(entry: dict, qc_status: dict) -> tuple[bool, str]:
    item_id = entry["id"]
    status = entry.get("status")
    qc = qc_status["items"].get(item_id) or entry.get("qc") or {}
    verdict = qc.get("verdict")

    if status in ("rejected", "unpublished") or verdict in ("rejected", "unpublished"):
        return False, f"已标记为 {status or verdict}"

    if status not in ("qc_pass", "approved", "published") or verdict not in ("pass", "approved_by_human"):
        return False, f"未通过审稿（status={status}, qc_verdict={verdict or 'none'}）"

    expected_sum = qc.get("summary_sha256")
    expected_src = qc.get("source_sha256") or qc.get("orig_sha256")
    if not expected_sum or not expected_src:
        return False, "缺少审稿记录的正文 SHA-256 哈希"

    sum_path = curated_summary_path(item_id)
    src_path = curated_source_path(item_id)
    tr_path = curated_transcript_path(item_id)

    if not sum_path.exists() or not src_path.exists():
        return False, f"缺少 {sum_path.name} 或 {src_path.name}"

    if sha256_file(sum_path) != expected_sum:
        return False, f"{sum_path.name} 在审稿后被修改，哈希不一致，需要重新审稿"
    if sha256_file(src_path) != expected_src:
        return False, f"{src_path.name} 在审稿后被修改，哈希不一致，需要重新审稿"

    if entry.get("lang") != "zh":
        expected_tr = qc.get("transcript_sha256") or qc.get("zh_sha256")
        if not tr_path.exists() or not expected_tr or sha256_file(tr_path) != expected_tr:
            return False, f"外文条目缺少 {tr_path.name} 或译文在审稿后被修改，哈希不一致"

    return True, "ok"


def _normalize_date(entry: dict) -> str:
    raw = (entry.get("published") or entry.get("published_at") or "").strip()
    if len(raw) >= 10 and raw[4] == "-" and raw[7] == "-":
        return raw[:10]
    pub_at = (entry.get("published_at") or "").strip()
    if len(pub_at) >= 10:
        return pub_at[:10]
    return now_iso()[:10]


def _normalize_added(entry: dict) -> str:
    raw = (entry.get("published_at") or entry.get("updated_at") or now_iso()).strip()
    return raw[:16] + raw[19:] if len(raw) >= 25 else raw


def build_site(published_entries: list[dict], site_dir: Path = SITE_DIR) -> Path:
    txt_dir = site_dir / "txt"
    txt_dir.mkdir(parents=True, exist_ok=True)

    # Sort newest publish date first, tie-break by added_at descending
    ordered = sorted(
        published_entries,
        key=lambda x: (_normalize_date(x), x.get("published_at", ""), x["id"]),
        reverse=True,
    )

    keep_txt_files: set[str] = set()
    items_json_rows: list[dict] = []
    raw_rows: list[dict] = []

    for entry in ordered:
        item_id = entry["id"]
        sum_path = curated_summary_path(item_id)
        tr_path = curated_transcript_path(item_id)
        src_path = curated_source_path(item_id)
        orig_md = qc_original_path(item_id)

        sum_text = sum_path.read_text(encoding="utf-8")
        orig_text = orig_md.read_text(encoding="utf-8") if orig_md.exists() else src_path.read_text(encoding="utf-8")
        has_tr = entry.get("lang") != "zh" and tr_path.exists() and tr_path.stat().st_size > 0
        tr_text = tr_path.read_text(encoding="utf-8") if has_tr else ""

        out_sum = txt_dir / f"{item_id}.txt"
        out_orig = txt_dir / f"{item_id}.orig.txt"
        out_sum.write_text(sum_text, encoding="utf-8")
        out_orig.write_text(orig_text, encoding="utf-8")
        keep_txt_files.add(out_sum.name)
        keep_txt_files.add(out_orig.name)

        sum_sz = out_sum.stat().st_size
        orig_sz = out_orig.stat().st_size
        tr_sz = 0

        txt_tabs = [{"label": "总结", "url": f"txt/{item_id}.txt"}]
        if has_tr:
            out_zh = txt_dir / f"{item_id}.zh.txt"
            out_zh.write_text(tr_text, encoding="utf-8")
            keep_txt_files.add(out_zh.name)
            tr_sz = out_zh.stat().st_size
            txt_tabs.append({"label": "译文", "url": f"txt/{item_id}.zh.txt"})
        txt_tabs.append({"label": "原文", "url": f"txt/{item_id}.orig.txt"})

        date_str = _normalize_date(entry)
        added_str = _normalize_added(entry)
        title = entry.get("title") or item_id
        title_zh = entry.get("title_zh") or ""
        source = entry.get("feed_name") or entry.get("source") or ""
        category = entry.get("category") or ""
        link = entry.get("url") or ""
        audio = entry.get("audio") or ""

        item_obj: dict = {
            "id": item_id,
            "kind": "curated",
            "type": entry.get("type") or ("podcast" if audio else "article"),
            "category": category,
            "source": source,
            "title": title,
            "link": link,
            "date": date_str,
            "txt": txt_tabs,
            "added_at": added_str,
        }
        if title_zh and title_zh != title:
            item_obj["title_zh"] = title_zh
        if entry.get("author"):
            item_obj["author"] = entry["author"]
        if audio:
            item_obj["audio"] = audio
        items_json_rows.append(item_obj)

        raw_obj: dict = {
            "i": item_id,
            "t": title,
            "s": source,
            "c": category,
            "d": f"{date_str}T00:00+08:00",
            "k": "curated",
            "l": link,
            "n": [sum_sz, tr_sz, orig_sz],
            "x": added_str,
            "y": item_obj["type"],
        }
        if title_zh and title_zh != title:
            raw_obj["z"] = title_zh
        if entry.get("author"):
            raw_obj["au"] = entry["author"]
        if audio:
            raw_obj["a"] = audio
        raw_rows.append(raw_obj)

    # Remove stale txt files for unpublished items
    for old in txt_dir.glob("*.txt"):
        if old.name not in keep_txt_files:
            old.unlink()

    (site_dir / ".nojekyll").write_text("", encoding="utf-8")
    (site_dir / "sw.js").write_text(SW_JS, encoding="utf-8")
    (site_dir / "items.json").write_text(
        json.dumps(items_json_rows, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    index_path = site_dir / "index.html"
    index_path.write_text(render_index_html(raw_rows), encoding="utf-8")
    return index_path


def _git(args: list[str], *, env: dict[str, str] | None = None, check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git"] + args,
        cwd=ROOT,
        text=True,
        capture_output=True,
        env=env,
        check=check,
    )


def deploy_site_branch(site_dir: Path, *, remote: str = "origin", branch: str = "gh-pages") -> tuple[bool, str]:
    """Commit site/ cleanly onto remote/branch via git plumbing without touching main working tree."""
    _git(["fetch", remote, branch], check=False)
    parent_proc = _git(["rev-parse", "--verify", f"refs/remotes/{remote}/{branch}"], check=False)
    parent_sha = parent_proc.stdout.strip() if parent_proc.returncode == 0 else ""

    with tempfile.TemporaryDirectory() as tmpdir:
        index_file = str(Path(tmpdir) / "gh_pages.index")
        env = dict(os.environ)
        env["GIT_INDEX_FILE"] = index_file

        files = sorted(p for p in site_dir.rglob("*") if p.is_file())
        if not files:
            raise RuntimeError("site/ 目录为空，无法部署")

        for f in files:
            rel = f.relative_to(site_dir).as_posix()
            blob_sha = _git(["hash-object", "-w", str(f)], env=env).stdout.strip()
            _git(["update-index", "--add", "--cacheinfo", "100644", blob_sha, rel], env=env)

        tree_sha = _git(["write-tree"], env=env).stdout.strip()

        if parent_sha:
            parent_tree = _git(["rev-parse", f"{parent_sha}^{{tree}}"]).stdout.strip()
            if parent_tree == tree_sha:
                return False, parent_sha[:8]

        day = datetime.now(timezone.utc).astimezone().strftime("%Y-%m-%d")
        commit_cmd = ["commit-tree", tree_sha, "-m", f"update {day}"]
        if parent_sha:
            commit_cmd.extend(["-p", parent_sha])
        commit_sha = _git(commit_cmd, env=env).stdout.strip()

        _git(["update-ref", f"refs/heads/{branch}", commit_sha])
        push_proc = _git(["push", remote, f"refs/heads/{branch}:refs/heads/{branch}"], check=False)
        if push_proc.returncode != 0:
            raise RuntimeError(f"推送 {remote}/{branch} 失败: {push_proc.stderr.strip() or push_proc.stdout.strip()}")

        return True, commit_sha[:8]


def main() -> int:
    load_dotenv()
    ensure_dirs()
    p = argparse.ArgumentParser(description="【选刊发布】核验审稿哈希、生成 site/ 并可选部署至 GitHub Pages")
    p.add_argument("ids", nargs="*", help="可选指定发布条目 ID；留空发布所有合格条目")
    p.add_argument("--deploy", action="store_true", help="将 site/ 推送到 GitHub Pages 分支（默认 gh-pages）")
    p.add_argument("--branch", default=os.environ.get("DEPLOY_BRANCH", "gh-pages"), help="部署分支名（默认 gh-pages）")
    p.add_argument("--remote", default=os.environ.get("DEPLOY_REMOTE", "origin"), help="Git 远端名（默认 origin）")
    p.add_argument("--push", action="store_true", help="将本次新发布条目推送飞书")
    p.add_argument("--repush", action="store_true", help="配合指定 ID 重新推送已发布条目到飞书")
    p.add_argument("--dry-run", action="store_true", help="飞书仅演练不真实发送")
    p.add_argument("--chat-id", help="指定飞书群 chat_id")
    p.add_argument("--user-id", help="指定飞书私聊 open_id")
    p.add_argument("--as", dest="identity", choices=["bot", "user"], help="飞书身份")
    args = p.parse_args()

    meta = load_meta()
    meta_before = json.dumps(meta.get("items", {}), ensure_ascii=False, sort_keys=True)
    qc_status = load_qc_status()
    target_ids = {x.strip() for x in (args.ids or []) if x.strip()}

    blocked: list[tuple[str, str]] = []
    newly_published: list[dict] = []
    all_published: list[dict] = []

    for item_id, entry in meta["items"].items():
        status = entry.get("status")
        qc_verdict = (qc_status["items"].get(item_id) or {}).get("verdict")
        if status == "unpublished" or qc_verdict == "unpublished":
            entry["status"] = "unpublished"
            delete_history_item(item_id)
            continue
        if status == "rejected" or qc_verdict == "rejected":
            entry["status"] = "rejected"
            continue

        if target_ids and item_id not in target_ids:
            if status == "published":
                ok, _ = _verify_ready_for_publish(entry, qc_status)
                if ok:
                    all_published.append(entry)
            continue

        if status == "published":
            ok, reason = _verify_ready_for_publish(entry, qc_status)
            if ok:
                all_published.append(entry)
                if args.repush and item_id in target_ids:
                    newly_published.append(entry)
            else:
                blocked.append((item_id, reason))
            continue

        if status in ("qc_pass", "approved") or qc_verdict in ("pass", "approved_by_human"):
            ok, reason = _verify_ready_for_publish(entry, qc_status)
            if ok:
                entry["status"] = "published"
                entry["published_at"] = entry.get("published_at") or now_iso()
                entry["updated_at"] = now_iso()
                newly_published.append(entry)
                all_published.append(entry)
            else:
                blocked.append((item_id, reason))
        elif status in ("ready", "drafted", "qc_blocked", "fetch_failed"):
            blocked.append((item_id, f"未达发布条件（当前状态: {status}）"))

    for entry in all_published:
        sum_path = curated_summary_path(entry["id"])
        if sum_path.exists():
            upsert_history_item(
                item_id=entry["id"],
                title=entry.get("title_zh") or entry.get("title", ""),
                source=entry.get("feed_name") or "",
                category=entry.get("category") or "",
                entities=entry.get("entities") or [],
                url=entry.get("url") or "",
                published_at=entry.get("published_at") or "",
                summary=sum_path.read_text(encoding="utf-8"),
            )

    index_path = build_site(all_published)
    meta_after = json.dumps(meta.get("items", {}), ensure_ascii=False, sort_keys=True)
    if meta_after != meta_before:
        save_meta(meta)

    site_url = os.environ.get("SITE_BASE_URL", DEFAULT_SITE_URL)
    print(f"[选刊] 静态站已构建：{index_path}（累计 {len(all_published)} 条，本次新增 {len(newly_published)} 条）")

    granted: list[str] = []
    if args.deploy:
        granted.append(GrantKey("deploy_gh_pages").key())
    if args.push:
        granted.append(GrantKey("feishu_push").key())
    recorder = TraceRecorder(agent_name="build", prompt_version="v2", granted_keys=granted)

    if args.deploy:
        changed, sha = recorder.run_tool(
            "deploy_gh_pages",
            ToolAccess.WRITE,
            lambda: deploy_site_branch(SITE_DIR, remote=args.remote, branch=args.branch),
            arguments={"remote": args.remote, "branch": args.branch},
        )
        if changed:
            print(f"[选刊] 已部署至 {args.remote}/{args.branch}（commit {sha}）| 网站：{site_url}")
        else:
            print(f"[选刊] 站点内容无变化（{args.remote}/{args.branch} 已在 {sha}）| 网站：{site_url}")

    if args.push and newly_published:
        for entry in newly_published:
            sum_text = curated_summary_path(entry["id"]).read_text(encoding="utf-8")
            md = format_published_brief(entry, sum_text)
            qc_hash = (qc_status["items"].get(entry["id"]) or entry.get("qc") or {}).get("summary_sha256", "")[:12]
            res = recorder.run_tool(
                "feishu_push",
                ToolAccess.WRITE,
                lambda text=md, eid=entry["id"], qh=qc_hash: send_markdown(
                    text,
                    chat_id=args.chat_id,
                    user_id=args.user_id,
                    identity=args.identity,
                    idempotency_seed=f"publish:{eid}:{qh}",
                    dry_run=args.dry_run,
                ),
                arguments={"id": entry["id"], "dry_run": args.dry_run},
            )
            mode = "演练(dry-run)" if args.dry_run else "已推送飞书"
            print(f"  - {entry['id']} {mode}: {json.dumps(res, ensure_ascii=False)[:180]}")

    recorder.finalize(RunStatus.COMPLETED, save_dir=TRACES_DIR)

    if blocked:
        print(f"\n[选刊] 以下 {len(blocked)} 条因未通过质量门禁未发布（其余合格条目已照常发布）：")
        for bid, reason in blocked:
            print(f"  - {bid}: {reason}")

    return 0


if __name__ == "__main__":
    sys.exit(main())
