# 工作流：完整的 PRISMA / JBI 综述流程

状态：**部分已实现**（§10 列出哪些已完成）。英文版：[`WORKFLOW.md`](WORKFLOW.md)。
配置项及默认值：[`src/lit_review/defaults.toml`](../src/lit_review/defaults.toml)；项目自己的 `review.toml` 只需要写要改的值。

LitReview 目前只做机器步骤：检索、去重、分类、全文获取、解析、提取，再把模型不确定的结果交给人。一个完整的综述还需要：事先定好的方案（protocol）、两位独立审稿人、正式筛选前的预试（校准）、经过验证并如实报告的 AI 使用、排除理由，以及流程图。本方案把这些作为模块加在现有代码之上（见 [`DESIGN.md`](DESIGN.md)），并提供命令行告诉使用者下一步做什么。不做 UI。

## 1. 原则

1. **默认值取自规范，而不是我们以往的做法。** PRISMA 2020 和 PRISMA-ScR 规定必须报告什么；JBI Manual（第 10 章）、Cochrane MECIR 和 RAISE 建议规定应该怎么做。RAISE 在 2025 年获得 Cochrane、Campbell、JBI、CEE 联合认可。规范没有给出数字的地方由团队决定，团队商定的一致性门限是 **κ ≥ 0.80**。
2. **规范要求必须做的步骤，由代码强制执行。** 不满足条件时命令拒绝执行，或者必填项不能留空。只涉及报告的要求，写进报告。
3. **可以放宽，但放宽的地方必须看得见。** 项目可以调低门限或选更轻的人工策略。凡是比默认值宽松的设置，都会作为"偏离"列在阶段报告和状态页上，方便在论文 Methods 里说明理由。
4. **每个阶段都是一个模块，接口相同**（§3）。抽样、审稿表、一致性计算、门控、人工策略、裁决、审计、报告这些共用部分只写一次。
5. **状态由数据推出，不单独存储**，所以状态不会和数据对不上。

## 2. 规范要求及执行方式

| # | 要求 | 出处 | 模块 | 执行方式 |
| --- | --- | --- | --- | --- |
| R1 | 筛选前必须有方案；报告注册信息；修订要写原因 | PRISMA-ScR 5；PRISMA 2020 24 | `protocol` | 方案锁定前不能开始筛选；`amend` 必须填原因 |
| R2 | 纳排标准明确并有版本 | PRISMA-ScR 6；PRISMA 2020 5 | `protocol` | 每条决定都记录 criteria hash |
| R3 | 每个数据库的完整检索式、检索日期、记录数 | PRISMA 2020 6–7；PRISMA-S | `identification` | `search add` 必须填数据库、检索式、日期 |
| R4 | 正式筛选前审稿人做预试，一致率 ≥ 75% 才开始 | JBI 10.2.6（随机 25 篇题目/摘要） | `screening.calibration` | 门控：最近一轮 κ ≥ 0.80 **且** 一致率 ≥ 75%，至少 2 轮 |
| R5 | 校准中的分歧通过讨论或第三人解决 | JBI 10.2.6；MECIR C39 | `adjudication` | 所有分歧都有共识标签之后，这一轮才算完成 |
| R6 | 每条记录至少两位独立评估者；分歧处理流程事先规定 | MECIR C39（全文阶段为强制）；JBI 10.2.6 | `screening` + `policy` | 默认策略 `ai_as_second_reviewer`；更轻的策略记为偏离 |
| R7 | 自动化工具：怎么用的、怎么验证的、排除了多少记录 | PRISMA 2020 第 8 项及流程图；RAISE | `screening.validation` | 门控：AI 对人工共识 κ ≥ 0.80 且敏感度 ≥ 0.95；全量只能用验证过的任务和模型 |
| R8 | 测量一致性时，人工判断不受 AI 影响 | PRISMA 2020 第 8 项；RAISE | `sheets` | 校准表和验证表都是盲审；每条判断都记录 `saw_model_output` |
| R9 | 未获取的全文及原因 | PRISMA 2020 流程图 | `retrieval` | `unavailable` 必须给原因代码 |
| R10 | 被排除的全文及原因 | PRISMA 2020 流程图及 16b | `screening` | 没有注明 criteria 的全文排除无法导入 |
| R11 | 提取表单在 2–3 篇文献上预试；报告由一人还是两人提取 | JBI 10.2.7；PRISMA-ScR 10 | `extraction.pilot` | 表单确认且预试通过之前不能开始提取 |
| R12 | 数据由两人提取，或一人提取、另一人核查 | MECIR C45–C46；JBI 10.2.7；PRISMA 2020 第 9 项 | `extraction.run` | 默认：AI 提取的每条记录都由一人核查（AI + 人 = 两人） |
| R13 | 质量评价：范围综述可选，系统综述必做 | PRISMA-ScR 12；PRISMA 2020 11 | `appraisal` | `type = "systematic"` 时开启；每篇两位审稿人 |
| R14 | 流程图，包括更新检索和自动化排除的记录 | PRISMA 2020 16a 及更新版综述流程图 | `reporting` | 由数据生成，按检索轮次拆分 |
| R15 | 如实报告 AI 的使用；责任在人 | RAISE | `audit`、`reporting` | 每次 AI 运行都记录模型、prompt 版本、成本；每个最终决定都写明由谁做出 |

## 3. 模块结构

```
lit_review/
├── defaults.toml              所有设置及默认值
├── core/                      共用部分，每个阶段都用
│   ├── config.py              读 review.toml（覆盖在默认值之上），列出比默认值宽松的设置
│   ├── project.py             项目目录、`init`，以及 audit.jsonl（每条改数据的命令记一行）
│   ├── sampling.py            带 seed 的抽样，不会重复用到其他样本里的文献；审稿人分配
│   ├── sheets.py              登记过的 CSV 表：导出（盲审或非盲审）和读回
│   ├── agreement.py           % 一致率、Cohen's κ 及 95% CI、PABAK、2×2 表、敏感度、特异度
│   ├── gates.py               每个样本的共识（含裁决）和门控结论
│   └── policy.py              人工策略（§5）：每条记录必须由谁判断，什么时候要裁决
├── stages/                    每个阶段一个模块，接口相同（base.py 里的 Stage）
│   ├── protocol.py
│   ├── identification.py      检索轮次、去重（调用 preparation.py）
│   ├── screening.py           同一个类，两个实例：摘要筛选和全文筛选（调用 classification.py）
│   ├── retrieval.py           （调用 preparation.py）
│   ├── extraction.py          （调用 extraction.py）
│   ├── appraisal.py
│   └── reporting.py
├── reports/                   每个阶段一个 HTML 模板，加上 PRISMA 流程图
├── workflow.py                按综述类型排好阶段顺序；推出状态和下一步
└── cli.py
```

现有的 `preparation.py`、`classification.py`、`extraction.py`、`review.py`、`store.py` 保留为机器层，由阶段模块调用。

**阶段接口。** 每个阶段模块都实现：

```python
class Stage(Protocol):
    name: str
    def state(self, project) -> StageState            # 由数据推出
    def deviations(self, project) -> list[Deviation]  # 实际做法中比默认值宽松的地方
    # 做报告时再加：def report(self, project) -> Path
```

`StageState` 包含：状态（`blocked`、`in-progress`、`waiting-for-people`、`failed`、`done`）、一句说明、能推进这个阶段的命令（第一条就是下一步）、在等什么（比如某位审稿人的表），以及明细行（每轮 κ、计数等）。`workflow.py` 按顺序询问各个阶段，第一个没完成的阶段给出下一条命令。输入还没到位的阶段显示为 `blocked`。

**共用部件，不复制代码。** `ScreeningStage` 是一个类，有 `abstract` 和 `fulltext` 两个实例；校准、验证、全量是它的组成部分，都建在共用的 `core` 模块上（抽样、审稿表、一致性、门控、人工策略）。提取阶段的预试和质量评价以后也复用这些 core 模块，分别换成逐字段的一致性指标和评价工具的条目。新增一个类似筛选的阶段只需要新建一个实例，不需要写新代码。

综述类型决定阶段列表：

| 类型 | 阶段 |
| --- | --- |
| scoping | protocol → identification → abstract → retrieval → fulltext → extraction → reporting（开启时加 appraisal） |
| systematic | 同上，appraisal 始终开启 |

## 4. 各阶段

### 4.1 方案

`protocol lock` 保存 protocol.md 和 criteria.md 的 hash、日期和注册号。锁定之前，检索之后的任何阶段都不能开始。`protocol amend --reason "..."` 保存新版本。criteria hash 一变，之前的决定就失效（LitKit 已经支持），受影响阶段的门控要重新通过。之前的轮次作为历史保留，并在报告中列出。

### 4.2 检索

每个数据库的导出文件执行一次 `search add --round N --source <db> --query ... --date ... <file>`。`dedup` 跨轮次保持 paper id 不变，并为每条记录标出首次出现在第几轮、之前的轮次是否已有。新一轮只增加需要筛选的记录。如果 criteria 和分类器都没变，原来的门控继续有效，报告里写明是沿用的；否则 status 会要求重新校准或重新验证。

### 4.3 筛选（摘要和全文）

**校准（R4、R5、R8）。** 每轮从没进过任何样本的文献里随机抽 `round_size` 篇，两位审稿人用盲审表独立筛选。这一轮结束后，每个分歧都由两人讨论或交给裁决人，直到每篇都有共识标签。κ ≥ `kappa_threshold` **且** 一致率 ≥ `agreement_threshold` 时这一轮通过；最近一轮通过、并且总轮数不少于 `min_rounds` 时门控打开。如果一轮里两人给所有文献的标签都一样，κ 无法计算（0/0：按机会预期的一致率也是 100%）；这种情况算作满足 κ 门限，报告里写"κ 无法计算（一致率 100%）"，不写成 1.0（团队决定，2026-11-20）。没通过就讨论分歧，需要时修订 criteria，再开一轮。校准集的共识标签直接作为这些文献的最终决定。

**验证（R7、R8）。** AI 筛 `size` 篇新文献，两位审稿人也对这些文献做盲审；两人的分歧经裁决解决，每篇都有共识标签。校准集的共识文献也一起评分。门控：AI 对共识 κ ≥ 门限，且敏感度 ≥ `min_sensitivity`。AI 的 `unsure` 按配置计算，默认算作纳入，因为 unsure 的文献随后会交给人。报告里同时给出另外两种计法、验证集上的人-人 κ，以及成本。门控绑定任务 hash 和分类器签名（模型、prompt 版本），换了任务或分类器，全量运行就会被拒绝。

**全量（R6、R10）。** AI 筛剩下的全部记录，再按人工策略（§5）交给人判断，分歧交给裁决人。全文排除必须注明 criteria，无论是 AI 还是人给的。最终决定用 LitKit 的 `finalize_classification`，优先级为裁决 > 一致的审稿人 > 模型。

### 4.4 全文获取

命令有 `fulltext retrieve`、`upload <paper> <pdf>`、`unavailable <paper> --reason <code>`。原因代码：`cannot-download`、`no-identifier`、`withdrawn`、`not-in-language`、`other`（附说明）。

### 4.5 数据提取（charting）

1. 在 `protocol/extraction_form.md` 写表单（markdown 表格），`form confirm` 锁定。修改已确认的表单就成为新版本，预试和所有已提取的记录都要重来。
2. **预试（R11）**：两位审稿人盲提同样的 `size` 篇，AI 也提取这几篇（`extract pilot new`、`extract pilot run-ai`）；两人不一致的项交给裁决人。两人之间的一致率、AI 与两人共识的一致率都达到 `field_agreement_threshold` 才算通过；每个字段的一致率都列在报告里，低于门限的字段会列出来。自由文本字段只比较"有没有报告"，具体措辞在核对时由人检查。没通过就澄清字段说明后再试一轮，最多 `max_rounds` 轮，之后必须改表单。
3. **全量（R12）**：AI 提取全部纳入研究（`extract run`），每条记录由一位审稿人核对（`extract export`）。只核对一部分样本也可以，但会作为偏离报告。`adjudicate_corrections` 打开时（默认），审稿人的每处修改都交给裁决人确认。最终结果写到 `data/extraction/table.csv`。

### 4.6 质量评价

范围综述默认关闭，可以手动开启；系统综述始终开启。每篇由两位审稿人用指定工具评价，同样走校准部件和裁决流程。

### 4.7 报告

生成所有阶段报告、PRISMA 流程图和状态页（§7）。

## 5. 人工策略

| 策略 | 每条记录的评估者 | 合规情况 |
| --- | --- | --- |
| `ai_as_second_reviewer`（默认） | 一个人独立筛每条记录，AI 作为第二位评估者，冲突交给裁决人 | 满足"两位独立评估者"（R6），AI 已验证（R7） |
| `dual_human` | 两个人筛每条记录，AI 只做辅助或不用 | 传统双人筛选 |
| `ai_plus_uncertain` | 大部分记录只有 AI 判断；`route_to_human` 列出的标签交给一个人；AI 排除的记录按 `audit_fraction` 抽查 | **偏离 R6**：大多数记录只有一位评估者。报告会写明这一点，并给出验证得到的敏感度和抽查结果；需要在 Methods 里说明理由 |

## 6. 命令行

`litreview <命令> --project <目录>`，用 argparse 实现，在 `pyproject.toml` 中注册。

```
litreview init <dir> --type scoping|systematic
litreview status                       各阶段状态、在等什么、偏离项、下一条命令
litreview next                         只打印下一条命令
litreview protocol lock | amend --reason "..."
litreview search add --round N --source <db> --query "..." --date YYYY-MM-DD <file>
litreview dedup
litreview calibrate new <stage>            stage = abstract | fulltext
litreview validate new|run-ai <stage>
litreview screen run|export <stage> [--force]
litreview adjudicate <stage>               把这个阶段所有未解决的分歧放进一张表
litreview import <sheet>...                导入任何返回的表；表本身记录了它的用途
litreview fulltext retrieve | parse | upload <paper> <file> | unavailable <paper> --reason <code> [--note]
# 以后加：form draft|confirm、extract pilot|run|export、appraise ...、report [<stage>|prisma|status|all]
```

`--force` 可以在门控没通过时强制执行某一步，会写入日志并显示为偏离。`ai_plus_uncertain` 的抽查不需要单独的命令：`screen export` 会按 `audit_fraction` 的概率抽取每条 AI 自己排除的记录（用 seed 固定，所以抽中的记录不会变）。各种实现（分类器、检索导入器、去重、全文获取、解析器）在 review.toml 的 `[implementations]` 里用 `module:function` 指定。

```
$ litreview status
agentic-ai-eval · scoping · criteria v2 (locked 2026-10-08)
✔ protocol   ✔ identification (round 1: 1,711 → 1,266; round 2: 1,020 → 711)
▶ abstract / calibration round 2: κ 0.77, agreement 95% → failed (needs κ ≥ 0.80)
    disagreements resolved: 1 of 1
next: litreview calibrate new abstract        (round 3, 25 papers)
deviations: none
```

## 7. HTML 报告

`litreview report [名称]` 把报告写到 `reports/` 下，每份是独立文件（CSS 和 SVG 内联，支持浅色和深色），每次都由数据重新生成。每份阶段报告最后有一段可以改写进论文 Methods 的文字。已完成：status、prisma、protocol、identification、retrieval、每个筛选阶段的三份报告，以及 extraction；质量评价的报告随这个阶段一起做。

| 报告 | 内容 |
| --- | --- |
| `protocol.html` | 版本、修订及原因、注册信息 |
| `identification.html` | 每轮 × 每个数据库的检索式、日期、记录数；去重 |
| `<stage>-calibration.html` | 每轮的 n、% 一致率、κ（95% CI）、PABAK、分歧及其解决方式、结论 |
| `<stage>-validation.html` | AI 对共识的 2×2 表、κ、敏感度、特异度，unsure 的三种计法；人-人一致性；模型、prompt、成本 |
| `<stage>-screening.html` | 用的哪种策略；分别由 AI / 人 / 裁决人决定的数量；推翻率；抽查结果；排除理由 |
| `retrieval.html` | 计划获取、已获取、未获取及原因 |
| `extraction.html` | 每轮预试的逐字段一致性；核查中的修改 |
| `appraisal.html` | 评级结果和一致性 |
| `prisma.html` | PRISMA 2020 / PRISMA-ScR 流程图（SVG），按检索轮次拆分，含自动化排除的记录 |
| `status.html` | 总览、待办事项、每个偏离及其对应的要求 |

## 8. 项目目录

```
<project>/
├── review.toml          只写和 defaults.toml 不同的设置
├── protocol/            protocol.md、criteria.md
├── data/                LitKit JSONL（search_results、papers、classification/ 等，和以前一样），另加：
│   ├── protocol.jsonl   锁定的版本和修订记录
│   ├── samples.jsonl    校准轮次和验证集
│   ├── sheets.jsonl     每张发出的表：阶段、用途、审稿人、是否盲审、行
│   ├── judgments.jsonl  所有人工判断（校准、验证、筛选、裁决）
│   └── screening/<stage>/ai_runs.jsonl、assignments.jsonl
├── sheets/outbox/       发给审稿人的表；sheets/inbox/ 放返回的表（放在其他目录也可以）
├── reports/
└── audit.jsonl
```

## 9. 第一个真实案例：2026 Agentic AI 综述

`scripts/import_agentic_2026.py <2026 文件夹> <新项目目录>` 按当时的实际做法导入整个综述：两轮检索按数据库导入（`merged_all_sources_*.csv`）；去重后对应到 1,977 条 master 记录（`master_sheet.csv`，paper_id 用 `master_id`）；V5 摘要决定；全部全文获取记录和全文决定（V5–V8）；所有人工判断；再加一份记录当时实际设置的 `review.toml`。不补造任何东西：文件里没有的决定就保持缺失。`tests/test_regression_2026.py` 在 `LITREVIEW_REGRESSION_DATA` 指向 2026 文件夹时运行，否则跳过；数据不进仓库。criteria.md 里会加一个 `## Full-text exclusion` 段，内容是全文 prompt v2 的 FT1–FT6。

**能重现的（回归测试逐项检查）：**

| 检查项 | 2026 报告 | 导入后 pipeline 算出的 |
| --- | --- | --- |
| 检索 → 去重，第一轮 / 第二轮 | 1,711 → 1,266 / 1,020 → 711；重复 754 | 相同 |
| 摘要校准，Zhaohui 对 Qinglin | 0.89 (0.67–1.00)、0.77 (0.34–1.00)、合并 0.86 (0.66–1.00)、PABAK 0.90 | 相同 |
| 全文校准，合并 | κ 0.83，n 20 | 相同（0.50–1.00） |
| 全文 AI 对人，V6，剔除 UNSURE | κ 0.90，敏感度 0.98，特异度 0.92，n 63 | 相同 |
| 摘要最终决定 | 纳入 911 / 排除 1,066 | 逐篇相同，只有 2 个从未解决的校准分歧（M00016、M00028）还没有最终决定 |
| 全文获取 | 116 篇未筛，按原因 | 相同（无法下载 45 + 登录页 1、无标识符 9、出版商撤下 2、只有摘要 58、非英文 1） |

**不能重现的，以及原因：**

| 检查项 | 2026 | pipeline | 原因 |
| --- | --- | --- | --- |
| 摘要 AI（V5）对人，n 138 | κ 0.881，敏感度 0.931，特异度 0.950；未标 unsure 的 104 篇 κ 1.0 | κ 0.955，敏感度 0.966，特异度 0.988；未标 unsure 的 113 篇 κ 1.0 | 存下来的 V5-r3 决定比报告的分数高，报告很可能是在更早的一次运行上算的。论文引用之前需要核实。 |
| 全文纳入数 | 564（状态页） | 已定 499，等待 91 | 第二轮 90 篇 UNSURE 的返回表不在文件夹里（`V8_round2_human_queue_unsure_*.csv` 没有填决定）；导入器把它们按原来的审稿人重新发成 LitReview 审稿表。M00095（校准中的 "split"）从未裁决。 |
| 全文逐篇最终决定 | — | 2 篇不同 | V6 验证集里那位审稿人和 AI 意见不同的论文：2026 年保留了 AI 的决定，pipeline 用人工标签。 |
| 全文筛选数 | 833 | 本阶段 793 | 38 篇在 V5 摘要筛选中被排除，却仍做了全文筛选（其中 9 篇纳入）；不计入本阶段，并列为偏离（R14）。 |

**数据提取。** 导入器把 `_extract/schema.py` 转成 `protocol/extraction_form.md`（94 个字段；enum、bool、rob 变成 category，multi 变成 list），把 `_raw_results.json` 里 302 篇论文每个字段的结果变成一条 AI 记录（提取模型 A、B 和裁判作为组成部分），把 `Human Validated/` 里的文件变成审稿人的核对。Qinglin、Hao、Zhaohui 返回的是整行（分别 60、60、58 篇）：这些论文的每个字段都算核对过，值有改动的算修改。Xuguang 和 Yuhang 返回的是错误清单：只导入清单里的提取错误和格式规范化，作为修改；他们负责的论文的其他记录算未核对。结果：16,944 次核对，305 处修改（最多的是 evaluation_paradigm 21%、dataset_size_total 18%、clinical_domain 18%、task_type 17%）。"Human Confirmed.xlsx" 和 "Original.xlsx" 内容完全相同：这些修改从来没有写回汇总表；这里写回了。302 篇中有 291 篇在 pipeline 里是最终纳入（另外 11 篇来自缺失的第二轮返回表）；有 208 篇纳入文献还没有提取。没有做提取表的试提取（R11，偏离），修改也没有经过第二个人确认。

导入后 `litreview status` 列出的**偏离**（每一项要么修正，要么在论文里说明理由）：摘要校准第 2 轮 κ 0.77，按合并 κ 放行（R4）；校准分歧从未解决（R5）；验证集每篇只有一位审稿人（R7）；没有敏感度门限（R7）；全文校准和验证表显示了 AI 的结果（R8）；`ai_plus_uncertain` 且没有抽查（R6）；全文排除没有要求写理由（R10）；38 篇在本阶段之外做了全文筛选（R14）；没有注册（R1）；157 个摘要最终决定依赖低置信度的人工判断（列出，由团队决定）。数据里看不出来、所以没有列出的：筛选过程中 prompt 从 V3 改到 V5，以及早先的 pipeline 让 19 篇人工纳入的文献没进全文（两者都写在 protocol.md 里）。

## 10. 实施顺序

每一步都以测试通过为结束。

1. **已完成。** `core/config.py`、Stage 接口、`workflow.py`、`status` / `next`。
2. **已完成。** `stages/protocol.py`、审计日志。锁定前不能开始筛选；修订后门控失效。
3. **已完成。** `core/sampling.py`、`core/sheets.py`、`core/agreement.py`、`core/gates.py`；校准和验证在 `stages/screening.py` 里。κ 和 CI 能重现 2026 年的数字（0.89、0.77，合并 0.86 [0.66–1.00]）；门控没通过时全量运行被拒绝。
4. **已完成。** `core/policy.py`，以及带三种策略和裁决的全量阶段。
5. **已完成。** 带轮次的 `stages/identification.py`；带原因的 `stages/retrieval.py`。
6. **已完成。** `stages/extraction.py`（表单、预试、全量、核查、裁决）和 `extraction.html`；`stages/appraisal.py`（任意评价工具写成表格，两位审稿人，整体判断取最差领域）和 `appraisal.html`；系统综述的 `stages/effects.py` 和 `meta.py`（效应数据、DerSimonian-Laird 随机效应、I²、Egger 检验、GRADE）和 `meta-analysis.html`。
7. **已完成。** 报告和 PRISMA 流程图（`litreview report`，`src/lit_review/reports/`）。
8. **已完成。** 导入器和回归测试（§9），包括数据提取。
9. **已完成。** 内置实现（`src/lit_review/impl/`）：RIS / MEDLINE / BibTeX 导入和去重（用 2026 原始导出文件检查过：每个文件的条数都对上；去重后 1,975 条，2026 是 1,977 条，差的 2 条是同一 DOI 下改了标题的预印本）、Europe PMC 全文获取、PDF / JATS / HTML 解析（抽样的 25 个 2026 PDF 全部解析成功）、两个模型加裁判的分类器和提取器（用模拟的 LLM 回复测试过，还没接真实模型跑）。

还没做：通过 API 检索数据库、用真实模型跑分类器和提取器、网络 meta 分析、亚组分析和 meta 回归。

## 11. 参考来源

- PRISMA 2020 和 PRISMA-ScR：<https://www.prisma-statement.org/>；第 8 项：
  <https://resources.equator-network.org/reporting-guidelines/prisma/items/selection-process.html>；
  第 9 项：<https://resources.equator-network.org/guidelines/prisma/items/data-collection-process.html>
- PRISMA-ScR：Tricco et al. 2018, Ann Intern Med 169(7):467–473, doi:10.7326/M18-0850
- JBI Manual 10.2.6，文献选择：
  <https://jbi-global.atlassian.net/wiki/spaces/MANUAL/pages/355862749/10.2.6+Source+of+evidence+selection>
- JBI Manual 10.2.7，数据提取：
  <https://jbi-global.atlassian.net/wiki/spaces/MANUAL/pages/355862769/10.2.7+Data+extraction>
- JBI Scoping Review Network：<https://jbi.global/scoping-review-network/resources>
- Cochrane MECIR C39–C42 和 C43–C51：
  <https://www.cochrane.org/authors/handbooks-and-manuals/mecir-manual/standards-conduct-new-cochrane-intervention-reviews-c1-c75/performing-review-c24-c75/collecting-data-included-studies-c43-c51>
- 证据合成中使用 AI 的联合立场声明（Cochrane、Campbell、JBI、CEE，2025；RAISE）：
  <https://pmc.ncbi.nlm.nih.gov/articles/PMC12594113/>
- PRISMA-ARP `docs/DESIGN.md` §4（κ 门控分阶段流程）；2026 项目文件和 `review_status_2026-11-15.html`。
