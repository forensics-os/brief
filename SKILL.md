---
name: forensics-brief
description: 操作 Forensics Brief 电子数据取证阅读站点的扫描、选题、原文抓取、交审、审稿与发布命令。
---

# Forensics Brief 命令

取证选刊：

```bash
python3 selector.py status
python3 selector.py scan [--feeds id1,id2] [--limit N] [--no-score]
python3 selector.py list --status new
python3 selector.py pick <id>
python3 selector.py ingest <url> --source "来源名"
python3 selector.py fetch <id> [--force]
python3 selector.py submit <id>
python3 build.py
python3 build.py --deploy
```

审稿：

```bash
python3 qc.py pending
python3 qc.py show <id>
python3 qc.py review <id>
python3 qc.py review --all
python3 qc.py report
python3 qc.py approve <id> --note "..."
python3 qc.py reject <id> --note "..."
python3 qc.py unpublish <id>
```

`selector.py fetch` 在正文截断或抓取失败时退出码为 2，不写文件。`qc.py review` 有拦截或未审条目时退出码为 2。流程与状态见 [ARCHITECTURE.md](ARCHITECTURE.md)。
