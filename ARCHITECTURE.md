# Forensics Brief 架构契约

本仓库是独立的电子数据取证（DFIR）行业情报流水线与静态阅读站点，纯 Python 3 标准库实现，零第三方依赖。核心机制采用选刊、精读、审稿三角色隔离架构，网页模板参照 `EvilIrving/mediabrief-daily`。

## 目录结构

```text
brief/
├── AGENTS.md                 # 执行约束与行文规范
├── ARCHITECTURE.md           # 本文件：架构与数据契约
├── SKILL.md                  # 上层 Agent 操控契约（cli.py --json）
├── roles/
│   ├── selector.md           # 选刊现行职责
│   ├── writer.md             # 精读现行职责
│   └── qc.md                 # 审稿现行职责
├── config/
│   ├── feeds.json            # 订阅源配置（含 title / region / topic / url / type）
│   ├── criteria.md           # 选刊评分与四类归类依据
│   └── models.json           # 模型配置（全流程统一 deepseek-v4.1-flash）
├── curated/
│   ├── <id>.txt              # 精读产出的中文总结
│   ├── <id>.transcript.txt   # 外文完整中文译文（中文原文条目不生成）
│   ├── <id>.source.txt       # 完整原文正文
│   └── <id>.images/          # 精读直读使用的完整原文配图
├── qc/
│   ├── status.json           # 审稿主索引（结论、正文 SHA-256、审核方式、人工裁决）
│   ├── reports/<id>.json     # 逐项审稿明细与被拦段落
│   └── originals/<id>.md     # 审稿完整保留的原文副本（与网站原文标签一致）
├── inbox.json                # 选刊每日扫描入库候选与评分
├── curated_meta.json         # 已点选条目的状态机与元数据
├── site/                     # build.py 构建出的静态站（gitignored，部署至 gh-pages）
│   ├── .nojekyll
│   ├── index.html            # 双栏阅读页（暖纸浅/深色、筛选、排序、分组、快捷键）
│   ├── items.json            # 结构化条目索引
│   ├── sw.js                 # Service Worker 离线与按需缓存
│   └── txt/
│       ├── <id>.txt          # 总结
│       ├── <id>.zh.txt       # 译文（外文条目）
│       └── <id>.orig.txt     # 原文
├── data/                     # 本地派生运行态（gitignored）
│   ├── history.db            # SQLite FTS5 历史脉络检索库
│   └── traces/               # Agent 运行轨迹与工具台账 JSON
├── lib/                      # 零依赖核心模块（config / llm / fetcher / wechat / state / site_template / feishu / harness/）
│   └── harness/              # L1 运行底座（JsonBoundary / Role&Prompt / DualGateQC / ToolLedger / PolicyGate / AgentLoop&TraceRecorder / GoldenRunner）
├── tests/                    # 零网络离线单元测试与 Golden 评测集
├── selector.py               # 选刊：scan / list / pick / ingest / status
├── writer.py                 # 精读：run
├── qc.py                     # 审稿：pending / review / report / approve / reject / unpublish
├── build.py                  # 选刊唯一发布程序：校验哈希 -> 构建 site/ -> --deploy 推送 gh-pages
├── wx.py                     # 微信公众号单篇免登录直抓与公众号绑定
├── cli.py                    # 统一控制面（人工 / 定时任务 / Agent --json）
├── listener.py               # 飞书群消息指令路由
└── deploy/                   # Linux systemd timer 与 macOS launchd 模板
```

## 状态流转与防篡改门禁

1. 条目 ID 由规范化链接的 `sha1[:12]` 唯一确定。
2. 选刊执行 `selector.py scan` 扫描 `config/feeds.json`，去重后依据 `config/criteria.md` 打分写入 `inbox.json`；人工点选后执行 `selector.py pick <id>`（或直投 `selector.py ingest <url>`），在 `curated_meta.json` 标记 `ready`。
3. 精读执行 `writer.py run`，抓取完整原文写入 `curated/<id>.source.txt`，检索本地 `data/history.db` 历史脉络，基于 `curated/<id>.source.txt` 产出 `curated/<id>.txt`（及外文 `curated/<id>.transcript.txt`），状态更新为 `drafted`。
4. 审稿执行 `qc.py review <id>`（或 `qc.py review --all`），先通过 `DualGateQC` 确定性规则门禁（禁词、首部裸链接、元信息导语、动态字数与结构校验）拦截明确违规项并短路跳过大模型调用，通过后再对照完整原文与正文配图执行语义审计；原文副本完整留存至 `qc/originals/<id>.md`，结论、审核阶段、审核方式与三个文件当时的 SHA-256 写入 `qc/status.json` 与 `qc/reports/<id>.json`。被拦条目通过 `qc.py report` 输出具体段落交由人工决定 `approve`、`reject` 或退回精读修正。
5. 选刊执行 `build.py`（或 `build.py --deploy`），逐条校验 `qc/status.json` 状态为 `pass` 或 `approved_by_human` 且 `curated/` 文件实时 SHA-256 与审稿记录一致。部署站点与推送飞书等外部写操作受 `PolicyGate` 与显式 `GrantKey` 约束；全角色调用均经 `JsonBoundary` 解析并由 `TraceRecorder` 生成通过 `validate_trace_schema` 校验的执行轨迹写入 `data/traces/`。部分条目被拦时，其余合格条目照常发布并明确报告阻塞项。`--deploy` 仅向 `gh-pages` 分支提交 `site/` 构建产物，不改写 `main` 分支历史。

## 网页与发布产物契约

`build.py` 产出的 `site/` 目录直接对应 GitHub Pages 站点根目录（`gh-pages` 分支 `/`）：

- `site/index.html` 内联精简条目索引 `RAW`，正文文本经 `txt/<id>.txt`、`txt/<id>.zh.txt`、`txt/<id>.orig.txt` 按需加载并由 `sw.js` 缓存。
- 外文条目展示「总结 / 译文 / 原文」三标签，中文条目展示「总结 / 原文」双标签；所有条目始终保留完整原文标签。
- 网页侧栏支持来源筛选、标题检索、仅未读过滤、发布时间/加入时间排序、日期/来源/分类分组，阅读区支持悬停切换中英标题、全文复制与 `j/k`、`t`、`←/→` 快捷键。
