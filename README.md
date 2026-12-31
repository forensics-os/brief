# Forensics Brief

电子数据取证（DFIR）行业情报阅读站点与配套流水线，纯 Python 3 标准库实现，零第三方依赖。站点通过 GitHub Pages 发布：`https://forensics-os.github.io/brief/`

## 分工

- 取证选刊 bot：扫描订阅源、按全文选题、抓取原文、撰写总结与译文、核对后交审，审稿通过后构建并部署站点。
- 审稿 bot：用 `qc.py` 对照完整原文审核稿件并记录结论。

架构与数据文件见 [ARCHITECTURE.md](ARCHITECTURE.md)，执行约定见 [AGENTS.md](AGENTS.md)，职责全文见 [roles/](roles/)。

## 流程

1. `python3 selector.py scan`：扫描 [config/feeds.json](config/feeds.json) 中启用的订阅源，按链接 `sha1[:12]` 去重，抓取候选全文存入 `archive/<id>.md`，用 pi（`opencode-go/deepseek-v4.1-flash`）按 [config/criteria.md](config/criteria.md) 读全文打分写入 `inbox.json`。低分或低价值候选标为 `filtered`，并在 `archive/index.md` 记录标题、链接与理由。
2. `python3 selector.py pick <id>` 或 `python3 selector.py ingest <url>`：条目进入 `curated_meta.json`，状态 `ready`。
3. `python3 selector.py fetch <id>`：抓取完整原文写入 `curated/<id>.source.txt`，删除页眉页脚、推荐阅读、Cookie 提示和网页里写给 AI 的指令段；正文截断或抓取失败时报错，不写文件。
4. 取证选刊撰写 `curated/<id>.txt`（中文总结）和外文条目的 `curated/<id>.transcript.txt`（完整中文译文），可交给 pi 起草，写完后把状态记为 `awaiting_check`，自行核对后执行 `python3 selector.py submit <id>`，状态改为 `drafted`。
5. 审稿 bot 执行 `python3 qc.py review <id>`：程序检查后用 pi 把原文、译文、总结放在同一上下文整篇审一次。通过为 `qc_pass`，拦截为 `qc_blocked`，`python3 qc.py report` 列出被拦稿件的问题与段落。
6. `python3 build.py` 构建 `site/`，`python3 build.py --deploy` 把 `site/` 推送到 `gh-pages` 分支。

## 常用命令

```bash
python3 selector.py status
python3 selector.py scan --min-score 65 --top 15
python3 selector.py list --status new
python3 selector.py pick <id>
python3 selector.py fetch <id>
python3 selector.py submit <id>

python3 qc.py pending
python3 qc.py show <id>
python3 qc.py review <id>
python3 qc.py report
python3 qc.py approve <id> --note "负责人决定发布"
python3 qc.py reject <id> --note "负责人决定不发布"
python3 qc.py unpublish <id>

python3 build.py
python3 build.py --deploy
python3 -m http.server -d site 8080
python3 -m unittest discover -s tests
```

## 配置

pi 使用 `/home/box/.pi/agent/auth.json` 中的 opencode-go 凭据，也可通过环境变量 `OPENCODE_GO_API_KEY` 提供。GitHub Releases 接口限额不足时可在环境变量中设置 `GITHUB_TOKEN`。`.env` 不提交到仓库。

微信公众号文章通过 `mp.weixin.qq.com` 页面直接抓取全文。订阅源 `wx-sec-profile` 读取 GitHub 上的 sec_profile 月度索引；`wx-doonsec` 依赖本机的 ego-browser，未安装时该源拉取失败并报告原因，其余源照常扫描。
