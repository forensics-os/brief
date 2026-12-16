# Forensics Brief

电子数据取证（DFIR）行业情报流水线与静态阅读站点，纯 Python 3 标准库实现，零第三方依赖。网页阅读模板参照 `EvilIrving/mediabrief-daily`，通过 GitHub Pages 对外提供阅读页。

在线阅读：`https://forensics-os.github.io/brief/`

## 三角色分工

详细架构与数据契约见 [ARCHITECTURE.md](ARCHITECTURE.md)，各角色职责全文见 [roles/](roles/)：

1. 选刊（[selector.py](selector.py) + [build.py](build.py)）：唯一选题方与发布方。扫描 [config/feeds.json](config/feeds.json)，依据 URL `sha1[:12]` 去重并用 `deepseek-v4.1-flash`（`low` 推理档）参照 [config/criteria.md](config/criteria.md) 打分入 `inbox.json`；点选后在 `curated_meta.json` 标为 `ready`；审稿过关后经 `build.py --deploy` 核验正文 SHA-256 哈希、生成 `site/` 并推送至 `gh-pages` 分支。
2. 精读（[writer.py](writer.py)）：唯一写稿方。处理 `ready` 条目，产出 `curated/<id>.txt`（中文总结）、`curated/<id>.transcript.txt`（外文完整中文译文）与 `curated/<id>.source.txt`（完整原文）。
3. 审稿（[qc.py](qc.py)）：上线前唯一质量门。支持 `pending`、`review <id>`、`report`、`approve`、`reject`、`unpublish`，通过 `opencode-go/deepseek-v4.1-flash`（`high` 推理档）对照完整原文核查并留存原文副本至 `qc/originals/<id>.md`，结果与哈希写入 `qc/status.json` 与 `qc/reports/<id>.json`。

## 本地配置

复制 `.env.example` 为 `.env` 并填入 `OPENCODE_GO_API_KEY`（`.env` 已被 `.gitignore` 忽略，不提交到仓库）：

```bash
cp .env.example .env
```

全流程统一使用 [config/models.json](config/models.json) 中的 `deepseek-v4.1-flash`。如需启用飞书群推送或微信公众号后台追踪，在 `.env` 补全对应变量即可；未配置公众号后台 Cookie 时，默认已启用基于 Ego Lite 的免登录公众号聚合 `wx-doonsec`、月度索引 `wx-sec-profile` 与单篇直抓工具 [wx.py](wx.py)。

## 常用命令

```bash
# 查看当前状态与待点选高分候选
python3 cli.py status

# 1. 选刊：扫描信源并打分
python3 selector.py scan --min-score 65 --top 15

# 2. 选刊：点选候选条目，或直接投喂外部链接 / 微信公众号文章
python3 selector.py pick <id1> <id2>
python3 selector.py ingest "https://example.com/article" --source "来源名"
python3 wx.py pull "https://mp.weixin.qq.com/s/..." --run

# 3. 精读：抓取原文、产出总结与完整译文
python3 writer.py run --workers 3

# 4. 审稿：查看待审、逐篇审查、查看被拦报告与人工裁决
python3 qc.py pending
python3 qc.py review --workers 3
python3 qc.py report
python3 qc.py approve <id> --note "人工核对通过"
python3 qc.py reject <id> --note "不发"
python3 qc.py unpublish <id>

# 5. 选刊：构建静态站并部署至 GitHub Pages（gh-pages 分支）
python3 build.py
python3 build.py --deploy

# 本地查看构建出的静态站
python3 -m http.server -d site 8080
```

## 定时监控与 Agent 操控

- Linux 服务器定时监控模板见 [deploy/forensics-brief-daily.service](deploy/forensics-brief-daily.service) 与 [deploy/forensics-brief-daily.timer](deploy/forensics-brief-daily.timer)。
- macOS 本机定时模板见 [deploy/com.forensics-os.brief.daily.plist](deploy/com.forensics-os.brief.daily.plist)。
- AI Agent 操控契约见 [SKILL.md](SKILL.md)，支持 `cli.py --json` 结构化调用。
