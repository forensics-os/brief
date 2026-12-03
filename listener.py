#!/usr/bin/env python3
"""
飞书群消息指令路由器（基于 `lark-cli event consume im.message.receive_v1 --as bot`）。
前置条件：飞书应用机器人已加入目标群，且开发者后台已开启 `im.message.receive_v1` 事件订阅。

支持指令（可带 @机器人 前缀）：
- 扫描 / scan
- 选 <id1> [id2...]
- 精读 <url>
- 通过 <id>  / approve <id>
- 拒绝 <id>  / reject <id>
- 下线 <id>  / unpublish <id>
- 发布 / publish
- 状态 / status
"""

from __future__ import annotations

import argparse
import json
import os
import re
import signal
import subprocess
import sys
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from lib.config import DATA_DIR, load_dotenv, make_item_id
from lib.feishu import send_markdown
from lib.state import read_json, write_json_atomic

SEEN_PATH = DATA_DIR / "seen_messages.json"
AT_PREFIX_RE = re.compile(r"^(?:@_user_\d+\s*|@\S+\s*)+")
ID_RE = re.compile(r"^[0-9a-f]{12}$", re.IGNORECASE)
URL_RE = re.compile(r"https?://\S+")


def _run_role(script_name: str, extra_args: list[str]) -> tuple[int, str]:
    cmd = [sys.executable, str(ROOT / script_name)] + extra_args
    proc = subprocess.run(cmd, text=True, capture_output=True)
    out = (proc.stdout + "\n" + proc.stderr).strip()
    return proc.returncode, out


def _reply(chat_id: str, text: str, identity: str, seed: str, dry_run: bool) -> None:
    try:
        send_markdown(
            text,
            chat_id=chat_id,
            identity=identity,
            idempotency_seed=seed,
            dry_run=dry_run,
        )
    except Exception as exc:
        print(f"[listener] 飞书回执发送失败: {exc}", file=sys.stderr)


def handle_command(
    raw_text: str,
    *,
    chat_id: str,
    message_id: str,
    identity: str,
    auto_publish: bool,
    deploy: bool,
    dry_run: bool,
) -> bool:
    text = AT_PREFIX_RE.sub("", (raw_text or "").strip()).strip()
    if not text:
        return False

    parts = text.split()
    head = parts[0].lower()
    tail = parts[1:]

    if head in ("扫描", "scan"):
        rc, out = _run_role(
            "selector.py",
            ["scan", "--push", "--chat-id", chat_id, "--as", identity]
            + (["--dry-run"] if dry_run else []),
        )
        if rc != 0:
            _reply(chat_id, f"选刊扫描异常：\n```\n{out[-1200:]}\n```", identity, f"err:{message_id}", dry_run)
        return True

    if head in ("选", "pick") and tail:
        ids = [t.lower() for t in tail if ID_RE.match(t)]
        if not ids:
            _reply(chat_id, "未识别到 12 位条目 ID，格式：`选 <12位ID>`", identity, f"bad:{message_id}", dry_run)
            return True
        rc1, out1 = _run_role("selector.py", ["pick"] + ids)
        if rc1 != 0:
            _reply(chat_id, f"选刊入队失败：\n```\n{out1[-1200:]}\n```", identity, f"pick:{message_id}", dry_run)
            return True
        id_flags: list[str] = []
        for i in ids:
            id_flags.extend(["--id", i])
        _reply(chat_id, f"已接收点选 `{', '.join(ids)}`，精读开始写稿并提交审稿。", identity, f"ack:{message_id}", dry_run)
        rc2, out2 = _run_role("writer.py", ["run"] + id_flags)
        rc3, _ = _run_role(
            "qc.py",
            ["review"] + ids + ["--push", "--chat-id", chat_id, "--as", identity]
            + (["--dry-run"] if dry_run else []),
        )
        if rc3 == 0 and auto_publish:
            b_args = ids + ["--push", "--chat-id", chat_id, "--as", identity]
            if deploy:
                b_args.append("--deploy")
            if dry_run:
                b_args.append("--dry-run")
            _run_role("build.py", b_args)
        elif rc3 == 0:
            _reply(
                chat_id,
                f"精读与审稿已通过：`{', '.join(ids)}`。回复 `发布` 上线。",
                identity,
                f"qcok:{message_id}",
                dry_run,
            )
        elif rc2 != 0:
            _reply(chat_id, f"精读阶段出现异常：\n```\n{out2[-1200:]}\n```", identity, f"werr:{message_id}", dry_run)
        return True

    if head in ("精读", "ingest"):
        m = URL_RE.search(text)
        if not m:
            _reply(chat_id, "请附带完整 http/https 链接，例如：`精读 https://...`", identity, f"badurl:{message_id}", dry_run)
            return True
        url = m.group(0).rstrip(")>],.。")
        item_id = make_item_id(url)
        _run_role("selector.py", ["ingest", url])
        _reply(chat_id, f"已收稿 `{item_id}`，精读开始抓取原文与写稿。", identity, f"ing:{message_id}", dry_run)
        rc2, out2 = _run_role("writer.py", ["run", "--id", item_id])
        if rc2 != 0:
            _reply(chat_id, f"精读未能完成 `{item_id}`：\n```\n{out2[-1200:]}\n```", identity, f"ingerr:{message_id}", dry_run)
            return True
        rc3, _ = _run_role(
            "qc.py",
            ["review", item_id, "--push", "--chat-id", chat_id, "--as", identity]
            + (["--dry-run"] if dry_run else []),
        )
        if rc3 == 0 and auto_publish:
            b_args = [item_id, "--push", "--chat-id", chat_id, "--as", identity]
            if deploy:
                b_args.append("--deploy")
            if dry_run:
                b_args.append("--dry-run")
            _run_role("build.py", b_args)
        elif rc3 == 0:
            _reply(chat_id, f"`{item_id}` 已通过审稿，回复 `发布` 上线。", identity, f"ingok:{message_id}", dry_run)
        return True

    if head in ("通过", "approve") and tail:
        item_id = tail[0].lower()
        note = " ".join(tail[1:])
        _, out = _run_role("qc.py", ["approve", item_id, "--note", note or "飞书群人工放行"])
        _reply(chat_id, out[-800:], identity, f"app:{message_id}", dry_run)
        return True

    if head in ("拒绝", "reject") and tail:
        item_id = tail[0].lower()
        note = " ".join(tail[1:])
        _, out = _run_role("qc.py", ["reject", item_id, "--note", note or "飞书群人工拒绝"])
        _reply(chat_id, out[-800:], identity, f"rej:{message_id}", dry_run)
        return True

    if head in ("下线", "unpublish") and tail:
        item_id = tail[0].lower()
        _run_role("qc.py", ["unpublish", item_id, "--note", "飞书群人工下线"])
        b_args = ["--deploy"] if deploy else []
        _, out = _run_role("build.py", b_args)
        _reply(chat_id, f"已下线 `{item_id}` 并更新站点。\n{out[-600:]}", identity, f"unpub:{message_id}", dry_run)
        return True

    if head in ("发布", "publish"):
        b_args = ["--push", "--chat-id", chat_id, "--as", identity]
        if deploy:
            b_args.append("--deploy")
        if dry_run:
            b_args.append("--dry-run")
        _, out = _run_role("build.py", b_args)
        _reply(chat_id, f"发布执行完成：\n```\n{out[-1200:]}\n```", identity, f"pub:{message_id}", dry_run)
        return True

    if head in ("状态", "status"):
        _, out = _run_role("selector.py", ["status"])
        _reply(chat_id, f"当前状态：\n```\n{out[-1500:]}\n```", identity, f"st:{message_id}", dry_run)
        return True

    return False


def main() -> int:
    load_dotenv()
    parser = argparse.ArgumentParser(description="监听飞书群消息并路由到选刊/精读/审稿脚本")
    parser.add_argument("--chat-id", default=os.environ.get("FEISHU_CHAT_ID", ""), help="仅响应指定群 chat_id")
    parser.add_argument("--as", dest="identity", default="bot", choices=["bot", "user"], help="回复消息身份")
    parser.add_argument("--auto-publish", action="store_true", help="审稿通过后自动执行发布")
    parser.add_argument("--deploy", action="store_true", help="发布时同时推送 GitHub Pages")
    parser.add_argument("--dry-run", action="store_true", help="飞书回复仅演练不真实发送")
    args = parser.parse_args()

    seen: list[str] = read_json(SEEN_PATH, [])
    seen_set = set(seen)

    env = dict(os.environ)
    env["LARKSUITE_CLI_NO_UPDATE_NOTIFIER"] = "1"
    env["LARKSUITE_CLI_NO_SKILLS_NOTIFIER"] = "1"

    cmd = ["lark-cli", "event", "consume", "im.message.receive_v1", "--as", "bot"]
    print(f"[listener] 启动事件订阅: {' '.join(cmd)}")
    proc = subprocess.Popen(
        cmd,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        bufsize=1,
        env=env,
    )

    ready_evt = threading.Event()

    def _watch_stderr() -> None:
        assert proc.stderr is not None
        for line in proc.stderr:
            s = line.rstrip()
            print(f"[lark-event] {s}", file=sys.stderr)
            if "[event] ready event_key=im.message.receive_v1" in s:
                ready_evt.set()

    threading.Thread(target=_watch_stderr, daemon=True).start()

    def _graceful_stop(_signum, _frame) -> None:
        print("\n[listener] 收到终止信号，退出 event consume...")
        try:
            proc.terminate()
            proc.wait(timeout=10)
        except Exception:
            pass
        sys.exit(0)

    signal.signal(signal.SIGINT, _graceful_stop)
    signal.signal(signal.SIGTERM, _graceful_stop)

    while not ready_evt.is_set():
        if proc.poll() is not None:
            print(f"[listener] event consume 提前退出 (code={proc.returncode})", file=sys.stderr)
            return proc.returncode or 1
        ready_evt.wait(timeout=0.5)

    print("[listener] 已就绪，等待群消息指令...")
    assert proc.stdout is not None
    for raw_line in proc.stdout:
        line = raw_line.strip()
        if not line:
            continue
        try:
            evt = json.loads(line)
        except json.JSONDecodeError:
            continue
        payload = evt.get("event") if isinstance(evt.get("event"), dict) else evt
        msg = payload.get("message") if isinstance(payload, dict) else None
        if not isinstance(msg, dict):
            continue
        msg_id = msg.get("message_id", "")
        chat_id = msg.get("chat_id", "")
        if not msg_id or msg_id in seen_set:
            continue
        if args.chat_id and chat_id != args.chat_id:
            continue
        if msg.get("message_type") != "text":
            continue
        try:
            content = json.loads(msg.get("content") or "{}")
            text = content.get("text", "")
        except json.JSONDecodeError:
            text = ""

        seen.append(msg_id)
        seen_set.add(msg_id)
        if len(seen) > 1000:
            seen = seen[-500:]
            seen_set = set(seen)
        write_json_atomic(SEEN_PATH, seen)

        handle_command(
            text,
            chat_id=chat_id,
            message_id=msg_id,
            identity=args.identity,
            auto_publish=args.auto_publish,
            deploy=args.deploy,
            dry_run=args.dry_run,
        )

    return proc.wait()


if __name__ == "__main__":
    sys.exit(main())
