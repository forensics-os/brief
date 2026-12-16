#!/usr/bin/env python3
"""
【角色 2：精读（Writer）】
唯一写稿方：
- 消费 curated_meta.json 中 status == ready（或指定修正）的条目
- 交稿至 curated/：
  - curated/<id>.txt             中文精读总结
  - curated/<id>.transcript.txt  外文完整中文译文（中文原文不生成）
  - curated/<id>.source.txt      清理页眉页脚后的完整原文
- 外文总结以 curated/<id>.source.txt 为唯一事实依据
- 完成后标为 drafted 交由审稿核查；不负责选题、审查、构建或部署
"""

from __future__ import annotations

import argparse
import concurrent.futures
import json
import re
import sys
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from lib.config import (
    TRACES_DIR,
    analyze_text_stats,
    classify_length_tier,
    count_chinese_body_chars,
    curated_images_dir,
    curated_source_path,
    curated_summary_path,
    curated_transcript_path,
    ensure_dirs,
    load_curated_images,
    load_dotenv,
    now_iso,
    qc_report_path,
)
from lib.fetcher import download_article_images, fetch_article_fulltext
from lib.harness import (
    GrantKey,
    Layer,
    Prompt,
    Role,
    RunStatus,
    ToolAccess,
    TraceRecorder,
    compose_prompt,
)
from lib.llm import OpenCodeGoClient
from lib.state import load_meta, save_meta, search_history

SUMMARY_ROLE = Role(
    identity="你是电子数据取证情报系统的【精读】写稿人。",
    directives=(
        "单一事实依据：只依据提供的完整原文与所附原文正版图片写作，外文总结以外文原文与原图为唯一事实依据。正文中未文字展开而直接体现在原图截图中的数据、指标、配置、路径与评测结果，可以直接读取原图后如实写入总结；禁止编造原文和原图均未出现的内容，事实缺口直接陈述缺少的具体材料。",
        "首部净空：正文第一行直接陈述核心事实或机制。不保留首部裸链接（http/https），不写「标题：」「作者：」「来源：」「原文链接：」「导语：」「本文介绍了」等元数据拼接导语。",
        "动态篇幅梯度：随原文体量控制字数（短篇 800–1100 汉字，中长篇 1100–1800 汉字，超长音视频 1500–2000 汉字）。原文极短导致事实不足下限时，如实写完所有事实即可，绝不注水或杜撰。",
        "细节保真：完整保留关键版本号、参数、数据指标、基准分数、技术因果、架构或接口变化、时间节点与标准编号，不机械拼贴、不扩写概念、不增加主观判断。",
        "语言纪律：使用简体中文，表达清晰易懂、平实客观，去掉营销词、形容词堆砌、免责话术以及原作者文末的订阅/推广号召。避免单字动词及类似单字词（碰、落、跑、按、别、再）；禁用以下词语：攻坚、风险、天花板、底线、危机、赋能、无缝、智能（产品专有名词除外）、极致、全新、一键、轻松、守护、懂你、深度、重磅、一文读懂、仅供参考、不作为依据、不构成、以官方为准、自行判断、请咨询、视情况、酌情、不保证、无法确认、注、说明。",
        "历史对照边界：如果提供了历史关联条目，仅在末尾单独起一段并以「历史脉络对照：」显式开头，客观交代与历史动态的延续关系；没有直接关联就省略，未加「历史脉络对照：」前缀不得引入原文以外的任何资料。",
    ),
    output_contract=(
        "返回严格 JSON 对象，不要包含额外解释：\n"
        "{\n"
        '  "title_zh": "忠实准确的中文标题",\n'
        '  "summary": "精读总结正文（纯自然段或简洁小标题，首句直接陈述事实）"\n'
        "}"
    ),
)
SUMMARY_SYSTEM_PROMPT = compose_prompt(role=SUMMARY_ROLE)

TRANSLATE_ROLE = Role(
    identity="你是专业电子数据取证技术译者。请将给定的外文原文完整、逐段翻译为自然准确的简体中文。",
    directives=(
        "不删节、不跳过、不合并压缩任何段落，保留所有列表项、数字、版本号、日期、人名、机构名、技术术语与代码片段。",
        "专有名词、工具名、接口名、标准编号（如 Magnet ONE、Cellebrite Inseyets、DFRWS、SOLVE-IT、UFDR、MCP、SQLite）保留英文原名，不生硬音译。",
    ),
    output_contract="只输出中文译文本身，不加「以下是译文」等开场白或总结语。",
)
TRANSLATE_SYSTEM_PROMPT = compose_prompt(role=TRANSLATE_ROLE)


def _chunk_paragraphs(text: str, max_chars: int = 9000) -> list[str]:
    paras = [p.strip() for p in re.split(r"\n\s*\n", text.strip()) if p.strip()]
    chunks: list[str] = []
    buf: list[str] = []
    buf_len = 0
    for p in paras:
        if buf and buf_len + len(p) + 2 > max_chars:
            chunks.append("\n\n".join(buf))
            buf = [p]
            buf_len = len(p)
        else:
            buf.append(p)
            buf_len += len(p) + 2
    if buf:
        chunks.append("\n\n".join(buf))
    return chunks or [text]


def _translate_full_text(client: OpenCodeGoClient, source_text: str) -> str:
    chunks = _chunk_paragraphs(source_text, max_chars=9000)

    def _translate_one(idx_and_chunk: tuple[int, str]) -> tuple[int, str]:
        idx, chunk = idx_and_chunk
        user_prompt = (
            f"这是完整原文的第 {idx}/{len(chunks)} 部分，请逐段完整翻译，不要遗漏任何内容：\n\n{chunk}"
        )
        resp = client.call(
            role="writer",
            system_prompt=TRANSLATE_SYSTEM_PROMPT,
            user_prompt=user_prompt,
            max_tokens=16384,
        )
        print(f"    [writer/{resp.model}] 译文分块 {idx}/{len(chunks)} 完成（{resp.elapsed_sec:.1f}s）")
        return idx, resp.text.strip()

    if len(chunks) == 1:
        return _translate_one((1, chunks[0]))[1]

    indexed = list(enumerate(chunks, 1))
    with concurrent.futures.ThreadPoolExecutor(max_workers=min(3, len(chunks))) as pool:
        results = sorted(pool.map(_translate_one, indexed), key=lambda x: x[0])
    return "\n\n".join(text for _, text in results).strip()


def _write_summary(
    client: OpenCodeGoClient,
    entry: dict,
    source_text: str,
    tier: dict,
    history_hits: list[dict],
    qc_feedback: dict | None,
    images: list[Path] | None = None,
) -> tuple[str, str]:
    hist_block = ""
    if history_hits:
        lines = [
            f"- [{h['published_at'][:10]}] {h['title']}（{h['source']}）：{h['excerpt'].replace(chr(10), ' ')}"
            for h in history_hits
        ]
        hist_block = "\n## 本库历史关联条目（仅作末尾「历史脉络对照：」背景，禁止混入当前原文事实）\n" + "\n".join(lines)

    qc_block = ""
    if qc_feedback and qc_feedback.get("issues"):
        issues_txt = "\n".join(
            f"- [{i.get('type','')}] {i.get('detail','')}" for i in qc_feedback.get("issues", [])
        )
        qc_block = f"\n## 审稿反馈意见（本轮逐项修正）\n{issues_txt}\n"

    stats = analyze_text_stats(source_text)
    short_source_note = ""
    if (stats["lang"] == "en" and stats["latin_words"] < 450) or (
        stats["lang"] == "zh" and stats["cjk_chars"] < 700
    ):
        short_source_note = "原文自身篇幅较短，如实写完原文全部事实与细节即可，不要为凑字数引入原文未提及的内容。"

    image_note = ""
    direct_images = images
    if images and len(images) > 10:
        print(f"    [writer] 原文含 {len(images)} 张图片，分批多模态读图...")
        visual_notes = client.describe_images_batched(images, role="writer", batch_size=8)
        image_note = (
            f"- 正文附带原始图片：{len(images)} 张（已分批多模态直读，下文「原图直读内容」与文字原文同为真实依据，禁止编造图外信息）\n"
            f"\n## 原图直读内容（仅用于精读理解，未写入原文文件）\n\n{visual_notes}\n"
        )
        direct_images = None
    elif images:
        image_note = f"- 正文附带原始图片：{len(images)} 张（请直接结合原图中的截图、表格、终端输出或路径清单提取真实细节，不编造图外信息）\n"

    layers: list[Layer] = [
        Layer(
            "元数据",
            "## 元数据\n"
            + "\n".join(
                [
                    f"- 原标题：{entry.get('title','')}",
                    f"- 来源：{entry.get('feed_name','')}",
                    f"- 分类：{entry.get('category','')}",
                    f"- 原文语种：{stats['lang']}（汉字 {stats['cjk_chars']}，英文词 {stats['latin_words']}）",
                    f"- 篇幅梯度：{tier['label']}，目标总结字数：{tier['target_min']}–{tier['target_max']} 汉字",
                ]
                + ([image_note.strip()] if image_note else [])
                + ([short_source_note] if short_source_note else [])
            ),
        )
    ]
    if hist_block:
        layers.append(Layer("历史关联", hist_block.strip()))
    if qc_block:
        layers.append(Layer("审稿反馈", qc_block.strip()))
    layers.append(Layer("完整原文", f"## 完整原文（唯一文字事实依据）\n\n{source_text}"))
    user_prompt = Prompt(layers=layers).render()

    parsed, resp = client.call_json(
        role="writer",
        system_prompt=SUMMARY_SYSTEM_PROMPT,
        user_prompt=user_prompt,
        images=direct_images,
        max_tokens=8192,
    )
    if not isinstance(parsed, dict) or not parsed.get("summary"):
        raise RuntimeError(f"精读总结返回结构异常: {str(parsed)[:300]}")
    title_zh = str(parsed.get("title_zh") or entry.get("title") or "").strip()
    summary = str(parsed["summary"]).strip()
    print(
        f"    [writer/{resp.model}] 总结完成（{resp.elapsed_sec:.1f}s，约 {count_chinese_body_chars(summary)} 字符）"
    )
    return title_zh, summary


def process_one(
    client: OpenCodeGoClient,
    entry: dict,
    *,
    refetch: bool = False,
    skip_translate: bool = False,
    recorder: TraceRecorder | None = None,
) -> bool:
    ensure_dirs()
    item_id = entry["id"]
    src_path = curated_source_path(item_id)
    tr_path = curated_transcript_path(item_id)
    sum_path = curated_summary_path(item_id)
    rep_path = qc_report_path(item_id)

    print(f"\n[精读] 处理 {item_id} | {entry.get('title','')}")

    if refetch or not src_path.exists() or src_path.stat().st_size < 200:
        if recorder is not None:
            fetched = recorder.run_tool(
                "fetch_article_fulltext",
                ToolAccess.READ,
                lambda: fetch_article_fulltext(entry["url"], entry.get("feed_full_content", "")),
                arguments={"id": item_id, "url": entry["url"]},
            )
        else:
            fetched = fetch_article_fulltext(entry["url"], entry.get("feed_full_content", ""))
        if fetched.get("title") and (not entry.get("title") or entry["title"] == entry["url"]):
            entry["title"] = fetched["title"]
        text = (fetched.get("text") or "").strip()
        if fetched.get("warning"):
            print(f"    [抓取提示] {fetched['warning']}")
        if len(text) < 200:
            entry["status"] = "fetch_failed"
            entry["fetch_error"] = fetched.get("warning") or f"正文过短（{len(text)} 字符）"
            entry["updated_at"] = now_iso()
            print(f"    [精读] 正文不足，已标为 fetch_failed。可将完整原文写入 {src_path} 后重新执行。")
            return False
        src_path.write_text(text + "\n", encoding="utf-8")
        entry["fetch_method"] = fetched.get("method", "")
        entry["final_url"] = fetched.get("final_url", entry["url"])
        entry.pop("fetch_error", None)
        entry.pop("feed_full_content", None)
        print(f"    [抓取] 已写入 {src_path.relative_to(ROOT)}（{len(text)} 字符，方式: {fetched.get('method')}）")
        img_urls = fetched.get("image_urls") or []
        if recorder is not None:
            saved_imgs = recorder.run_tool(
                "download_article_images",
                ToolAccess.WRITE,
                lambda: download_article_images(
                    img_urls,
                    curated_images_dir(item_id),
                    referer=entry.get("final_url") or entry["url"],
                ),
                arguments={"id": item_id, "count": len(img_urls)},
            )
        else:
            saved_imgs = download_article_images(
                img_urls,
                curated_images_dir(item_id),
                referer=entry.get("final_url") or entry["url"],
            )
        if saved_imgs:
            print(f"    [原图] 已保存 {len(saved_imgs)} 张原文配图到 {curated_images_dir(item_id).relative_to(ROOT)}")

    images = load_curated_images(item_id)
    entry["image_count"] = len(images)
    source_text = src_path.read_text(encoding="utf-8").strip()
    stats = analyze_text_stats(source_text)
    tier = classify_length_tier(stats, is_media=bool(entry.get("audio")))
    entry["lang"] = stats["lang"]
    entry["orig_stats"] = stats
    entry["length_tier"] = tier

    qc_feedback = None
    if rep_path.exists() and entry.get("status") in ("qc_blocked", "needs_revision"):
        try:
            qc_feedback = json.loads(rep_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            qc_feedback = None

    search_terms = list(entry.get("entities") or []) + [entry.get("feed_name", ""), entry.get("title", "")]
    history_hits = search_history(search_terms, exclude_id=item_id, limit=4)
    if history_hits:
        print(f"    [历史脉络] 命中 {len(history_hits)} 条相关历史记录")

    if stats["lang"] == "zh":
        if tr_path.exists():
            tr_path.unlink()
    else:
        need_trans = not skip_translate or not tr_path.exists()
        if qc_feedback and not any(
            i.get("type") in ("translation_omission", "translation_error", "fabrication")
            for i in qc_feedback.get("issues", [])
        ):
            if tr_path.exists() and tr_path.stat().st_size > 200:
                need_trans = False
        if need_trans:
            zh_text = _translate_full_text(client, source_text)
            tr_path.write_text(zh_text + "\n", encoding="utf-8")

    title_zh, summary = _write_summary(client, entry, source_text, tier, history_hits, qc_feedback, images=images)
    sum_path.write_text(summary + "\n", encoding="utf-8")

    entry["title_zh"] = title_zh
    entry["history_refs"] = [h["id"] for h in history_hits]
    entry["status"] = "drafted"
    entry["drafted_at"] = now_iso()
    entry["updated_at"] = now_iso()
    entry.pop("qc", None)
    return True


def main() -> int:
    load_dotenv()
    parser = argparse.ArgumentParser(description="【精读】为 ready 条目制作总结、完整译文与完整原文")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_run = sub.add_parser("run", help="处理 ready 条目（或指定 ID 进行精读/审稿后修正）")
    p_run.add_argument("--id", dest="ids", action="append", help="指定条目 ID（可重复传入）")
    p_run.add_argument("--refetch", action="store_true", help="强制重新抓取原文")
    p_run.add_argument("--skip-translate", action="store_true", help="若已有 .transcript.txt 则跳过重译")
    p_run.add_argument("--workers", type=int, default=1, help="并发处理线程数（默认 1）")
    args = parser.parse_args()

    meta = load_meta()
    target_ids = set(args.ids or [])

    if target_ids:
        targets = [meta["items"][i] for i in target_ids if i in meta["items"]]
        for m in target_ids - set(meta["items"].keys()):
            print(f"[精读] curated_meta.json 中未找到 ID: {m}")
    else:
        targets = [
            it
            for it in meta["items"].values()
            if it.get("status") in ("ready", "needs_revision")
        ]

    if not targets:
        print("[精读] 没有待处理的 ready 条目。")
        return 0

    recorder = TraceRecorder(
        agent_name="writer",
        prompt_version="v2",
        granted_keys=[GrantKey("download_article_images").key()],
    )
    client = OpenCodeGoClient(recorder=recorder)
    meta_lock = threading.Lock()
    done = 0

    def _run_entry(entry: dict) -> bool:
        try:
            return process_one(
                client,
                entry,
                refetch=args.refetch,
                skip_translate=args.skip_translate,
                recorder=recorder,
            )
        except Exception as exc:
            entry["write_error"] = f"{type(exc).__name__}: {exc}"
            entry["updated_at"] = now_iso()
            print(f"    [精读失败] {entry['id']}: {entry['write_error']}")
            return False
        finally:
            with meta_lock:
                save_meta(meta)

    workers = max(1, min(args.workers, len(targets)))
    if workers == 1:
        for entry in targets:
            if _run_entry(entry):
                done += 1
    else:
        with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
            for ok in pool.map(_run_entry, targets):
                if ok:
                    done += 1

    recorder.finalize(
        RunStatus.COMPLETED if done == len(targets) else RunStatus.FAILED,
        save_dir=TRACES_DIR,
    )
    print(f"\n[精读] 本轮完成 {done}/{len(targets)} 条（下一步由审稿运行 `python3 qc.py pending` 与 `python3 qc.py review`）。")
    return 0 if done == len(targets) else 1


if __name__ == "__main__":
    sys.exit(main())
