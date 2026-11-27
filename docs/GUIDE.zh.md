# 使用指南：用 LitReview 做我们的范围综述

这份指南按我们团队的实际分工，从头到尾讲一遍怎么用 LitReview 做一个范围综述（2026 Agentic AI 综述就是这个流程）。每条命令的细节见 [README.zh.md](../README.zh.md)；每条规则的依据见 [WORKFLOW.zh.md](WORKFLOW.zh.md)。

English: [GUIDE.md](GUIDE.md)

## 0. 角色和分工

| 角色 | 谁（例子） | 做什么 |
| --- | --- | --- |
| 操作员 | 一个人，例如 Zhaohui | 唯一运行 `litreview` 命令的人：导入检索结果、抽样、发表、收表、出报告 |
| 审稿人 A、B | Zhaohui、Qinglin | 填 CSV 表：校准、验证、筛选、试提取、核对 |
| 裁决人 | 第三个人，例如 Yu | 只填裁决表：两人不一致的地方，以及对 AI 结果的修改 |

操作员可以同时是审稿人，但填表时要和别人一样，只看自己那张表。整个项目只有一个文件夹，放在大家都能访问的地方（例如 Dropbox）。**同一时间只有操作员一个人运行命令**，其他人只往 `sheets/inbox/` 放填好的表。

## 1. 一次性准备（操作员）

```bash
git clone https://github.com/IU-Ultraman/LitReview && cd LitReview
uv sync
source .venv/bin/activate          # 之后 litreview 命令在任何目录都能用
```

AI 筛选和提取通过 OpenRouter 调用模型。把 key 放在环境变量或项目目录（或它的上级目录）里的 `.env` 文件里，**不要提交到 git**：

```bash
cp .env.example ~/Dropbox/reviews/.env    # 再填上 key
```

模型调用记录写到项目文件夹里的 `runs/llm_calls.jsonl`（含费用；设了 `LITKIT_LLM_LOG` 就写到它指定的文件）。还没有花费上限，第一次用真实模型时先在验证集（约 100 篇）上跑，看一下花了多少再全量跑。

**选模型**：在 `review.toml` 里写，只写要改的：

```toml
[llm.strategy]           # 筛选和提取分别选
screening = "dual"       # dual：A、B 两个模型，不一致或没把握时由 judge 决定（默认）
extraction = "single"    # single：只用一个模型（reviewer_a / extractor_a），省钱；
                         #         它回答 unsure 或 confidence 为 low 的交给人
[llm.models]
"screening.reviewer_a" = "claude_haiku_4_5"
"screening.reviewer_b" = "gpt_5_mini"
```

模型名来自 LitKit 的模型注册表。换了筛选的策略或模型要重新 `validate run-ai`；换了提取的要重新试提取。以前的写法 `[llm] strategy = "dual"`（两项用同一个）仍然有效。

## 2. 全流程一览

| # | 阶段 | 操作员运行 | 审稿人做什么 | PRISMA 对应 |
| --- | --- | --- | --- | --- |
| 1 | 建项目、写方案 | `init`、`protocol lock` | 一起定标准 | 方案和注册 |
| 2 | 检索 | `search add`（每个数据库一次）、`dedup` | — | 检索策略、识别数 |
| 3 | 摘要校准 | `calibrate new abstract` | A、B 各自盲筛同样 25 篇 | 筛选方法 |
| 4 | 摘要验证 | `validate new abstract`、`validate run-ai abstract` | A、B 各自盲筛 100 篇 | AI 的使用和验证 |
| 5 | 摘要全量筛选 | `screen run abstract`、`screen export abstract` | A 盲筛全部；不一致交给裁决人 | 筛选数、排除数 |
| 6 | 全文获取 | `fulltext retrieve`、`upload`、`unavailable`、`parse` | 帮忙找下载不到的全文 | 未获取数及原因 |
| 7 | 全文校准、验证、筛选 | 同 3–5，把 `abstract` 换成 `fulltext` | 排除时写标准编号 | 全文排除及原因 |
| 8 | 数据提取 | `form confirm`、`extract ...` | 试提取 3 篇；核对 AI 的每条记录 | 数据提取方法 |
| 9 | 偏倚风险评价（系统综述） | `appraise export`、`appraise adjudicate` | 每篇研究每个领域独立评价 | 偏倚风险（11） |
| 10 | 合并分析、确定性（系统综述） | `effects ...`、`certainty ...` | 录入效应数据；GRADE 评级 | 综合、确定性（12–15） |
| 11 | 写论文 | `report`、`export` | 核对 Methods 和 Results 文字 | 流程图、Methods、Results |

下面所有步骤也都可以在图形界面里完成（`litreview gui`，操作手册见 [GUI.zh.md](GUI.zh.md)）：各阶段、下一步、每个操作都是按钮。这里列出命令，是因为窗口里执行的就是这些命令。

任何时候不知道下一步做什么，运行：

```bash
litreview status      # 每个阶段到哪了、在等谁、有哪些偏离、下一条命令
```

## 3. 一步一步

### 3.1 建项目，锁定方案

```bash
litreview init agentic-ai-2027 --type scoping     # 建在 LitReview 目录的 reviews/agentic-ai-2027
# 或放在别处：litreview init ~/Dropbox/reviews/agentic-ai-2027 --type scoping
cd reviews/agentic-ai-2027                        # 或者：litreview --project agentic-ai-2027 <命令>
```

**先选综述类型**（`--type`，不写会在终端里问；图形界面的 New project 窗口也要先选）：

| | 范围综述 `scoping` | 系统综述 `systematic` |
| --- | --- | --- |
| 用来 | 梳理一个宽泛问题的证据（JBI） | 回答一个聚焦的问题 |
| 报告指南 | PRISMA-ScR | PRISMA 2020 |
| 方案模板 | PCC 和 PRISMA-ScR 的各节 | PICO、偏倚风险、合并分析、GRADE 的各节 |
| 阶段 | 到数据图表化（Data charting）为止，不做偏倚风险、合并分析和 GRADE | 再加偏倚风险、效应数据和合并分析、GRADE |

`status` 和窗口里只列出这种综述要做的阶段，并用这种综述的叫法（例如范围综述叫 Data charting，系统综述叫 Data extraction）。

编辑三个文件：

- `review.toml`：只写和默认值不同的设置。至少要写：

  ```toml
  [review]
  reviewers = ["Zhaohui", "Qinglin"]
  adjudicator = "Yu"
  [protocol]
  registration = "OSF: 10.17605/OSF.IO/XXXXX"   # 没注册就留空，会列为偏离
  ```

- `protocol/protocol.md`：方案全文（研究问题、PCC、数据库、方法）。
- `protocol/criteria.md`：纳入排除标准，格式固定：`## Question`、`## Inclusion`（编号成 I1、I2…）、`## Exclusion`（E1…）、可选 `## Full-text exclusion`（FT1…，只在全文阶段用）。

然后锁定：

```bash
litreview protocol lock
```

锁定以后筛选才能开始。之后要改标准，就运行 `litreview protocol amend --reason "为什么改"`：受影响阶段的校准和验证会重新来，修订记录会出现在报告里。

### 3.2 检索

**通过 API 检索**（PubMed、Europe PMC、arXiv）：由 LitReview 直接检索数据库，自动记录检索式、日期限制、检索时间和命中数，取回全部记录（命中数超过 `--max`，默认 10,000，会拒绝执行），原始返回结果保存在 `data/searches/<运行编号>/`：

```bash
litreview search run --source pubmed    --round 1 --query '("AI agent"[tiab] OR ...) AND ...' --from 2023-01-01
litreview search run --source europepmc --round 1 --query '...'
litreview search run --source arxiv     --round 1 --query 'abs:"AI agent" AND ...'
```

PubMed 建议在 `.env` 里填 `NCBI_EMAIL`（有 `NCBI_API_KEY` 会更快）。

**没有 API 的数据库**（Embase、Web of Science、Scopus、CINAHL、PsycINFO、Cochrane、IEEE、ACM 等）：在网站上检索，导出成 RIS、PubMed MEDLINE（.txt）、BibTeX 或 CSV，每个文件导入一次，检索式要**原样**照抄：

```bash
litreview search add exports/embase.ris --round 1 --source Embase           --date 2027-01-10 --query "..."
litreview search add exports/wos.ris    --round 1 --source "Web of Science" --date 2027-01-10 --query "..."
```

CSV 要有表头：`title` 必填，其余可选 `authors`（用 `;` 分隔）、`year`、`journal`、`doi`、`pmid`、`abstract`、`id`。任何来源整理成这张表都能导入。

**其他方法**（PRISMA 2020：查参考文献、网站、机构、专家推荐等）：导入时加 `--other`，在 `--query` 里写明是怎么找到的。流程图会把这些记录和数据库分开计数：

```bash
litreview search add refs.csv --round 1 --source "reference lists" --other "citation searching" \
    --date 2027-02-01 --query "backward citation searching of the included studies"
litreview dedup
```

以后补检就用 `--round 2`，命令一样。新一轮只筛新记录；标准和分类器都没变的话，之前的校准和验证仍然有效。

### 3.3 摘要筛选

**a. 校准**（JBI：两人对同样的随机 25 篇达到足够一致才开始）：

```bash
litreview calibrate new abstract
```

`sheets/outbox/` 里会出现两张表：`abstract-calibration-1-Zhaohui.csv` 和 `abstract-calibration-1-Qinglin.csv`。操作员把表发给对应的人，两人**各自**填完（不讨论、看不到 AI 的结果），放回 `sheets/inbox/`：

```bash
litreview import sheets/inbox/abstract-calibration-1-*.csv
litreview adjudicate abstract                       # 有分歧时：生成给裁决人的表
litreview import sheets/inbox/abstract-adjudication-01.csv
```

`status` 会显示这一轮的 κ 和一致率。最近一轮 κ ≥ 0.80、一致率 ≥ 75%，并且至少做了两轮，才算通过。没通过的话，两人讨论分歧；如果需要改标准就 `protocol amend`，然后 `calibrate new abstract` 再来一轮。

**b. 验证**（AI 和人工共识比较，在全量筛选之前）：

```bash
litreview validate new abstract                     # 新抽 100 篇，两人都盲筛
litreview import sheets/inbox/abstract-validation-1-*.csv
litreview adjudicate abstract                       # 有分歧就交给裁决人，然后导入
litreview validate run-ai abstract                  # AI 筛同样 100 篇，打印 κ、敏感度、特异度
```

κ ≥ 0.80 且敏感度 ≥ 0.95 才通过。没通过就改 prompt 或模型，再跑 `validate run-ai abstract`。换了模型或 prompt，验证要重新通过。

**c. 全量筛选**（默认：AI 作为第二位审稿人）：

```bash
litreview screen run abstract                       # AI 筛全部记录；门控没过会拒绝
litreview screen export abstract                    # 给审稿人的表：A 盲筛每条记录
litreview import sheets/inbox/abstract-screening-01-*.csv
litreview adjudicate abstract                       # 人和 AI 不一致的、AI 不确定的，交给裁决人
litreview import sheets/inbox/abstract-adjudication-02.csv
```

`status` 显示 `✔ abstract` 就完成了。

### 3.4 全文获取

```bash
litreview fulltext retrieve                         # 先自动从 Europe PMC 下载开放获取全文
litreview status                                    # 列出还需要手动找的论文
litreview fulltext upload M00123 ~/Downloads/paper.pdf
litreview fulltext unavailable M00456 --reason cannot-download
litreview fulltext parse
```

原因只能是 `cannot-download`、`no-identifier`、`withdrawn`、`not-in-language`、`other`（用 `other` 时加 `--note "..."`）。这些原因会进 PRISMA 流程图。

### 3.5 全文筛选

和摘要一样的三步，把 `abstract` 换成 `fulltext`：校准每轮 10 篇，验证 80 篇。全文排除必须写标准编号（例如 `E2` 或 `FT3`），不论是人还是 AI。

### 3.6 数据提取

```bash
litreview form confirm          # 第一次运行时会在 protocol/extraction_form.md 写一个模板
```

编辑 `protocol/extraction_form.md`，每个字段一行：

```markdown
| Field | Type | Description |
| --- | --- | --- |
| study_design | category: benchmark \| retrospective \| prospective \| other | 研究设计，选一个 |
| clinical_domain | list | 临床领域，可以多个 |
| dataset_size_total | number | 评估用的病例总数 |
| study_aim | text | 研究目的，照抄 |
```

```bash
litreview form confirm                    # 锁定表单（以后改了就是新版本）
litreview extract pilot new               # 试提取：两人盲提同样 3 篇
litreview import sheets/inbox/extraction-pilot-1-*.csv
litreview extract pilot run-ai            # AI 也提这 3 篇
litreview extract adjudicate              # 两人不一致的项交给裁决人，然后导入
litreview extract run                     # 试提取通过后，AI 提取所有纳入研究
litreview extract export                  # 核对表：每条 AI 记录由一位审稿人核对
litreview import sheets/inbox/extraction-verification-01-*.csv
litreview extract adjudicate              # 审稿人改过的地方交给裁决人确认，然后导入
```

最终结果在 `data/extraction/table.csv`，每篇研究一行，每个字段一列。

### 3.7 偏倚风险评价（系统综述）

系统综述（`type = "systematic"`）才有这一步；在 `[stages.appraisal] tool = "RoB 2"` 写工具名，用于 Methods 文字。范围综述不做（PRISMA-ScR 第 12 条只把它列为可选；团队确实要做的话，可以在 review.toml 里设 `[stages.appraisal] enabled = true`）。

```bash
litreview appraise export        # 第一次会把 RoB 2 模板写到 protocol/appraisal_tool.md
```

把 `protocol/appraisal_tool.md` 改成方案里的工具（RoB 2、ROBINS-I、JBI 清单等），每个领域一行，判断从好到差排列：

```markdown
| Domain | Question | Judgements |
| --- | --- | --- |
| D1 Randomisation | Bias arising from the randomisation process? | low \| some concerns \| high |
```

```bash
litreview appraise export        # 每位审稿人一张表：每篇研究 × 每个领域，互不可见
litreview import sheets/inbox/appraisal-judgment-01-*.csv
litreview appraise adjudicate    # 分歧交给裁决人，再导入
```

每篇研究的整体判断取最差的领域。结果见 `reports/appraisal.html` 和 `results/11-appraisal/`。

### 3.8 合并分析和证据确定性（系统综述）

在 `protocol/outcomes.md` 列出结局（第一次运行 `litreview effects export` 会写模板）：

```markdown
| Outcome | Measure | Design | Description |
| --- | --- | --- | --- |
| mortality | RR | rct | All-cause mortality at 30 days |
```

效应量：OR、RR、RD（每组事件数和总人数），MD、SMD（每组均值、标准差、人数），HR 或 ratio（估计值和 95% CI），difference（估计值和 95% CI）。Design（rct 或 observational）决定 GRADE 的起点。

```bash
litreview effects export         # 两位审稿人各自录入每篇研究每个结局的数据（没报告写 NR）
litreview import sheets/inbox/effects-judgment-01-*.csv
litreview effects adjudicate     # 两人录得不一样的数字交给裁决人
litreview certainty export       # 每个结局的 GRADE：偏倚风险、不一致性、间接性、不精确性、发表偏倚
                                 # （观察性证据另有升级项）
litreview import sheets/inbox/certainty-judgment-01-*.csv
litreview certainty adjudicate
litreview report                 # reports/meta-analysis.html：森林图、结果总结表
```

合并用逆方差随机效应模型（DerSimonian-Laird），同时给固定效应结果、Q、τ² 和 I²；10 篇及以上做 Egger 检验。结果见 `results/12-meta-analysis/`。

### 3.9 写论文

```bash
litreview report
litreview export      # 每一步的结果导出为 results/ 下的 CSV，可作补充材料
```

`results/` 按步骤分成编号文件夹（00-protocol、01-identification、02-deduplication、03-abstract-screening、04-fulltext-retrieval、05-fulltext-screening、06-extraction、07-prisma、08-reports、09-audit、10-synthesis），`results/README.md` 列出每个文件和 PRISMA 各项数字。

**结果部分（PRISMA-ScR 第 18、20、21 条）**：`reports/synthesis.html` 和 `results/10-synthesis/` 里有研究特征表（每篇纳入研究一行：第一作者、年份、题目、期刊、数据库和提取的字段）、每个字段的汇总（各取值的篇数和百分比；数值的中位数、四分位距和范围；是否报告）、按年份的篇数，以及一段 Results 草稿。在 `review.toml` 里选字段：

```toml
[synthesis]
characteristics = ["study_design", "clinical_domain", "task_type"]   # [] = 全部字段
summarize = []                                                       # [] = 全部非文本字段
```

还在等人确认的值记为"awaiting"（待定），不会算成未报告。

**图**：`litreview export` 同时生成 `results/figures/`，每张图都有 PDF（矢量）、PNG（300 dpi）和 SVG 三种格式：PRISMA 流程图、按年份的篇数、每个提取字段的分布图（`[synthesis] figures = [...]` 选字段，默认和汇总表相同），以及有质量评价或合并分析时的交通灯图、汇总条形图、每个结局的森林图（10 篇及以上另有漏斗图）。`reports/synthesis.html` 里也显示这些图。

打开 `reports/status.html`，从导航能看到全部报告：

- `prisma.html`：PRISMA 2020 / PRISMA-ScR 流程图。还有记录在等待时，图上会标 "Not final"。
- 各阶段报告最后的 **"For the Methods section"**：由数据生成的一段 Methods 文字（κ、轮数、验证结果、谁做了哪些决定）。先核对再用。
- `status.html` 最后的偏离清单：每一项要么改正，要么在论文里说明理由。

## 4. 填表的规则（发给审稿人）

- 只填自己那张表；表名里有你的名字。
- 筛选表：`decision` 填 `include` 或 `exclude`；排除时 `failed_criteria` 填标准编号，例如 `E1` 或 `E1; FT2`（全文阶段必填）；`confidence` 可填 `high`、`medium` 或 `low`；`notes` 随便写。
- 试提取表：`value` 填值；没报告写 `NR`，多个值写成 `a; b`，是非题写 yes 或 no。
- 核对表：`check` 填 `correct`，或者填 `wrong` 并在 `value` 写正确的值。
- 裁决表：筛选写 `decision`；提取的 `check` 填对的那个人的名字（或 `ai`），或者填 `value` 并写正确的值。
- 别的列不要改、不要删行、不要改文件名。可以分几次填、分几次交：空着的行会跳过，下次导入时再算。

表有问题时，`import` 会拒绝整张表并列出每一行错在哪；改好再导入一次就行。

## 5. 常见情况

| 情况 | 怎么办 |
| --- | --- |
| 审稿人只填了一半 | 照常导入；`status` 会显示还差多少行 |
| 标准要改 | `litreview protocol amend --reason "..."`，再按 `status` 重新校准和验证 |
| 半年后补检 | `search add ... --round 2`，`dedup`，然后 `screen run` 和 `screen export` |
| 校准一直不过 | 讨论分歧、澄清标准（`protocol amend`），再 `calibrate new` |
| 门控没过但必须先跑 | 命令加 `--force`；会被记成偏离，报告里会写出来 |
| 换了模型或 prompt | 重新 `validate run-ai`；没过之前 `screen run` 会拒绝 |
| 某篇全文找不到 | `fulltext unavailable <id> --reason ...` |
| 想知道谁在什么时候做了什么 | 看 `audit.jsonl`，每条改数据的命令一行 |

## 6. 继续 2026 Agentic AI 综述

```bash
uv run python scripts/import_agentic_2026.py "<2026 - Agentic AI Evaluation Review 文件夹>" ai2026
litreview --project ai2026 status
```

导入后 `status` 列出要补的工作，大致是：

1. `litreview adjudicate abstract`：两个从未解决的摘要校准分歧（M00016、M00028）交给裁决人。
2. `litreview adjudicate fulltext`：全文校准里的分歧（M00095）。
3. `sheets/outbox/` 里重新发出的第二轮 UNSURE 表（`fulltext-screening-01-ai-Zhaohui.csv` 和 `...-Qinglin.csv`，各 45 篇）：原始返回的表不在文件夹里，请原来的审稿人重填，或者找到原表后把决定抄进去。
4. `litreview extract run`：208 篇纳入文献还没有提取（需要 API key）。然后 `extract export`，把 Xuguang 和 Yuhang 负责、但当时没核对的记录发出去核对。
5. 偏离清单：每项决定改正还是在论文里说明。WORKFLOW.zh.md §9 列出了哪些 2026 数字能重现、哪些不能。

## 7. 还没有的功能

- 网络 meta 分析、亚组分析和 meta 回归。
- 通过数据库 API 直接检索（现在是在网站上检索、导出、再导入）。
- LLM 花费上限。
- 分类器和提取器只用模拟回复测试过，第一次用真实模型时请先在验证集上检查。
