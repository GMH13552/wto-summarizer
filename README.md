# WTO 争端报告摘要生成系统

**基于 LoRA 微调 BART 的 WTO 国际贸易争端报告自动摘要系统**

把 WTO 争端解决报告的**完整文书**（PDF / DOCX / TXT）自动转成官方风格的"一页案件摘要"。

- **技术方法**：规则抽取管线（清洗/切章/claim 块/以裁定句为中心开窗）+ `facebook/bart-large-cnn` + LoRA 微调生成（一套适配器，靠 `[MEASURE]` / `[FINDING]` 提示词标签切换任务）
- **任务对象**：WTO 争端解决报告（Panel Report / Article 21.5 / Article 25 仲裁裁决）
- **应用场景**：国际贸易纠纷案件快速阅读、教学案例生成、法律文本摘要研究

> ⚠ **免责声明**：本系统输出仅为技术演示，**仅供参考、不构成法律意见**；正式使用前需对摘要内容与条款引用进行人工审核。

配套文档（建议按顺序阅读）：
- [项目总览（整合版）](docs/项目总览.md)：一页概览、关键数字、课程要求对照、材料清单与阅读顺序
- [数据说明](docs/数据说明.md)：数据来源、规模、预处理、弱监督标注与质量保障
- [代码说明](docs/代码说明.md)：项目结构、模块与接口、超参数、复现命令
- [实验报告（初稿）](docs/实验报告.md)：主实验 / 基线对比 / 消融 / 错误分析 / 人工评测方案
- [人工评测表](docs/human_eval_sheet.csv)：20 条分层抽样样本的四维评分模板（已填分）
- [人工评测结果](docs/人工评测结果.md)：20 条评分、逐条分析与 ROUGE 对照

---

## 1. 环境要求

| 项 | 要求 |
|---|---|
| Python | 3.10 – 3.13（本机 3.13 实测通过） |
| GPU | NVIDIA，显存 ≥ 8 GB（RTX 4060 Laptop 实测流畅；显存越大越快） |
| 磁盘 | ≈ 2 GB（底座模型 1.5 GB + 适配器 18 MB + 数据 2 MB） |
| 网络 | 首次运行需下载底座模型；国内建议 `HF_ENDPOINT=https://hf-mirror.com` |

CPU 也能跑，但一条摘要要几十秒到几分钟，不建议演示用。

## 2. 安装

```bash
cd wto_summarizer
python -m venv .venv --system-site-packages   # 复用系统里已装好的 CUDA torch 可省约 2 GB 下载
.venv\Scripts\python.exe -m pip install -r requirements.txt    # Windows
# source .venv/bin/activate && pip install -r requirements.txt  # Linux / macOS
```

GPU 环境建议使用 CUDA 版 torch（如 `pip install torch --index-url https://download.pytorch.org/whl/cu124`），
默认从 PyPI 装的 CPU 版会显著变慢。

## 3. 启动

```bash
run.bat                # Windows（自动使用项目 .venv、设置 HF 镜像与缓存目录）
bash run.sh            # Linux / macOS
```

然后浏览器打开 **http://localhost:8000**。启动时会加载底座模型（若 `.hf/` 无缓存则自动下载，约 1.5 GB）。

## 4. 数据

数据来自 WTO 公开报告与官方《One-Page Case Summaries, 1995–2025》（2026 版）：

- **数据全集**：280 对（原文 → 官方一页摘要）/ 224 个案件（Original 233 / Article 21.5 44 / Article 25 3），
  156 对补齐上诉机构（AB）报告；专家组报告文本约 **2.62 亿字符**，官方摘要约 **108 万字符**；
- **仓库自带**：`data5/test.jsonl`（230 条模块级测试样本，来自 45 条记录 / 34 个案件；MEASURE 43 / FINDING 187）；
  `data6/`（8 份完整文书 + 官方摘要，用于端到端演示）；**数据集抽取文本（约 841 MB / 1,435 个 TXT）随仓库提供于 `data_build/raw/`，原始 PDF（约 612 MB）不随仓库提交**；
- **构建脚本与索引**：`data_build/`（5 个构建/核验脚本 + 280/267 条索引 + 核验报告）；
  **文本数据已随仓库提供在 [data_build/raw/](data_build/raw/README.md)**，缺失的 PDF 按 [data_build/README.md](data_build/README.md) 补齐，或从零重建（约 1–2 小时、下载约 600 MB）；
- 数据来源、配对规则、字段、质量保障与划分方式详见 [数据说明](docs/数据说明.md)。

> 测试集按案件划分（34/224 个案件作 test，同案件不跨集）；数据采用弱监督——官方摘要直接作为监督目标，
> 证据段由报告结构自动定位，无需人工撰写参考摘要。

## 5. 三个页面

### ① 完整文书（默认）
左栏是 **8 份完整 WTO 报告**（7 万–21 万字符，覆盖 Original / Article 21.5 / Article 25）。
点一份 → 服务端对**完整原文**跑管线：

```
PDF/纯文本  →  清洗（页码/页眉/脚注/目录/断行）
            →  切 Part（Panel / Appellate Body）
            →  切章节（罗马 + 阿拉伯双编号体系）
            →  切 claim 块（A./B./C. 子标题）
            →  每个 claim 块：定位裁定段 → 以裁定句为中心开窗（≤1024 token）
            →  逐块生成 → 拼装成 1./2. 两节摘要
```

结果给出：生成的摘要、**与官方摘要的 ROUGE**、逐块生成结果、以及"抽取过程"表
（哪个章节被选中、原文多大、送进模型多少、涉及哪些条款）。

也可以点上传框，拖入自己的 **PDF / DOCX / TXT**。

### ② 逐条评测
用 test 集里带参考摘要的样本做**逐条对照**，直接看每条 bullet 的 ROUGE。
这一栏的输入是"已抽取的证据段"（模型真实输入），用于检验模型而不是演示完整流程。

勾选左侧「基线对比」后，同一条样本会**同时用零样本 BART（未加载 LoRA）**生成一次，
页面给出"基线 vs 微调"的 ROUGE 对照表和两段生成文本——用于满足实验报告里
"基线方法与改进方法对比"的要求。

### ③ 完整案例
一份文书的端到端案例页：原文结构 → 抽取出的证据 → 模型生成 → 官方摘要并排对照。

## 6. 目录结构

```
wto_summarizer/
├── run.sh / run.bat            启动脚本
├── requirements.txt
├── README.md                   本文件（环境 / 数据放置 / 运行命令）
├── baseline_compare.py         基线对比评测（零样本 BART vs LoRA，230 条 test）
├── ablation_compare.py         消融实验（任务标签 / 证据截断，100 条子集）
├── baseline_vs_lora.json       基线对比逐条结果（评测产物）
├── ablation_results.json       消融实验逐条结果（评测产物）
├── app/
│   ├── server.py               FastAPI 服务（主模型 + 零样本基线懒加载、REST 接口）
│   ├── app_pipeline.py         文书处理管线（清洗 / 切章 / 抽取）
│   ├── index.html              前端（单文件，无构建，三页面 + 结果缓存）
│   └── make_casestudy.py       生成预置案例页（开发辅助脚本）
├── data_build/                 数据构建与索引（280 对/267 对索引、5 个脚本、核验报告）
│   ├── scripts/                数据构建与核验脚本
│   ├── index/                  280 条主索引 / 267 条去重索引（JSONL + CSV）
│   ├── metadata/               上游数据卡 / 完整性核验 / AB 补齐记录 / 输入长度报告
│   └── raw/                    随仓库提供的文本数据（1,435 个 TXT，约 841 MB；PDF 未随仓库提供）
├── docs/                       项目总览 / 数据说明 / 代码说明 / 实验报告 / 人工评测
├── model/lora_bart_wto/        LoRA 适配器 + tokenizer（18 MB）
├── data6/
│   ├── docs.json               8 份默认文书的元数据（含官方摘要）
│   └── docs/*.txt              8 份完整报告原文
├── data5/test.jsonl            230 条逐条评测样本（来自 45 条记录 / 34 个案件）
├── demo/                       预生成案例页 HTML
└── .hf/                        底座模型缓存（首次运行自动下载，约 1.5 GB）
```

## 7. 接口

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/` | 前端页面 |
| GET | `/api/health` | 设备、适配器、版本 |
| GET | `/api/samples` | 默认完整文书列表 |
| GET | `/api/testsamples` | 逐条评测样本（带参考） |
| POST | `/api/summarize_doc` | `{id}` 对默认文书跑完整流程 |
| POST | `/api/summarize` | `{text}` 对任意全文跑流程 |
| POST | `/api/extract` | 上传 PDF/DOCX/TXT → 抽纯文本 |
| POST | `/api/generate` | `{tag, items[], compare_base?}` 逐条生成（可带 target 算 ROUGE；`compare_base=true` 时同时跑零样本基线并返回基线结果） |
| GET | `/casestudy` | 案例页 |

## 8. 实测效果

### 8.1 作者原始实验记录

在 35 个**从未参与训练**的案件（test 集 230 条）上：

| | MEASURE R1 | FINDING R1 | 总体 R1 / R2 / RL |
|---|---|---|---|
| 零样本 BART | 33.2 | 28.3 | 29.2 / 9.0 / 19.0 |
| **+ LoRA 微调** | **45.0** | **40.8** | **41.5 / 21.6 / 31.0** |

完整文书端到端（拼装摘要 vs 官方一页摘要）：ROUGE-1 约 **47–55**。

### 8.2 基线对比（零样本 BART vs LoRA 微调，可复现）

- **基线**：同一个 `facebook/bart-large-cnn` 底座，**不加载 LoRA 适配器**（zero-shot）
- **改进**：底座 + `model/lora_bart_wto`（项目默认方案）
- **数据**：`data5/test.jsonl`（230 条 / 34 个案件（41 条 case 记录），全部是 test split）

复现命令：

```bash
python baseline_compare.py            # 全量 230 条，约 20 分钟（RTX 4060 笔记本）
python baseline_compare.py --limit 40 # 快速试跑
```

本机实测（RTX 4060 Laptop 8GB，transformers 5.27，bf16，beam=4，max_new=256）：

| 模型 | 样本数 | ROUGE-1 | ROUGE-2 | ROUGE-L | 平均生成长度(词) |
|---|---|---|---|---|---|
| 基线：零样本 BART | 230 | 29.1 | 9.1 | 19.0 | 57 |
| 改进：BART + LoRA | 230 | **42.3** | **21.9** | **31.3** | 58 |

| 模块 | 样本数 | 基线 R1 / R2 / RL | LoRA R1 / R2 / RL | R1 提升 |
|---|---|---|---|---|
| MEASURE | 43 | 33.2 / 16.0 / 24.1 | 46.5 / 27.1 / 37.4 | +13.4 |
| FINDING | 187 | 28.2 / 7.5 / 17.9 | 41.3 / 20.7 / 29.9 | +13.1 |

逐条 ROUGE-1 对比：**LoRA 胜 205 条 / 基线胜 25 条 / 持平 0 条**（230 条），总体 R1 提升 **+13.1 个点**。
逐条预测与 ROUGE 已写入 `baseline_vs_lora.json`，可直接用作报告附录或错误分析材料。

> 网页端也能交互查看：**逐条评测 → 勾选「基线对比」→ 点任意样本**，
> 会同时显示基线/微调两段生成文本和 ROUGE 对照表（数据来自 `/api/generate` 的 `compare_base=true`）。

### 8.3 消融实验（可复现）

在 test 集前 100 条子集上（MEASURE 22 / FINDING 78，16 个案件），对 LoRA 模型做推理期消融：

| 条件 | ROUGE-1 | ROUGE-2 | ROUGE-L | 平均长度(词) |
|---|---|---|---|---|
| 主实验：完整输入 + 任务标签 | 42.0 | 20.5 | 30.0 | 57 |
| 消融 1：去掉任务标签 `[MEASURE]/[FINDING]` | 40.8 | 19.1 | 28.9 | 59 |
| 消融 2：证据截断到 512 token | 41.1 | 20.0 | 29.6 | 55 |
| 参考：零样本基线（同子集） | 29.2 | 9.3 | 19.1 | 56 |

复现：`python ablation_compare.py --limit 100`（结果写入 `ablation_results.json`）。
结论：任务标签与完整证据窗口各贡献约 +1.2 / +0.8 ROUGE-1，主要提升仍来自 LoRA 微调本身（同子集 +12.8）。

### 8.4 文档、错误分析与人工评测

- **文档**：数据/代码/实验的完整说明见 `docs/`（[数据说明](docs/数据说明.md)、[代码说明](docs/代码说明.md)、[实验报告](docs/实验报告.md)）；
- **错误分析**：实验报告第 9 节给出 5 个典型失败样例（协定张冠李戴、措施类型误判、多要点压缩不当、只答程序不答实体、模板化偏置输给基线），逐条预测见 `baseline_vs_lora.json`；
- **人工评测**：四维（准确性/完整性/自然度/合规性）5 分制方案见实验报告第 10 节；20 条分层抽样已完成评分：
  总体准确性 3.3±1.1、完整性 3.1±0.99、自然度 4.1±0.30、合规性 5.0（MEASURE 质量均分 3.8 vs FINDING 2.6）。
  逐条分数见 [human_eval_sheet.csv](docs/human_eval_sheet.csv)，分析见 [人工评测结果.md](docs/人工评测结果.md)；
- **免责声明**：技术输出仅供参考、不构成法律意见，正式使用需人工审核（网页顶部同步展示）。

## 9. 已知限制

1. **claim 块粒度**取决于报告自带的子标题；没有子标题的文书（如部分仲裁裁决）会按段落分组兜底
2. 只从 **Panel 部分**取 FINDINGS；仅当文本里带 `[APPELLATE BODY REPORT]` 标记时才拼上诉机构段落
3. 生成的**条款引用**由"最近邻句子"推断协定名，个别情况仍可能张冠李戴
4. 官方摘要的头部表格（当事人 / 协定 / 时间线）**不生成**——规则抽取实测准确率仅 7%–48%，建议由元数据填充
5. 训练数据覆盖率有限（FINDING 模块输入对摘要要点的内容覆盖约 49%），细节会丢
6. **训练脚本未随本仓库提供**（仅含 LoRA 适配器、推理与评测代码）；**数据集文本已随仓库提供在 `data_build/raw/`**（PDF 需按 `data_build/README.md` 重建），训练侧仍只能部分复现
7. 微调模型存在**模板化偏置**，对少见案件类型可能不如零样本基线（见实验报告错误分析案例 5）
8. 输出仅为技术演示，**不构成法律意见**，正式使用需人工审核

## 10. 常见问题

**Q: 启动报 `Address already in use`**
改端口：`PORT=8001 bash run.sh`

**Q: 下载底座模型卡住**
确认 `HF_ENDPOINT=https://hf-mirror.com`；或手动下载后放到 `./.hf/` 下。

**Q: 生成的摘要是空的 / 报"未识别到 FINDINGS"**
上传的文本里没有 `FINDINGS` / `ANALYSIS` / `CONCLUSIONS` 章节标题。请确认传的是**报告正文**，而不是封面或摘要页。

**Q: 想换自己的模型**
```bash
WTO_ADAPTER=/path/to/adapter WTO_CKPT=facebook/bart-large-cnn bash run.sh
```

**Q: 怎么复现基线对比 / 消融实验？**
```bash
python baseline_compare.py                 # 零样本 BART vs LoRA，全量 230 条
python ablation_compare.py --limit 100     # 任务标签 / 证据截断消融
```
结果分别写入 `baseline_vs_lora.json` 和 `ablation_results.json`；网页「逐条评测」里勾选「基线对比」也可单条交互查看。
