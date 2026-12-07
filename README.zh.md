# LitReview

一个按 PRISMA 2020、PRISMA-ScR 和 JBI Manual 的要求做范围综述或系统综述的命令行工具：方案锁定、分轮检索、两位人工审稿人校准、AI 对人工的验证、按人工策略筛选、分歧裁决，以及需要报告的计数和偏离。建在 [LitKit](https://github.com/IU-Ultraman/LitKit) 之上。

**作者：** Zhaohui Wang (zw91@iu.edu)、Yu Huang (yh60@iu.edu)

**按步骤用它做一个综述：[docs/GUIDE.zh.md](docs/GUIDE.zh.md)。**

English: [README.md](README.md)。设计和每条规则的依据：[docs/WORKFLOW.zh.md](docs/WORKFLOW.zh.md)。Python 函数说明：[docs/API.md](docs/API.md)。

**现状（2026-11-21）。** 已完成：方案、分轮检索（RIS、PubMed MEDLINE、BibTeX 导入和去重）、摘要和全文筛选（校准、验证、三种人工策略、裁决）、全文获取（Europe PMC 开放获取、手动上传）和解析（PDF、JATS XML、HTML）、数据提取（表单、试提取、AI 提取、逐条人工核对）、`status` / `next` 命令、HTML 报告和 PRISMA 流程图，以及 2026 Agentic AI 综述的导入。LLM 分类器和提取器（两个模型加一个裁判，通过 OpenRouter）只用模拟回复测试过，还没有接真实模型跑过。另外已完成：结果表（研究特征表、汇总表）、质量评价，以及系统综述的效应数据、合并分析和 GRADE。还没有：通过 API 检索数据库。

## 安装

```bash
git clone https://github.com/IU-Ultraman/LitReview && cd LitReview
uv sync
uv run litreview --help
```

要在任何目录下直接用 `litreview`，每个终端先激活一次环境：

```bash
source .venv/bin/activate      # 在 LitReview 目录里执行；之后 `litreview` 就在 PATH 上
```

不激活的话，就在 LitReview 目录里用 `uv run litreview ...`，并用 `--project <目录>` 指定项目。每条命令都可以加 `--project`（默认是当前目录）；下面的例子都在项目目录里执行。

项目放在哪：`litreview init <名字>` 只给名字时，建在 LitReview 目录下的 `reviews/<名字>`（git 不跟踪 `reviews/`），`--project <名字>` 也到那里找。给一个路径（`./x`、`~/x`、`/x`、`a/b`）就建在指定位置；设置环境变量 `LITREVIEW_HOME` 可以改默认文件夹。

## 图形界面（GUI，在浏览器里）

操作员也可以不敲命令，直接用窗口。窗口是浏览器里的一个网页，只在本机运行（127.0.0.1）：左边列出所有阶段和状态；右边是选中阶段的详情，下一步会高亮，每个操作都是一个按钮。点按钮会弹出表单填参数（文件、检索式、轮次等），然后运行对应的 `litreview` 命令，输出显示在下方的日志里。工具栏可以导入交回的表、打开要发出的表、生成报告、导出结果。一步步的操作见 [docs/GUI.zh.md](docs/GUI.zh.md)。

```bash
uv run litreview gui                      # 打开上次的项目；或者 --project <名字或文件夹>
# --port 8765（默认）；--no-browser 只打印地址；Ctrl+C 停止
```

## 最需要记住的命令

```bash
litreview status    # 每个阶段：到了哪一步、在等什么、偏离项、下一条命令
litreview next      # 只打印下一条命令
```

不确定该做什么时就跑 `status`。例如：

```
✔ protocol        v1 locked 2026-11-20
✔ identification  300 unique records
▶ abstract        calibration round 1: 2 disagreements to resolve (R5)
      calibration round 1: κ 0.75 (0.42–1.00), agreement 92%, n 25
      → litreview adjudicate abstract
· retrieval       no abstract includes yet
deviations from the defaults (justify in the Methods or fix):
  R4 stages.fulltext.calibration.round_size = 6 (default 10)
next: litreview adjudicate abstract
```

`✔` 已完成 · `▶` 进行中 · `…` 在等人 · `✘` 未通过（看提示信息） · `·` 被阻塞（要先完成前面的阶段）。

## 一个综述的完整步骤

### 0. 建项目，锁定方案

```bash
litreview init my-review --type scoping  # 范围综述；系统综述用 --type systematic（不写会问你选哪个）
                                         # 建在 LitReview 目录的 reviews/my-review（或给一个路径）
cd my-review
```

然后编辑三个文件：

- **review.toml**：`reviewers` 填审稿人名字（至少两位），`adjudicator` 填负责裁决分歧的第三人；方案注册过就填 `registration`；再填 `[implementations]`。其他设置改了默认值的，都会被列为偏离。
- **protocol/protocol.md**：方案（研究问题、PCC 或 PICO、检索来源、计划的方法）。
- **protocol/criteria.md**：纳排标准，格式如下：

  ```markdown
  ## Question
  研究问题，原样交给审稿人和 AI。
  ## Inclusion
  1. ...                      <- I1
  ## Exclusion
  1. ...                      <- E1
  ## Full-text exclusion      （可选：需要读全文才能判断的标准）
  1. ...                      <- FT1
  ```

```bash
litreview protocol lock
```

方案锁定之前不能开始筛选。之后要改标准：`litreview protocol amend --reason "原因"`。受影响的阶段要重新校准、重新验证。

### 1. 检索

每个数据库的导出文件执行一次，最后对所有轮次一起去重：

```bash
litreview search run --source pubmed --round 1 --query "<检索式>"       # 通过 API 检索：pubmed、europepmc、arxiv
litreview search add pubmed.txt  --round 1 --source pubmed --query "<原样的检索式>" --date 2026-05-01
litreview search add embase.ris  --round 1 --source embase --query "..." --date 2026-05-01
litreview dedup
```

之后补充检索就是第 2 轮，命令相同。只筛新增的记录；如果标准和分类器都没变，原来的校准和验证结论继续有效。

### 2. 题目和摘要筛选

**a. 校准**（两位审稿人筛同一批文献，看不到 AI 的结果）：

```bash
litreview calibrate new abstract         # 抽 25 篇；每位审稿人一张表，放在 sheets/outbox/
# 审稿人填表（见"填表"），返回的表放到例如 sheets/inbox/
litreview import sheets/inbox/abstract-calibration-1-Zhaohui.csv sheets/inbox/abstract-calibration-1-Qinglin.csv
litreview adjudicate abstract            # 有分歧时：给裁决人一张表
litreview import sheets/inbox/abstract-adjudication-01.csv
```

一轮的通过条件是 κ ≥ 0.80 且一致率 ≥ 75%。重复 `calibrate new abstract`，直到最近一轮通过、并且至少做了两轮。某一轮没通过：先讨论分歧；需要改标准就 `protocol amend`，然后再抽一轮。

**b. 验证**（AI 对两位审稿人的共识）：

```bash
litreview validate new abstract          # 抽 100 篇新文献，两位审稿人都审
litreview import sheets/inbox/abstract-validation-1-*.csv
litreview adjudicate abstract            # 需要时，然后导入裁决人的表
litreview validate run-ai abstract       # AI 筛同一批文献；打印 κ、敏感度、特异度
```

通过条件是 κ ≥ 0.80 且敏感度 ≥ 0.95。没通过就改分类器或 prompt，再跑一次 `validate run-ai abstract`。

**c. 全量筛选：**

```bash
litreview screen run abstract            # AI 筛全部记录；a、b 没通过时拒绝执行
litreview screen export abstract         # 按人工策略给需要的人发表
litreview import sheets/inbox/abstract-screening-01-*.csv
litreview adjudicate abstract            # 分歧交给裁决人，再导入裁决人的表
```

`status` 显示 `✔ abstract` 时这个阶段就完成了。有新一轮检索后，对新增记录再跑一遍 `screen run` 和 `screen export`。

### 3. 全文获取

```bash
litreview fulltext retrieve                                   # 用配置好的获取器下载
litreview fulltext upload <paper_id> paper.pdf                # 手工找到的全文（.pdf、.xml、.html）
litreview fulltext unavailable <paper_id> --reason cannot-download   # 或 no-identifier、withdrawn、
                                                              # not-in-language、other --note "..."
litreview fulltext parse
```

`status` 会列出还在等上传的论文。

### 4. 全文筛选

和第 2 步一样的三步，把 `abstract` 换成 `fulltext`：`calibrate new fulltext`（每轮 10 篇），`validate new fulltext`（80 篇）和 `validate run-ai fulltext`，然后 `screen run`、`screen export`、`import`、`adjudicate`。每个全文排除都必须注明 criteria（例如 `E1` 或 `FT2`），不管是 AI 还是审稿人给的。

### 5. 报告

```bash
litreview report                 # 所有报告写到 reports/；也可以只生成几份：litreview report prisma status
litreview export                 # 整个过程从头到尾导出为 results/ 下的 CSV（每步一个文件夹）
                                 # results/10-synthesis 和 reports/synthesis.html：研究特征表、汇总表
                                 # results/figures：PRISMA 流程图、分布图、森林图（PDF、300 dpi PNG、SVG）
litreview appraise export|adjudicate      # 质量评价（protocol/appraisal_tool.md），两位审稿人
litreview effects export|adjudicate       # 系统综述：每篇研究每个结局的效应数据（protocol/outcomes.md）
litreview certainty export|adjudicate     # 系统综述：每个结局的 GRADE；合并分析见 reports/meta-analysis.html
```

每份报告是一个独立的 HTML 文件（用浏览器打开，可以直接发给合作者）：`status.html`、`prisma.html`（PRISMA 2020 / PRISMA-ScR 流程图，按检索轮次拆分）、`protocol.html`、`identification.html`、`retrieval.html`，以及每个筛选阶段的 `<stage>-calibration.html`、`<stage>-validation.html`、`<stage>-screening.html`。每份阶段报告最后有一段由数据生成、可以改写进论文 Methods 的文字。在所有阶段完成之前，流程图会标明"Not final"，并用灰色显示还在等待的记录。数据有任何变化后重新生成即可。

### 6. 数据提取

```bash
litreview form confirm                  # 第一次：在 protocol/extraction_form.md 写一个模板
# 编辑 protocol/extraction_form.md，然后：
litreview form confirm                  # 表单改了就是新版本（试提取和 AI 记录重新来）
litreview extract pilot new             # 试提取（JBI）：两位审稿人盲提同样 3 篇
litreview import sheets/inbox/extraction-pilot-1-*.csv
litreview extract pilot run-ai          # AI 提取同样几篇
litreview extract adjudicate            # 两人不一致的地方，然后导入裁决人的表
litreview extract run                   # AI 提取所有纳入研究；试提取没通过会拒绝
litreview extract export                # 核对表：每条 AI 记录由一位审稿人核对
litreview import sheets/inbox/extraction-verification-01-*.csv
litreview extract adjudicate            # 改动交给裁决人确认，然后导入那张表
```

表单是一个 markdown 表格，每个字段一行：

```markdown
| Field | Type | Description |
| --- | --- | --- |
| study_design | category: rct \| cohort \| other | 研究设计 |
| country | list | 数据来源国家 |
| sample_size | number | 分析的人数 |
| aim | text | 作者写的研究目的 |
```

类型：`text`、`number`、`boolean`、`category: a \| b`、`list` 或 `list: a \| b`。两位审稿人之间的一致率和 AI 与两人共识的一致率都达到 80% 时试提取通过（`stages.extraction.pilot`）；自由文本字段只比较"有没有报告"。最终结果在 `data/extraction/table.csv`，每篇研究一行。质量评价、合并分析和 GRADE 见 `docs/GUIDE.zh.md` 3.7 节。

## 填表

表是 `sheets/outbox/` 里的 CSV 文件，命名为 `<阶段>-<用途>-<轮次或批次>-<审稿人>.csv`。审稿人只填下面几列，其他列不要改：

| 列 | 填什么 |
| --- | --- |
| `decision` | `include` 或 `exclude`（没有 "unsure"：由人来决定） |
| `failed_criteria` | 排除时不满足的标准，例如 `E1` 或 `E1; FT2`（全文阶段必填） |
| `confidence` | `high`、`medium` 或 `low`（可选） |
| `notes` | 需要留下的说明，例如依据在文中的位置 |

`text` 是摘要，或者全文文件的路径。`shown` 是 AI 的决定；盲审表（校准、验证，以及默认策略下的筛选）里这一列是空的。没填 decision 的行会跳过，所以一张表可以分几次返回、多次导入（每位审稿人以最后一次为准）。如果有行的论文不在这张表上、审稿人名字被改了、decision 不是 include/exclude、标准编号不存在，或者缺少必须的理由，整张表都不会导入，并列出每一个有问题的行。

提取用的表有自己的列。试提取：在 `value` 填值（`NR` 表示未报告，列表写成 `a; b`，是非题写 yes / no）。核对：`check` 填 `correct`，或者填 `wrong` 并在 `value` 写正确的值。裁决：`check` 填对的那位审稿人的名字（或 `ai`），或者填 `value` 并写正确的值。

## 设置

所有设置和默认值在 [`src/lit_review/defaults.toml`](src/lit_review/defaults.toml)；`review.toml` 只需要写要改的值。主要的几项：

| 设置 | 默认值 | 含义 |
| --- | --- | --- |
| `stages.<stage>.calibration.round_size` | 25（摘要）、10（全文） | 每轮校准的篇数 |
| `stages.<stage>.calibration.min_rounds` | 2 | 门控打开前至少的轮数 |
| `stages.<stage>.calibration.kappa_threshold` / `agreement_threshold` | 0.80 / 0.75 | 每轮的门限 |
| `stages.<stage>.calibration.gate_on` | `latest` | `latest`：最近一轮必须通过；`pooled`：所有轮合并计算 |
| `stages.<stage>.validation.size` | 100 / 80 | 验证集篇数 |
| `stages.<stage>.validation.kappa_threshold` / `min_sensitivity` | 0.80 / 0.95 | AI 对人工共识 |
| `stages.<stage>.screening.human_policy` | `ai_as_second_reviewer` | 见下表 |
| `stages.fulltext.screening.require_reasons` | `["exclude"]` | 需要注明标准的决定 |

全量筛选的人工策略：

| 策略 | 每条记录由谁决定 |
| --- | --- |
| `ai_as_second_reviewer` | 一位审稿人盲审每条记录，AI 作为第二位评估者，分歧交给裁决人。 |
| `dual_human` | 两位审稿人筛每条记录，AI 只做辅助。 |
| `ai_plus_uncertain` | AI 决定；AI 判为 `unsure` 的交给一位审稿人；AI 排除的记录按 `audit_fraction` 抽查。会被列为偏离。 |

如果一轮里两位审稿人给所有文献的标签都一样，κ 无法计算；这一轮算满足 κ 门限，报告里写"κ 无法计算（一致率 100%）"。

## 实现

默认用内置实现（[`defaults.toml`](src/lit_review/defaults.toml) 的 `[implementations]`，代码在 `src/lit_review/impl/`）：

| 部分 | 内置实现 |
| --- | --- |
| `search_importer` | RIS（Embase、Web of Science、IEEE、ACM、arXiv 导出）、PubMed MEDLINE（.txt / .nbib）、BibTeX |
| `dedup` | 相同 id、PMID，或 DOI 相同且标题相近，或规范化后标题相同 |
| `retrievers` | Europe PMC 开放获取 JATS（PMCID，没有时用 PMID 或 DOI 查） |
| `parsers` | PDF（按页取文本，不做版面分析）、JATS XML、HTML |
| `classifier` | 审稿模型 A 和 B，一次复议，再交给裁判；不确定时判 `unsure` |
| `extractor` | 每个字段由提取模型 A 和 B 提取，不一致时交给裁判 |

分类器和提取器调用 OpenRouter：设置环境变量 `OPENROUTER_API_KEY`（见 `.env.example`）；要换模型，在 review.toml 的 `[llm.models]` 里改（名字来自 LitKit 的模型注册表）。`[llm.strategy]` 里 `screening = "single"` 或 `extraction = "single"`（两项分别设）改为只用一个模型（`screening.reviewer_a`、`extraction.extractor_a`），不用 A、B 加裁判；它回答 `unsure` 或低置信度的交给人。要用自己的实现，就写一个 Python 函数（`module:function`），接收设置、返回对应的对象：

```toml
[implementations]
classifier = "my_review.impl:classifier"            # LitKit Classifier
```

验证门控和分类器及其模型绑定：换了任何一个，在重新验证之前 `screen run` 会拒绝执行。

## 项目目录

```
my-review/
├── review.toml          和默认值不同的设置
├── protocol/            protocol.md、criteria.md、extraction_form.md
├── sheets/outbox/       发给审稿人的表；sheets/inbox/ 放返回的表
├── data/                pipeline 存的所有数据（JSONL）；不要手工修改
├── reports/             HTML 报告（litreview report）
├── results/             每一步的结果（CSV），从头到尾（litreview export）
├── runs/llm_calls.jsonl 模型调用记录和费用
└── audit.jsonl          每条改过数据的命令一行
```

## 2026 Agentic AI 综述

```bash
uv run python scripts/import_agentic_2026.py "<2026 - Agentic AI Evaluation Review>" ai2026
uv run litreview --project ai2026 status
```

按当时的实际做法导入整个综述（检索、筛选、全文获取，以及数据提取和审稿人的核对），显示它现在到了哪一步、哪些地方偏离了规范。不会重新跑模型：2026 年的 AI 结果直接转换成 LitReview 的记录导入。哪些数字能重现、哪些不能：[docs/WORKFLOW.zh.md §9](docs/WORKFLOW.zh.md)。

## 测试

```bash
uv run pytest                                     # 假实现，不联网
LITREVIEW_REGRESSION_DATA="<2026 文件夹>" uv run pytest tests/test_regression_*.py
uv run ruff check src tests scripts
```

整个网页窗口的端到端测试：`scripts/gui_test/run.py` 新建一个范围综述，在网页上逐个点按钮跑完所有阶段（Playwright）。AI 用真实模型（需要设置 OpenRouter key），审稿人由 `people.py` 模拟，按 2026 综述当时的决定填表。它的输入是用本地脚本从 2026 文件夹生成的一套数据（kit），这个脚本不在仓库里。

```bash
uv run --with playwright python scripts/gui_test/run.py <kit> --name gui-test
# 第一次：uv run --with playwright playwright install chromium（或者用 --chromium <路径>）
```
