---
name: forensics-brief
description: 控制 Forensics Brief 电子数据取证情报流水线（选刊监控、单篇精读更新、审稿裁决与 GitHub Pages 发布）。用于查询候选、自动扫描全网与公众号更新、指定更新某篇文章或任意链接，以及处理审稿拦截与下线。
---

# Forensics Brief 操控契约

本技能用于让上层 Agent 精确调用本地或服务器上的 `forensics-os/brief` 流水线。选刊（`selector.py` + `build.py`）、精读（`writer.py`）、审稿（`qc.py`）三个职责分离脚本保持严格隔离，Agent 通过 `cli.py --json` 或各角色脚本交互。

## 常用操控命令

1. 查看当前状态与待点选高分候选：

```bash
python3 cli.py status --json
```

2. 执行每日全量监控或只扫指定信源：

```bash
python3 cli.py monitor --min-score 65 --top 15 --json
python3 cli.py monitor --feeds magnet-forensics,wx-sec-profile --json
```

3. 指定更新某一篇（传 inbox 里的 12 位 ID，或直接传任意网页 / 微信公众号 `mp.weixin.qq.com/s/...` 链接）：

```bash
python3 cli.py update-one <12位ID或URL> --json
python3 cli.py update-one <12位ID或URL> --deploy --json
```

返回值 `stage` 含义：
- `published`：精读与审稿均已通过，已构建 `site/`（加 `--deploy` 时已推送至 `gh-pages`）。
- `qc_blocked`：审稿质量门禁拦截，`qc.issues` 与 `qc.blocked_excerpts` 包含具体违规项与段落，交由人工确认后决定放行、打回或拒绝。
- `writer` 失败：原文抓空或触发反爬，不凭空补写正文。

4. 审稿与人工裁决：

```bash
python3 qc.py pending
python3 qc.py review <id>
python3 qc.py report

python3 qc.py approve <id> --note "人工核对通过"
python3 qc.py reject <id> --note "不发"
python3 qc.py unpublish <id> && python3 build.py --deploy
```

5. 启停信源与发布站点：

```bash
python3 cli.py feeds --json
python3 cli.py feeds --enable wx-xiaoxie,wx-hunter --json
python3 build.py --deploy
```
