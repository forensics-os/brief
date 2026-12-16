#!/usr/bin/env python3
"""
【角色 3：审稿（QC Gate）】
上线前唯一质量门：
- pending           列出待审条目（drafted）
- review [id...]    通过 opencode-go/deepseek-v4.1-flash 对照完整原文逐段审查并记录结论（支持 --all / --workers / --manual-pass / --manual-block）
- report            列出所有被拦稿件的标题、链接与涉及段落，交由人工裁决
- approve <id>      记录人工放行
- reject <id>       记录人工拒绝
- unpublish <id>    记录撤除已上线稿件（由选刊执行 build.py 同步撤下）
- 审稿原文完整保留于 qc/originals/<id>.md，结论与 SHA-256 写入 qc/status.json 与 qc/reports/<id>.json
- 不执行 build.py 或部署，不修改稿件正文，不擅自批准被拦稿件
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
    qc_original_path,
    qc_report_path,
    sha256_file,
)
from lib.feishu import format_qc_blocked, send_markdown
from lib.harness import (
    DualGateQC,
    GateCheckResult,
    GateSeverity,
    LLMAuditResult,
    Role,
    RunStatus,
    TraceRecorder,
    compose_prompt,
)
from lib.llm import OpenCodeGoClient
from lib.state import load_meta, load_qc_status, save_meta, save_qc_status

URL_HEAD_RE = re.compile(r"^(?:https?://|www\.)", re.IGNORECASE)
META_HEAD_RE = re.compile(r"^(?:#+\s*)?(?:标题|作者|来源|原文链接|原标题|链接|导语)\s*[:：|]", re.IGNORECASE)

BANNED_PHRASES = [
    "仅供参考",
    "不作为依据",
    "不构成",
    "以官方为准",
    "自行判断",
    "请咨询",
    "视情况",
    "酌情",
    "不保证",
    "无法确认",
    "赋能",
    "一文读懂",
    "重磅",
    "极具温度",
    "大白话而言",
]

FETCH_BLOCK_MARKERS = [
    "just a moment",
    "verify you are human",
    "enable javascript and cookies",
    "环境异常",
    "完成验证后即可继续访问",
]

QC_ROLE = Role(
    identity=(
        "你是电子数据取证情报系统的【审稿】质量门。"
        "你的职责只有一个：对照完整原文（以及随附的原文正版图片），严格审查总结（<id>.txt）以及外文时的完整译文（<id>.transcript.txt）是否忠实于原文原图、原文原图整体是否具备阅读价值。"
    ),
    directives=(
        "严禁评价原文观点是否正确，严禁替写稿人改写正文。只检查以下七项：",
        "1. translation_omission：外文译文是否漏段、跳过列表项、或把原文大幅压缩改写。",
        "2. fabrication：总结或译文是否编造了原文与原图均没有的事实、结论、数字、参数或引用（注意：总结末尾单独以「历史脉络对照：」开头的对照说明，只要未冒充原文事实不算编造；若总结的数据出自随附原文截图且与截图一致，不算编造）。",
        "3. factual_error：日期、版本号、统计数字、百分比、人名、机构名、标准号是否与原文或原图不一致。",
        "4. contradiction：总结内部或总结与译文之间是否前后矛盾。",
        "5. low_quality_source：从完整原文与随附原图共同判断质量，严禁只看总结：原文与原图结合后是否仍为空洞低劣、无具体型号/参数/实测数据的政务或厂商通稿、会议预告软文、关键数据/路径在原文和原图中均缺失、或夹带大量无关门户广告/抓取残缺页面。",
        "6. template_slop：总结是否机械套模板、空洞套话连篇或明显复读机。",
        "7. style_violation：首句是否包含元数据导语/裸链接，或充斥主观吹捧和情绪化评价。",
        "判定标准：只要存在任意一项 severity 为 block 的问题，verdict 为 block；凡属 low_quality_source（原文空洞无实质细节、核心实测数据依赖缺失图片、或残缺页）必须判为 severity=\"block\" 并拦截，不得放行；仅有轻微措辞建议（warn）且原文质量合格、事实忠实于原文时，verdict 为 pass。",
    ),
    output_contract=(
        "输出严格 JSON 对象，不要包含额外文字：\n"
        "{\n"
        '  "verdict": "pass 或 block",\n'
        '  "issues": [\n'
        "    {\n"
        '      "severity": "block 或 warn",\n'
        '      "type": "上述七类之一",\n'
        '      "detail": "具体指出错在哪以及原文实际内容是什么"\n'
        "    }\n"
        "  ],\n"
        '  "blocked_excerpts": [\n'
        '    "被拦的具体稿件段落原文（仅在 block 时填写，最多 5 段）"\n'
        "  ]\n"
        "}"
    ),
)
QC_SYSTEM_PROMPT = compose_prompt(role=QC_ROLE)


def _build_deterministic_gates() -> list:
    def _gate_orig_min_len(art: dict) -> GateCheckResult:
        orig_text = art["orig_text"].strip()
        if len(orig_text) < 250:
            return GateCheckResult(
                name="orig_min_len",
                passed=False,
                message=f"原文过短（{len(orig_text)} 字符），疑似未抓到有效正文",
                severity=GateSeverity.ERROR,
                issue_type="low_quality_source",
            )
        return GateCheckResult(name="orig_min_len", passed=True)

    def _gate_anti_bot(art: dict) -> GateCheckResult:
        low_head = art["orig_text"][:600].lower()
        for marker in FETCH_BLOCK_MARKERS:
            if marker in low_head:
                return GateCheckResult(
                    name="anti_bot_markers",
                    passed=False,
                    message=f"原文命中反爬或验证页特征词：{marker}",
                    severity=GateSeverity.ERROR,
                    issue_type="low_quality_source",
                )
        return GateCheckResult(name="anti_bot_markers", passed=True)

    def _gate_summary_head(art: dict) -> GateCheckResult:
        first_line = next((ln.strip() for ln in art["summary_text"].splitlines() if ln.strip()), "")
        if not first_line:
            return GateCheckResult(
                name="summary_head",
                passed=False,
                message="总结正文为空",
                severity=GateSeverity.ERROR,
                issue_type="style_violation",
            )
        if URL_HEAD_RE.match(first_line):
            return GateCheckResult(
                name="summary_head",
                passed=False,
                message=f"违背首部净空：首行出现裸链接：{first_line[:60]}",
                severity=GateSeverity.ERROR,
                issue_type="style_violation",
            )
        if META_HEAD_RE.match(first_line):
            return GateCheckResult(
                name="summary_head",
                passed=False,
                message=f"违背首部净空：首行出现元数据导语：{first_line[:60]}",
                severity=GateSeverity.ERROR,
                issue_type="style_violation",
            )
        return GateCheckResult(name="summary_head", passed=True)

    def _gate_summary_length(art: dict) -> GateCheckResult:
        stats = analyze_text_stats(art["orig_text"])
        tier = classify_length_tier(stats, is_media=bool(art["entry"].get("audio")))
        sum_len = count_chinese_body_chars(art["summary_text"])
        short_orig = (stats["lang"] == "en" and stats["latin_words"] < 450) or (
            stats["lang"] == "zh" and stats["cjk_chars"] < 700
        )
        min_bound = 260 if short_orig else tier["hard_min"]
        if sum_len < min_bound:
            return GateCheckResult(
                name="summary_length",
                passed=False,
                message=f"总结篇幅偏短（{sum_len} 字符，所属档位「{tier['label']}」要求 >= {min_bound}，目标 {tier['target_min']}-{tier['target_max']}）",
                severity=GateSeverity.ERROR,
                issue_type="template_slop",
            )
        if sum_len > tier["hard_max"]:
            return GateCheckResult(
                name="summary_length",
                passed=False,
                message=f"总结篇幅超限（{sum_len} 字符，所属档位「{tier['label']}」上限 {tier['hard_max']}，目标 {tier['target_min']}-{tier['target_max']}）",
                severity=GateSeverity.ERROR,
                issue_type="template_slop",
            )
        return GateCheckResult(name="summary_length", passed=True)

    def _gate_transcript(art: dict) -> GateCheckResult:
        stats = analyze_text_stats(art["orig_text"])
        zh_text = art["zh_text"]
        if stats["lang"] == "zh":
            if zh_text.strip():
                return GateCheckResult(
                    name="transcript",
                    passed=False,
                    message="中文原文条目不应存在 .transcript.txt",
                    severity=GateSeverity.ERROR,
                    issue_type="style_violation",
                )
            return GateCheckResult(name="transcript", passed=True)

        if not zh_text.strip():
            return GateCheckResult(
                name="transcript",
                passed=False,
                message="外文条目缺少完整中文译文 .transcript.txt",
                severity=GateSeverity.ERROR,
                issue_type="translation_omission",
            )
        zh_stats = analyze_text_stats(zh_text)
        if stats["latin_words"] >= 200:
            ratio = (zh_stats["cjk_chars"] + zh_stats["latin_words"] * 0.5) / max(stats["latin_words"], 1)
            if ratio < 1.1:
                return GateCheckResult(
                    name="transcript",
                    passed=False,
                    message=f"中文译文相对英文原文过短（译文汉字 {zh_stats['cjk_chars']} / 原文词数 {stats['latin_words']}，比值 {ratio:.2f} < 1.10），疑似删节或漏段",
                    severity=GateSeverity.ERROR,
                    issue_type="translation_omission",
                )
        return GateCheckResult(name="transcript", passed=True)

    def _gate_banned_phrases(art: dict) -> GateCheckResult:
        hit_banned = [w for w in BANNED_PHRASES if w in art["summary_text"]]
        if hit_banned:
            return GateCheckResult(
                name="banned_phrases",
                passed=False,
                message=f"总结出现禁用词：{', '.join(hit_banned)}",
                severity=GateSeverity.ERROR,
                issue_type="style_violation",
            )
        return GateCheckResult(name="banned_phrases", passed=True)

    return [
        _gate_orig_min_len,
        _gate_anti_bot,
        _gate_summary_head,
        _gate_summary_length,
        _gate_transcript,
        _gate_banned_phrases,
    ]


def build_dual_gate_qc(llm_auditor=None) -> DualGateQC:
    return DualGateQC(
        deterministic_gates=_build_deterministic_gates(),
        llm_auditor=llm_auditor,
    )


def run_deterministic_gates(entry: dict, orig_text: str, summary_text: str, zh_text: str) -> list[dict]:
    qc_gate = build_dual_gate_qc()
    results = qc_gate.run_deterministic_gates(
        {"entry": entry, "orig_text": orig_text, "summary_text": summary_text, "zh_text": zh_text}
    )
    return [
        {
            "severity": "block" if r.severity == GateSeverity.ERROR else "warn",
            "type": r.issue_type or r.name,
            "detail": r.message,
        }
        for r in results
        if not r.passed
    ]


def run_llm_audit(
    client: OpenCodeGoClient,
    entry: dict,
    orig_text: str,
    summary_text: str,
    zh_text: str,
    images: list[Path] | None = None,
) -> tuple[dict, str]:
    img_line = f"\n- 随附原文配图：{len(images)} 张" if images else ""
    parts = [
        f"## 元数据\n- ID: {entry['id']}\n- 原标题: {entry.get('title','')}\n- 中文标题: {entry.get('title_zh','')}\n- 来源: {entry.get('feed_name','')}{img_line}",
        f"## 完整原文 ({entry['id']}.source.txt)\n{orig_text}",
    ]
    direct_images = images
    if images and len(images) > 10:
        print(f"    [qc] {entry['id']} 含 {len(images)} 张原图，独立分批读图核查...")
        visual_notes = client.describe_images_batched(images, role="qc", batch_size=8)
        parts.append(f"## 独立多模态原图核查记录 ({len(images)} 张)\n{visual_notes}")
        direct_images = None

    parts.append(f"## 待审总结 ({entry['id']}.txt)\n{summary_text}")
    if zh_text.strip():
        parts.append(f"## 待审完整译文 ({entry['id']}.transcript.txt)\n{zh_text}")

    parsed, resp = client.call_json(
        role="qc",
        system_prompt=QC_SYSTEM_PROMPT,
        user_prompt="\n\n".join(parts),
        images=direct_images,
        max_tokens=4096,
    )
    if not isinstance(parsed, dict) or parsed.get("verdict") not in ("pass", "block"):
        raise RuntimeError(f"审稿模型输出格式异常: {str(parsed)[:300]}")
    print(f"    [qc/{resp.model}] 对照原文审查完成（{resp.elapsed_sec:.1f}s -> {parsed['verdict']}）")
    return parsed, f"opencode-go/{resp.model}"


def cmd_pending(_args: argparse.Namespace) -> int:
    meta = load_meta()
    pending = [
        it
        for it in meta["items"].values()
        if it.get("status") == "drafted"
    ]
    if not pending:
        print("[审稿] 当前没有待审条目。")
        return 0
    print(f"[审稿] 待审条目（共 {len(pending)} 条）：")
    for it in sorted(pending, key=lambda x: x.get("updated_at", "")):
        print(
            f"  - {it['id']} | {it.get('lang','?'):2s} | {it.get('feed_name','')} | "
            f"{it.get('title_zh') or it.get('title','')}"
        )
    return 0


def cmd_report(_args: argparse.Namespace) -> int:
    meta = load_meta()
    qc_status = load_qc_status()
    blocked_ids = [
        item_id
        for item_id, it in meta["items"].items()
        if it.get("status") == "qc_blocked"
        or (qc_status["items"].get(item_id) or {}).get("verdict") == "block"
    ]
    if not blocked_ids:
        print("[审稿] 当前没有被拦待裁决的稿件。")
        return 0

    print(f"[审稿] 待人工裁决的被拦稿件（共 {len(blocked_ids)} 条）：")
    for item_id in blocked_ids:
        entry = meta["items"].get(item_id, {})
        rep_path = qc_report_path(item_id)
        rep = json.loads(rep_path.read_text(encoding="utf-8")) if rep_path.exists() else {}
        print(f"\n- ID: {item_id}")
        print(f"  标题: {entry.get('title_zh') or entry.get('title', '')}")
        print(f"  链接: {entry.get('url', '')}")
        for iss in rep.get("issues", []):
            print(f"  问题: [{iss.get('severity','block')}/{iss.get('type','')}] {iss.get('detail','')}")
        for ex in (rep.get("blocked_excerpts") or [])[:5]:
            print(f"  段落: {ex}")
        print(f"  裁决命令: python3 qc.py approve {item_id} | python3 qc.py reject {item_id} | python3 writer.py run --id {item_id}")
    return 0


def cmd_review(args: argparse.Namespace) -> int:
    load_dotenv()
    ensure_dirs()
    meta = load_meta()
    qc_status = load_qc_status()

    req_ids = list(args.ids or [])
    if getattr(args, "opt_ids", None):
        req_ids.extend(args.opt_ids)
    target_ids = {x.strip() for x in req_ids if x.strip()}

    if target_ids:
        targets = [meta["items"][i] for i in target_ids if i in meta["items"]]
        for missing in target_ids - set(meta["items"].keys()):
            print(f"[审稿] curated_meta.json 中未找到 ID: {missing}")
    else:
        targets = [it for it in meta["items"].values() if it.get("status") == "drafted"]

    if not targets:
        print("[审稿] 没有待审的 drafted 条目。")
        return 0

    manual_mode = bool(getattr(args, "manual_pass", False) or getattr(args, "manual_block", False))
    recorder = TraceRecorder(agent_name="qc", prompt_version="v2")
    client = None if (args.hard_only or manual_mode) else OpenCodeGoClient(recorder=recorder)
    lock = threading.Lock()
    passed_cnt = 0
    blocked_cnt = 0

    def _review_one(entry: dict) -> str:
        item_id = entry["id"]
        src_path = curated_source_path(item_id)
        sum_path = curated_summary_path(item_id)
        tr_path = curated_transcript_path(item_id)
        orig_md_path = qc_original_path(item_id)
        rep_path = qc_report_path(item_id)

        print(f"\n[审稿] 审查 {item_id} | {entry.get('title_zh') or entry.get('title','')}")
        orig_text = src_path.read_text(encoding="utf-8") if src_path.exists() else ""
        summary_text = sum_path.read_text(encoding="utf-8") if sum_path.exists() else ""
        zh_text = tr_path.read_text(encoding="utf-8") if tr_path.exists() else ""
        images = load_curated_images(item_id)
        manifest_path = curated_images_dir(item_id) / "manifest.json"

        # Preserve full original in qc/originals/<id>.md
        if orig_text.strip():
            orig_md_path.write_text(orig_text.rstrip() + "\n", encoding="utf-8")

        def _llm_auditor(art: dict, _det: list[GateCheckResult]) -> LLMAuditResult:
            if manual_mode:
                if getattr(args, "manual_block", False):
                    return LLMAuditResult(
                        passed=False,
                        score=0.0,
                        issues=(
                            {
                                "severity": "block",
                                "type": "factual_error",
                                "detail": args.note or "人工对照全文审查拦截",
                            },
                        ),
                        method="manual_fulltext",
                    )
                return LLMAuditResult(passed=True, score=1.0, method="manual_fulltext")

            if args.hard_only or client is None:
                return LLMAuditResult(passed=True, score=1.0, method="deterministic_only")

            llm_res, used_method = run_llm_audit(
                client,
                art["entry"],
                art["orig_text"],
                art["summary_text"],
                art["zh_text"],
                images=art.get("images"),
            )
            issues_tuple = tuple(llm_res.get("issues") or ())
            has_llm_block = llm_res.get("verdict") == "block" or any(
                i.get("severity", "block") == "block" for i in issues_tuple
            )
            return LLMAuditResult(
                passed=not has_llm_block,
                score=0.0 if has_llm_block else 1.0,
                issues=issues_tuple,
                blocked_excerpts=tuple(llm_res.get("blocked_excerpts") or ()),
                method=used_method,
            )

        dual_report = build_dual_gate_qc(_llm_auditor).evaluate(
            {
                "entry": entry,
                "orig_text": orig_text,
                "summary_text": summary_text,
                "zh_text": zh_text,
                "images": images,
            }
        )
        hard_issues = [
            {
                "severity": "block" if r.severity == GateSeverity.ERROR else "warn",
                "type": r.issue_type or r.name,
                "detail": r.message,
            }
            for r in dual_report.deterministic_results
            if not r.passed
        ]
        llm_issues = list(dual_report.llm_audit.issues) if dual_report.llm_audit is not None else []
        all_issues = hard_issues + llm_issues
        method = (
            dual_report.llm_audit.method
            if dual_report.llm_audit is not None and dual_report.llm_audit.method
            else "deterministic_short_circuit"
        )
        blocked_excerpts = list(dual_report.llm_audit.blocked_excerpts) if dual_report.llm_audit is not None else []
        verdict = "pass" if dual_report.passed else "block"

        report = {
            "id": item_id,
            "title": entry.get("title_zh") or entry.get("title", ""),
            "url": entry.get("url", ""),
            "checked_at": now_iso(),
            "method": method,
            "stage_reached": dual_report.stage_reached,
            "verdict": verdict,
            "note": getattr(args, "note", "") or "",
            "summary_path": str(sum_path.relative_to(ROOT)),
            "source_path": str(src_path.relative_to(ROOT)),
            "transcript_path": str(tr_path.relative_to(ROOT)) if tr_path.exists() else "",
            "qc_original_path": str(orig_md_path.relative_to(ROOT)) if orig_md_path.exists() else "",
            "summary_sha256": sha256_file(sum_path),
            "source_sha256": sha256_file(src_path),
            "transcript_sha256": sha256_file(tr_path) if tr_path.exists() else "",
            "image_count": len(images),
            "images_manifest_sha256": sha256_file(manifest_path) if manifest_path.exists() else "",
            "issues": all_issues,
            "blocked_excerpts": blocked_excerpts,
        }
        rep_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

        qc_record = {
            "id": item_id,
            "title": report["title"],
            "verdict": verdict,
            "method": method,
            "checked_at": report["checked_at"],
            "summary_sha256": report["summary_sha256"],
            "source_sha256": report["source_sha256"],
            "transcript_sha256": report["transcript_sha256"],
            "summary_path": report["summary_path"],
            "source_path": report["source_path"],
            "transcript_path": report["transcript_path"],
            "qc_original_path": report["qc_original_path"],
            "report_path": str(rep_path.relative_to(ROOT)),
            "issue_count": len(all_issues),
        }

        entry["qc"] = qc_record
        entry["updated_at"] = now_iso()

        if verdict == "pass":
            entry["status"] = "qc_pass"
            print(
                f"    [通过] {item_id} hash={report['summary_sha256'][:12]} | 方式={method} | 文件={report['summary_path']}"
            )
            for w in all_issues:
                print(f"    [提示] {item_id} [{w.get('type')}] {w.get('detail')}")
        else:
            entry["status"] = "qc_blocked"
            print(f"    [拦截] {item_id} 发现 {len(all_issues)} 项问题：")
            for iss in all_issues:
                print(f"      - [{iss.get('severity','block')}/{iss.get('type','')}] {iss.get('detail','')}")
            for ex in report["blocked_excerpts"][:3]:
                print(f"      > {ex[:160]}")
            if args.push:
                md = format_qc_blocked(entry, report)
                res = send_markdown(
                    md,
                    chat_id=args.chat_id,
                    user_id=args.user_id,
                    identity=args.identity,
                    idempotency_seed=f"qc-block:{item_id}:{report['summary_sha256'][:12]}",
                    dry_run=args.dry_run,
                )
                mode = "演练(dry-run)" if args.dry_run else "已发飞书待裁决"
                print(f"    [审稿通知] {mode}: {json.dumps(res, ensure_ascii=False)[:180]}")

        with lock:
            qc_status["items"][item_id] = qc_record
            save_qc_status(qc_status)
            save_meta(meta)
        return verdict

    workers = max(1, min(args.workers, len(targets)))
    if workers == 1:
        for entry in targets:
            v = _review_one(entry)
            passed_cnt += int(v == "pass")
            blocked_cnt += int(v != "pass")
    else:
        with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
            for v in pool.map(_review_one, targets):
                passed_cnt += int(v == "pass")
                blocked_cnt += int(v != "pass")

    print(f"\n[审稿] 本轮完成：通过 {passed_cnt} 条，拦截 {blocked_cnt} 条。")
    recorder.finalize(RunStatus.COMPLETED, save_dir=TRACES_DIR)
    return 0 if blocked_cnt == 0 else 2


def cmd_decide(args: argparse.Namespace) -> int:
    ensure_dirs()
    meta = load_meta()
    qc_status = load_qc_status()
    item_id = args.id.strip()
    entry = meta["items"].get(item_id)
    if not entry:
        print(f"[审稿] 未找到条目: {item_id}")
        return 1

    action = args.cmd
    sum_path = curated_summary_path(item_id)
    src_path = curated_source_path(item_id)
    tr_path = curated_transcript_path(item_id)
    orig_md_path = qc_original_path(item_id)

    prev_qc = qc_status["items"].get(item_id) or entry.get("qc") or {}

    if action == "approve":
        if not sum_path.exists() or not src_path.exists():
            print(f"[审稿] 缺少 {sum_path.name} 或 {src_path.name}，无法记录 approve。")
            return 1
        if not orig_md_path.exists():
            orig_md_path.write_text(src_path.read_text(encoding="utf-8").rstrip() + "\n", encoding="utf-8")
        entry["status"] = "approved"
        rec = {
            **prev_qc,
            "id": item_id,
            "title": entry.get("title_zh") or entry.get("title", ""),
            "verdict": "approved_by_human",
            "approved_at": now_iso(),
            "decision_note": args.note or "",
            "summary_sha256": sha256_file(sum_path),
            "source_sha256": sha256_file(src_path),
            "transcript_sha256": sha256_file(tr_path) if tr_path.exists() else "",
            "image_count": len(images),
            "images_manifest_sha256": sha256_file(manifest_path) if manifest_path.exists() else "",
            "summary_path": str(sum_path.relative_to(ROOT)),
            "source_path": str(src_path.relative_to(ROOT)),
            "transcript_path": str(tr_path.relative_to(ROOT)) if tr_path.exists() else "",
            "qc_original_path": str(orig_md_path.relative_to(ROOT)),
        }
        entry["qc"] = rec
        qc_status["items"][item_id] = rec
    elif action == "reject":
        entry["status"] = "rejected"
        entry["decision"] = {"action": "reject", "at": now_iso(), "note": args.note or ""}
        qc_status["items"][item_id] = {
            **prev_qc,
            "id": item_id,
            "verdict": "rejected",
            "rejected_at": now_iso(),
            "decision_note": args.note or "",
        }
    elif action == "unpublish":
        entry["status"] = "unpublished"
        entry["decision"] = {"action": "unpublish", "at": now_iso(), "note": args.note or ""}
        qc_status["items"][item_id] = {
            **prev_qc,
            "id": item_id,
            "verdict": "unpublished",
            "unpublished_at": now_iso(),
            "decision_note": args.note or "",
        }

    entry["updated_at"] = now_iso()
    save_qc_status(qc_status)
    save_meta(meta)
    print(f"[审稿] 已记录 {action}: {item_id} -> status={entry['status']}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="【审稿】对照完整原文核验稿件并记录人工裁决")
    sub = p.add_subparsers(dest="cmd", required=True)

    p_pend = sub.add_parser("pending", help="列出待审条目")
    p_pend.set_defaults(func=cmd_pending)

    p_rep = sub.add_parser("report", help="列出被拦稿件及具体问题段落，交由人工裁决")
    p_rep.set_defaults(func=cmd_report)

    for alias, desc in [
        ("review", "审查指定 ID 或全部待审条目"),
        ("check", "review 的别名"),
    ]:
        p_rev = sub.add_parser(alias, help=desc)
        p_rev.add_argument("ids", nargs="*", help="待审条目 ID；留空审查所有 drafted 条目")
        p_rev.add_argument("--id", dest="opt_ids", action="append", help="指定条目 ID（可重复传入）")
        p_rev.add_argument("--hard-only", action="store_true", help="仅执行确定性规则校验，不调模型")
        p_rev.add_argument("--manual-pass", action="store_true", help="模型额度耗尽时记录人工对照全文通过")
        p_rev.add_argument("--manual-block", action="store_true", help="模型额度耗尽时记录人工对照全文拦截")
        p_rev.add_argument("--note", default="", help="人工审核方式与结论记录")
        p_rev.add_argument("--workers", type=int, default=1, help="并发审稿线程数（默认 1）")
        p_rev.add_argument("--push", action="store_true", help="将拦截段落推送飞书请人工裁决")
        p_rev.add_argument("--dry-run", action="store_true", help="飞书仅演练不真实发送")
        p_rev.add_argument("--chat-id", help="飞书群 chat_id")
        p_rev.add_argument("--user-id", help="飞书私聊 open_id")
        p_rev.add_argument("--as", dest="identity", choices=["bot", "user"], help="飞书身份")
        p_rev.set_defaults(func=cmd_review)

    for act, desc in [
        ("approve", "记录人工裁决放行被拦稿件"),
        ("reject", "记录人工裁决拒绝稿件"),
        ("unpublish", "记录下线已发布稿件（随后由选刊运行 build.py 撤下）"),
    ]:
        sp = sub.add_parser(act, help=desc)
        sp.add_argument("id", help="12 位条目 ID")
        sp.add_argument("--note", default="", help="可选备注")
        sp.set_defaults(func=cmd_decide)

    return p


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
