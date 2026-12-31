# Forensics Brief 架构

电子数据取证（DFIR）行业情报阅读站点，纯 Python 3 标准库实现。运行者是取证选刊 bot 与审稿 bot，定时扫描由 Grok Bot 例行任务触发。

## 文件

| 路径 | 内容 |
|---|---|
| `config/feeds.json` | 订阅源，字段含 id、title、region、topic、url、type、enabled |
| `config/criteria.md` | 选题标准 |
| `inbox.json` | 扫描得到的候选、分数、归类与状态（new / picked / filtered） |
| `archive/<id>.md` | 候选全文存档 |
| `archive/index.md` | 未入选候选的标题、链接与理由 |
| `curated_meta.json` | 已点选条目的元数据与状态 |
| `curated/<id>.source.txt` | 完整原文 |
| `curated/<id>.txt` | 中文总结 |
| `curated/<id>.transcript.txt` | 外文条目的完整中文译文 |
| `qc/status.json` | 审稿结论、审核方式与审稿时三个文件的 SHA-256 |
| `qc/reports/<id>.json` | 审稿问题明细与被拦段落 |
| `qc/originals/<id>.md` | 审稿保留的完整原文副本，站点原文标签使用此文件 |
| `site/` | 构建产物，部署到 `gh-pages` 分支 |
| `selector.py` | 扫描、选题、抓原文、交审、状态 |
| `qc.py` | 审稿 |
| `build.py` | 校验审稿结论与哈希、生成站点、`--deploy` 推送 `gh-pages` |
| `lib/` | fetcher（订阅源与全文抓取）、wechat（公众号抓取）、config、state、site_template |
| `tests/` | 离线单元测试 |

条目 ID 为规范化链接的 `sha1[:12]`。

## 状态

`ready` → `awaiting_check` → `drafted` → `qc_pass` 或 `qc_blocked` → `published`。负责人裁决可记为 `approved`、`rejected`、`unpublished`。

- `ready`：已点选，等待抓原文与写稿。
- `awaiting_check`：稿件已写出，等待取证选刊核对。`qc.py review` 不审这个状态的条目。
- `drafted`：取证选刊核对后交审。
- `qc_pass`：审稿通过。`qc_blocked`：审稿拦截。

## 审稿

审稿只核对稿子是否忠实于完整原文，原文说什么就是什么，不评价原文对错。拦截依据为译文漏段或压缩、编造、事实数字人名错误、前后矛盾、原文质量低劣、机械模板。没有完整原文不通过。程序检查只拦截缺少原文、原文为验证页或截断页、原文残留网页 AI 指令段、缺少总结、外文条目缺少译文或译文明显过短。其余判断由 pi 完成：`pi -p --no-tools --no-session --mode json --model opencode-go/deepseek-v4.1-flash`，原文、译文、总结在同一上下文整篇审一次，不切块。模型调用失败时不写结论。

## 发布门

`build.py` 发布 `qc/status.json` 中结论为 `pass` 或 `approved_by_human`，且 `curated/<id>.txt`、`curated/<id>.source.txt`、外文条目的 `curated/<id>.transcript.txt` 当前 SHA-256 与审稿记录一致的条目。已发布条目正文改动后哈希不一致时不发布。`rejected` 与 `unpublished` 条目不上站。部分条目未通过时，其余合格条目照常发布并列出未发布原因。

站点每个条目有总结、原文两个标签，外文条目另有译文标签。原文优先取 `qc/originals/<id>.md`。`--deploy` 只向 `gh-pages` 分支提交 `site/`，不改动 `main`。
