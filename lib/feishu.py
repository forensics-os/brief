"""Feishu messaging helpers wrapping lark-cli following lark-shared contracts."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
from typing import Any

from .config import DEFAULT_SITE_URL, load_dotenv


def _lark_env() -> dict[str, str]:
    env = dict(os.environ)
    env["LARKSUITE_CLI_NO_UPDATE_NOTIFIER"] = "1"
    env["LARKSUITE_CLI_NO_SKILLS_NOTIFIER"] = "1"
    return env


def resolve_target(
    chat_id: str | None = None,
    user_id: str | None = None,
    identity: str | None = None,
) -> tuple[str, str, str]:
    load_dotenv()
    eff_identity = (identity or os.environ.get("FEISHU_AS") or "bot").strip()
    if chat_id:
        return "chat", chat_id.strip(), eff_identity
    if user_id:
        return "user", user_id.strip(), eff_identity
    env_chat = os.environ.get("FEISHU_CHAT_ID", "").strip()
    if env_chat:
        return "chat", env_chat, eff_identity
    env_user = os.environ.get("FEISHU_USER_ID", "").strip()
    if env_user:
        return "user", env_user, eff_identity
    raise RuntimeError("未指定飞书接收对象：请传 --chat-id / --user-id 或在 .env 设置 FEISHU_CHAT_ID")


def send_markdown(
    markdown: str,
    *,
    chat_id: str | None = None,
    user_id: str | None = None,
    identity: str | None = None,
    idempotency_seed: str | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Send markdown message via `lark-cli im +messages-send --markdown -`."""
    target_kind, target_val, eff_identity = resolve_target(chat_id, user_id, identity)
    cmd = [
        "lark-cli",
        "im",
        "+messages-send",
        "--as",
        eff_identity,
        "--format",
        "json",
    ]
    if target_kind == "chat":
        cmd.extend(["--chat-id", target_val])
    else:
        cmd.extend(["--user-id", target_val])

    if idempotency_seed:
        key = hashlib.sha256(idempotency_seed.encode("utf-8")).hexdigest()[:40]
        cmd.extend(["--idempotency-key", key])

    if dry_run:
        cmd.append("--dry-run")

    cmd.extend(["--markdown", "-"])
    proc = subprocess.run(
        cmd,
        input=markdown,
        text=True,
        capture_output=True,
        env=_lark_env(),
        timeout=30,
    )
    stdout = proc.stdout.strip()
    stderr = proc.stderr.strip()

    parsed: dict[str, Any] = {}
    if stdout:
        try:
            parsed = json.loads(stdout)
        except json.JSONDecodeError:
            parsed = {"raw_stdout": stdout}

    if proc.returncode != 0 or (not dry_run and parsed.get("ok") is not True):
        err_obj = parsed.get("error") if isinstance(parsed, dict) else None
        detail = json.dumps(err_obj, ensure_ascii=False) if err_obj else (stderr or stdout)
        raise RuntimeError(f"飞书发送失败 (exit={proc.returncode}, as={eff_identity}): {detail}")

    return parsed


def format_inbox_digest(candidates: list[dict], scan_time: str) -> str:
    lines = [
        f"## 取证情报候选清单（{scan_time[:16].replace('T', ' ')}）",
        "",
        f"本次筛出 {len(candidates)} 条待点选条目：",
        "",
    ]
    for idx, item in enumerate(candidates, 1):
        score = item.get("score", 0)
        cat = item.get("category", "未分类")
        source = item.get("feed_name", "")
        title = item.get("title", "")
        reason = item.get("reason", "")
        url = item.get("url", "")
        item_id = item.get("id", "")
        lines.append(
            f"{idx}. **[{score}分 | {cat}] {title}**\n"
            f"   ID: `{item_id}` | 来源: {source}\n"
            f"   看点: {reason}\n"
            f"   原文: {url}"
        )
    lines.extend(
        [
            "",
            "点选进入精读：在群里回复 `选 <id>`（支持多个空格分隔），或执行 `python3 selector.py pick <id>`。",
        ]
    )
    return "\n".join(lines)


def format_published_brief(entry: dict, summary_text: str) -> str:
    title = entry.get("title_zh") or entry.get("title") or entry["id"]
    source = entry.get("feed_name") or entry.get("source") or ""
    cat = entry.get("category") or ""
    url = entry.get("url") or ""
    item_id = entry["id"]
    qc_hash = (entry.get("qc") or {}).get("summary_sha256", "")[:10]
    site_url = os.environ.get("SITE_BASE_URL", DEFAULT_SITE_URL).rstrip("/")
    read_url = f"{site_url}/#{item_id}"
    header = (
        f"## [{cat}] {title}\n\n"
        f"ID: `{item_id}` | 来源: {source} | 审稿哈希: `{qc_hash}`\n"
        f"阅读页: {read_url} | 原文: {url}\n\n"
    )
    body = summary_text.strip()
    if len(body) > 9000:
        body = body[:8950] + "\n\n（正文已截断，完整内容见阅读页）"
    return header + body


def format_qc_blocked(entry: dict, qc_report: dict) -> str:
    title = entry.get("title_zh") or entry.get("title") or entry["id"]
    item_id = entry["id"]
    lines = [
        f"## 审稿拦截：{title}",
        "",
        f"ID: `{item_id}` | 原文: {entry.get('url', '')}",
        "",
        "拦截原因：",
    ]
    for issue in qc_report.get("issues", []):
        severity = issue.get("severity", "block")
        kind = issue.get("type", "")
        msg = issue.get("detail", "")
        lines.append(f"- [{severity}/{kind}] {msg}")

    excerpts = qc_report.get("blocked_excerpts") or []
    if excerpts:
        lines.append("")
        lines.append("涉及段落：")
        for ex in excerpts[:5]:
            lines.append(f"> {ex}")

    lines.extend(
        [
            "",
            f"人工裁决：`通过 {item_id}`（approve） / `拒绝 {item_id}`（reject） / `python3 writer.py run --id {item_id}`（打回精读修正）",
        ]
    )
    return "\n".join(lines)
