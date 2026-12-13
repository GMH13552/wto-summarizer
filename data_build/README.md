# 数据构建与索引（data_build）

本目录是「WTO 争端报告—官方一页摘要」配对数据集的**构建脚本、索引、统计报告与文本数据**。
数据集**抽取文本（约 841 MB / 1,435 个 TXT）已随仓库提供**，位于 [`raw/`](raw/README.md)；原始 PDF（约 612 MB）体积较大**不随仓库提交**，可按本文档的说明重建。

## 1. 数据集概况

| 项 | 数值 |
|---|---|
| 配对样本 | **280 组**（原文 → 官方一页摘要）；去重索引 267 组（每份摘要唯一） |
| 覆盖案件 | **224 个**（WTO 官方 One-Page Case Summaries, 1995–2025，2026 版） |
| 报告阶段 | Original 233 / Article 21.5 44 / Article 25 3 |
| 全文覆盖 | 156 条记录补齐上诉机构（AB）报告（`reports_ab/`），完整输入 = 专家组报告 + AB 报告 |
| 摘要覆盖 | 48 条摘要提及 Article 21.5；22 条样本共享摘要（9 个摘要页对应多份报告） |
| 报告规模 | 专家组报告文本合计 **261,638,785 字符**（平均 93.4 万，最长 458.8 万） |
| 摘要规模 | 官方摘要合计 **1,078,899 字符**（平均 3,853） |
| 文件量 | 280 份 panel PDF（491.7 MB）+ 156 份 AB PDF（113.4 MB）+ 1,152 个文本文件（837.4 MB） |
| 随仓库提交 | **仅文本**：`raw/` 下 1,435 个 TXT（840.9 MB）= `dataset/text` 1,152 + `dataset/summaries` 280 + `source/worldtradelaw_fallback` 3；PDF 未提交 |
| 核验 | `metadata/validation_report.json`：status = pass，0 errors，3 warnings（版式差异） |

## 2. 目录内容

```
data_build/
├── README.md                        本文件
├── scripts/                         数据构建与核验脚本（5 个）
│   ├── build_wto_dataset.py         摘要页解析 + WTO Documents Online 配对 + PDF 下载 + 文本抽取
│   ├── patch_scanned_reports.py     2 份 panel 扫描版（WTO-0002/0026）补可搜索文本
│   ├── supplement_ab_reports.py     156 条 AB 报告补齐，生成 *_full.txt 完整输入
│   ├── finalize_ab_supplement.py    2 份 AB 扫描版（WTO-0007/0008）补丁、修正标记、重建 CSV
│   └── validate_wto_dataset.py      完整性核验（文件头/长度/重复/必需字段）
├── index/                           数据集索引（不依赖原始 PDF，可直接查看/划分）
│   ├── wto_report_summary_pairs.jsonl          280 条主索引（机器可读）
│   ├── wto_report_summary_pairs_dedup.jsonl    267 条去重索引（每份摘要唯一）
│   └── wto_report_summary_pairs.csv            280 条 CSV（Excel 查看）
├── metadata/
│   ├── 上游数据集说明.md            上游数据集的完整 README（字段说明、配对规则、使用建议）
│   ├── validation_report.json       完整性核验报告
│   ├── ab_supplement_report.json    AB 报告补齐记录
│   └── input_length_report.csv      280 条全文 token 估算（最长约 167 万 token，均超 262k 上限）
└── raw/                             随仓库提供的文本数据（约 841 MB，详见 raw/README.md）
    ├── dataset/text/                1,152 个 TXT（837.4 MB）：*_report / *_ab / *_full / *_summary / *_pair
    ├── dataset/summaries/           280 个官方摘要 TXT（1.1 MB）
    └── source/worldtradelaw_fallback/  3 个扫描版可搜索兜底文本（2.4 MB）
```

## 3. 原始数据放置与复现

原始数据分两部分：

- **随仓库提供（仅文本，约 841 MB）**：`raw/` 下已包含 `dataset/text/`（1,152 个 TXT）、`dataset/summaries/`（280 个 TXT）与 `source/worldtradelaw_fallback/`（3 个 TXT），各文件类型见 [`raw/README.md`](raw/README.md)；
- **未随仓库提供（PDF，约 612 MB）**：`dataset/reports/`（280 份 panel PDF）、`dataset/reports_ab/`（156 份 AB PDF）、`source/`（官方摘要合订本 PDF 与 2 个网页快照）。

**方式 A（补齐 PDF）**：把上游工作区里的 PDF 按下列结构放进 `raw/`，即可得到完整工作区：

```
data_build/raw/
├── source/       dispu_settl_1995_2025_e.pdf（官方摘要合订本）+ panel.html / ab.html
├── dataset/      reports/（280 份 panel PDF）、reports_ab/（156 份 AB PDF）、summaries/、text/
└── scripts/      与这里 scripts/ 相同（或用本目录的副本）
```

> ⚠ 索引中的 `report_file` / `summary_text_file` / `full_text_file` 保存的是**上游工作区的绝对路径**（`C:\Users\...`）。
> 在本仓库中使用时，请把 `data_build/raw/` 当作上游工作区根目录、按文件名拼接本地路径（示例见 [`raw/README.md`](raw/README.md)）。

**方式 B（从零重建，需联网，约 1–2 小时，下载约 600 MB）**：

```bash
# 在含 source/ 的工作区根目录执行（脚本会自建 dataset/ 与 cache/）
python scripts/build_wto_dataset.py --max-samples 300
python scripts/patch_scanned_reports.py
python scripts/supplement_ab_reports.py
python scripts/finalize_ab_supplement.py
python scripts/validate_wto_dataset.py
```

依赖：`requests`、`pypdf`（另见仓库根目录 `requirements.txt`）。

## 4. 与主项目（摘要系统）的关系

- 主项目只随仓库提供**测试集** `data5/test.jsonl`（230 条模块级样本，来自 45 个样本记录 / 34 个案件，
  即按案件划分出的 test 子集）与 8 份**完整文书**（`data6/`，用于端到端演示）；
- 测试集 train/val/test 划分按**案件**进行（同案件不跨集），避免同一案件的报告泄漏到测试集；
- 项目管线从 `full_text_file`（若为演示则用 `data6/docs/*.txt`）出发做抽取式证据筛选，
  官方摘要（`summary_text_file`）作为监督目标与评测 reference；
- 上游 README 的"使用建议"已说明：按案件划分、长文先做截断或章节级筛选、引用 WTO 版权。

## 5. 引用与许可

- WTO 原始报告与《One-Page Case Summaries》：© World Trade Organization，仅用于课程研究，引用时注明文档编号与官方出版物；
- 扫描版补文（WTO-0002/0026 panel、WTO-0007/0008 AB）：WorldTradeLaw 公开可搜索副本，仅作文本抽取兜底，官方 PDF 仍保留并可溯源；
- 本目录脚本与索引随课程作业提供，仅供教学与研究使用。
