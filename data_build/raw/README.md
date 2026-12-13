# 原始数据（文本部分，raw）

本目录按 [`../README.md`](../README.md) 的「方式 A」约定，放置上游工作区的数据。
仓库只提交了**抽取后的文本**（1,435 个 `.txt`，约 841 MB）；**原始 PDF（约 612 MB）未提交**，需要时按下文重建。

## 1. 目录清单

```
raw/
├── dataset/
│   ├── text/       1,152 个 TXT（837.4 MB）—— 逐样本的正文 / 摘要 / 合并文件
│   └── summaries/    280 个 TXT（1.1 MB）—— 逐样本官方摘要
└── source/
    └── worldtradelaw_fallback/  3 个 TXT（2.4 MB）—— 4 份扫描版官方 PDF 的可搜索兜底文本
```

## 2. `dataset/text/` 文件类型

| 后缀 | 数量 | 大小 | 含义 |
|---|---|---|---|
| `*_report.txt` | 280 | 253.5 MB | 专家组报告正文 |
| `*_ab.txt` | 156 | 55.4 MB | 上诉机构（AB）报告正文（仅含上诉程序的样本） |
| `*_full.txt` | 156 | 217.5 MB | **完整输入** = 专家组报告 + AB 报告（训练建议使用） |
| `*_summary.txt` | 280 | 1.1 MB | 官方一页摘要（**训练目标**） |
| `*_pair.txt` | 280 | 310.0 MB | 人工检查用：官方摘要 + 完整输入拼接 |

没有上诉程序的 124 条样本没有单独的 `*_full.txt`，其 `full_text_file` 直接指向 `*_report.txt`（未重复提交正文副本）。

## 3. 怎么使用

训练 / 评测入口是主索引 [`../index/wto_report_summary_pairs.jsonl`](../index/wto_report_summary_pairs.jsonl)（280 条；去重版 267 条）：

- `full_text_file`：完整输入（专家组 + AB）；
- `summary_text_file`：官方摘要（目标）；
- `report_text_file`：消融对照用，仅专家组报告。

> ⚠ 索引里的路径字段是**上游工作区的绝对路径**（`C:\Users\...`），克隆本仓库后需按文件名重新拼接：

```python
import json
from pathlib import Path

RAW = Path("data_build/raw")
records = [json.loads(line) for line in open("data_build/index/wto_report_summary_pairs.jsonl", encoding="utf-8")]
for r in records:
    src = RAW / "dataset" / "text" / Path(r["full_text_file"]).name     # 完整输入
    tgt = RAW / "dataset" / "text" / Path(r["summary_text_file"]).name  # 官方摘要
    text = src.read_text(encoding="utf-8")
    summary = tgt.read_text(encoding="utf-8")
```

## 4. 可由脚本再生成的冗余文件

`*_pair.txt` 与 `*_full.txt` 都可由原始组件拼接得到，用不到时可直接忽略：

- `*_full.txt` = `*_report.txt` + `*_ab.txt`（由 `../scripts/supplement_ab_reports.py` 生成）；
- `*_pair.txt` = `*_summary.txt` + `*_full.txt`（人工检查用）。

## 5. 未提交的 PDF

| 缺失内容 | 目标位置 | 说明 |
|---|---|---|
| 280 份专家组报告 PDF | `dataset/reports/` | 491.7 MB，`../scripts/build_wto_dataset.py` 自动下载 |
| 156 份上诉机构报告 PDF | `dataset/reports_ab/` | 113.4 MB，`../scripts/supplement_ab_reports.py` 自动下载 |
| 官方摘要合订本 PDF + 网页快照 | `source/` | 4.3 MB：`dispu_settl_1995_2025_e.pdf`、`panel.html`、`ab.html` |

按 [`../README.md`](../README.md) 的**方式 B** 从零重建，即可补齐 PDF 并重新生成全部文本（联网，约 1–2 小时）。

## 6. 来源与许可

- 原始报告与官方摘要：© World Trade Organization，仅用于课程研究与教学，引用时注明文档编号与官方出版物；
- 3 份兜底文本：WorldTradeLaw 公开可搜索副本，仅用于 4 份扫描版官方 PDF 的文本抽取兜底（WTO-0002 / WTO-0026 的 panel 报告，WTO-0007 / WTO-0008 的 AB 报告）；
- 本目录文本均由 `../scripts/` 下的脚本自动生成，无手工编辑内容。
