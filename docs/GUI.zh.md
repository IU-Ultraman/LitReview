# 图形界面（GUI）操作手册

这份手册写给**操作员**：用窗口代替命令，一步步做完一个综述。窗口里每个按钮执行的就是一条 `litreview` 命令（日志里会显示出来），所以检查、门控、记录和用命令行完全一样。每一步背后的规则见 [GUIDE.zh.md](GUIDE.zh.md) 和 [WORKFLOW.zh.md](WORKFLOW.zh.md)。

审稿人和裁决人**不用**这个窗口：他们只填操作员发过去的 CSV 表（填表规则见 GUIDE.zh.md 第 4 节）。

窗口里的文字是英文，下面写到按钮时用的是窗口上的原文。

## 1. 安装和打开

第一次（在 LitReview 文件夹里）：

```bash
uv sync --extra gui
```

以后每次打开：

```bash
uv run litreview gui                                   # 打开上次的项目
uv run litreview gui --project agentic-ai-2027         # 打开指定项目（名字或文件夹路径）
```

NixOS 上要在 `nix-shell` 里运行（`shell.nix` 提供 Qt 需要的系统库），否则会报 `libfreetype.so.6` 找不到：

```bash
nix-shell --run "uv run --extra gui litreview gui"
```

AI 筛选和提取要用 OpenRouter 的 key：先按 GUIDE.zh.md 第 1 节把 `.env` 放好，再打开窗口。

## 2. 认识窗口

```
┌ 工具栏 ─────────────────────────────────────────────────────────────┐
│ New project… | Open project… | Refresh | Import returned sheets… |  │
│ Sheets to send | Returned sheets | Reports | Export results |        │
│ Review settings… | Project folder                                   │
├─────────────────────────────────────────────────────────────────────┤
│ 项目名 · [综述类型] · 审稿人 · 裁决人                                  │
│ Next: 下一条该做的命令          （有偏离时显示 “N deviations”）        │
├───────────────┬─────────────────────────────────────────────────────┤
│ ● Protocol    │  选中阶段的页面：                                     │
│   done        │   状态和说明                                          │
│ ● Searches    │  Next: 下一步                                         │
│   done        │   ▶ 蓝色按钮 = 现在该点的                             │
│ ● Title and…  │     其他按钮 = 这个阶段的其他操作                      │
│   your turn   │   Import returned sheets…                            │
│ ...           │   在等哪些表、Details（κ、数量等）、Deviations         │
├───────────────┴─────────────────────────────────────────────────────┤
│ 日志：$ litreview ...  和命令的输出                                   │
└─────────────────────────────────────────────────────────────────────┘
```

**顶上：综述类型。** 项目名后面的色块写着这是哪种综述：绿色 “scoping review (JBI, PRISMA-ScR)” 或紫色 “systematic review (PRISMA 2020)”。

**左边：阶段列表。** 只列出这种综述要做的阶段，按顺序排列。窗口上显示的是阶段名称（英文），括号里是命令里用的名字：

| 窗口上的名字 | 命令里 | 是什么 | 范围综述 | 系统综述 |
| --- | --- | --- | --- | --- |
| Protocol | protocol | 方案和纳入排除标准 | ✔ | ✔ |
| Searches | identification | 检索和去重 | ✔ | ✔ |
| Title and abstract screening | abstract | 题目摘要筛选 | ✔ | ✔ |
| Full-text retrieval | retrieval | 全文获取 | ✔ | ✔ |
| Full-text screening | fulltext | 全文筛选 | ✔ | ✔ |
| Data charting / Data extraction | extraction | 数据图表化（范围综述的叫法）/ 数据提取（系统综述） | ✔ | ✔ |
| Risk of bias | appraisal | 偏倚风险评价 | — | ✔ |
| Effect data and meta-analysis | effects | 效应数据和合并分析 | — | ✔ |
| Certainty of evidence (GRADE) | certainty | GRADE 证据确定性 | — | ✔ |

所以范围综述是 6 个阶段，系统综述是 9 个。

每个阶段下面一行是状态，颜色不同：

| 状态 | 颜色 | 意思 |
| --- | --- | --- |
| done | 绿 | 完成了 |
| your turn | 蓝 | 轮到操作员做事 |
| waiting for people | 棕 | 表已经发出去，在等人交回 |
| failed | 红 | 没通过检查（例如校准 κ 不够），要处理 |
| not yet | 灰 | 前面的阶段还没完成 |

鼠标停在阶段上会显示一句说明。打开项目时，会自动选中第一个没完成的阶段。

**右边：阶段页面。** 从上到下：

1. 阶段名、状态和说明。
2. **Next**：现在该做什么（和 `litreview status` 给的一样）。
3. 按钮。**带 ▶ 的蓝色按钮是现在该点的**，其余是这个阶段的其他操作。鼠标停在按钮上会显示它做什么。
4. **Import returned sheets…**：导入交回的表（需要人填表的阶段才有）。
5. **Waiting for these sheets to come back**：还没交回的表，旁边有 **Open sheets to send** 打开要发出的表所在的文件夹。
6. **Details**：数字（κ、一致率、篇数等），可以用鼠标选中复制。
7. **Deviations**：这个阶段偏离默认规则的地方（棕色）。每一项要么改正，要么在论文 Methods 里说明理由。

**下面：日志。** 每点一次按钮，先显示执行的命令（`$ litreview ...`），再显示输出。命令出错时会弹出一个提示框，写出错误的最后一行，完整内容在日志里。

**运行中：** 命令在后台执行，窗口底部显示 “Working…”，这时按钮是灰的，不能点。执行完会自动刷新所有阶段。

**点按钮之后：**

- 不需要参数的按钮直接执行。
- 需要参数的会弹出一个表单：带 “(optional)” 的可以不填；文件可以点 **Choose…** 选择；按 **Run** 执行，按 **Cancel** 取消。必填项空着会提示 “required”，不会执行。
- “Open …” 按钮打开项目里的文件（用系统给这种文件设的默认程序）。文件还不存在时会提示：这个阶段的第一条命令会先写一个模板。

## 3. 一步一步

下面每一步都可以简单地这样做：**选中左边第一个不是 done 的阶段，点 ▶ 蓝色按钮，按提示操作。** 下面把每一步具体是什么写出来。

### 3.1 新建项目：先选综述类型

1. 工具栏点 **New project…**，弹出 “New review” 窗口。
2. **先选综述类型**（两个选项都不默认选中，必须选一个）：
   - **Scoping review**（范围综述）：回答宽泛的问题、梳理证据（JBI；按 PRISMA-ScR 报告）。做数据图表化和描述性综合，不做偏倚风险评价、合并分析和 GRADE。
   - **Systematic review**（系统综述）：回答聚焦的问题（按 PRISMA 2020 报告）。做数据提取、偏倚风险评价、合并分析和 GRADE。

   类型决定：左边有哪些阶段、阶段叫什么、方案模板（范围综述是 PCC 和 PRISMA-ScR 的各节，系统综述是 PICO、偏倚风险、合并分析、GRADE 的各节）、流程图和报告用哪个指南。
3. 在 Name 里输入名字（例如 `agentic-ai-2027`），会建在 LitReview 文件夹的 `reviews/` 下；也可以输入完整路径，建在别处（例如 Dropbox）。
4. 点 **Create**。没选类型或没写名字会提示，不会创建。
5. 建好后自动打开。以后再打开窗口会自动打开上次的项目；要换项目点 **Open project…**，**进入**项目文件夹（里面有 `review.toml` 的那个）再确定。

命令行也一样：`litreview init <名字> --type scoping` 或 `--type systematic`；不写 `--type` 会在终端里问你选哪个。

### 3.2 Protocol：写方案并锁定

这一步要准备三个文件，都可以在窗口里的表单填，不用自己管格式：

| 文件 | 表单按钮 | 格式 |
| --- | --- | --- |
| `review.toml` | **Review settings (reviewers, registration, AI models)…**（工具栏 **Review settings…** 也一样） | TOML 设置文件。表单只列常用的几项，其他设置和注释保持不变 |
| `protocol/protocol.md` | **Write the protocol…** | 自由的 Markdown 文本，按 `## ` 分节；格式没有要求，锁定时整份存档，报告里引用 |
| `protocol/criteria.md` | **Eligibility criteria…** | **格式固定**，筛选直接读它：`## Question`、`## Inclusion`、`## Exclusion`、可选 `## Full-text exclusion`，每节一行一条 |

1. 点 **Review settings…**，填：
   - **Reviewers**：审稿人，一行一个名字，至少两个（每人会收到自己的表）。
   - **Adjudicator**：裁决人，处理分歧的第三个人。
   - **Registration**：注册号（OSF、PROSPERO 等）；没注册留空，会列为偏离。
   - **Risk of bias tool**（只有系统综述有这一项）：偏倚风险工具的名字（RoB 2、ROBINS-I 等），写进 Methods。
   - **AI models: screening** 和 **AI models: extraction**：筛选和提取**分别**选：
     - **Strategy**：`dual`（两个模型 A、B，不一致或没把握时由 judge 决定）或 `single`（只用模型 A，省钱；它没把握的交给人，这时 B 和 judge 是灰的）。例如筛选用 dual、提取用 single。
     - 下面每个角色选一个模型（下拉框列出 LitKit 注册表里的模型，也可以直接输入）。
     - 换了筛选的策略或模型要重新验证；换了提取的要重新试提取。

   点 **Save**。值不合法（例如写错的策略名）会提示，文件不会被改。
2. 点 **Write the protocol…**：每一节一个输入框（范围综述是 PCC 和 PRISMA-ScR 的各节，系统综述是 PICO、偏倚风险、合并分析、GRADE 的各节），照着填，点 Save。要增删或改节名，用 **Open protocol/protocol.md as a file** 直接改文件。
3. 点 **Eligibility criteria…**：
   - **Question**：研究问题和背景，审稿人和 AI 都会看到这段话。
   - **Inclusion criteria**：一行一条，自动编号 I1、I2…；要全部满足才纳入。
   - **Exclusion criteria**：一行一条，编号 E1、E2…；满足任何一条就排除。
   - **Full-text exclusion criteria**（可选）：只有看全文才能判断的排除标准，编号 FT1…，只在全文筛选用。

   审稿人排除时写的就是这些编号，所以**锁定后不要随便调整顺序**。问题或纳入标准空着时不能保存。
4. 点 **▶ Lock the protocol**。日志显示 locked，Protocol 变成 done。

三个表单旁边还有 **Open … as a file** 按钮，可以直接打开文件改（例如 `review.toml` 里表单没有的设置：校准轮的篇数、阈值等）。直接改文件和用表单改效果一样。

以后要改方案或标准：用同样的表单改好，保存（表单顶上会提醒方案已锁定），再点 **Amend the protocol**，写清楚为什么改。受影响阶段的校准和验证会重新来。

### 3.3 Searches：检索和去重

每个数据库做一次：

- **有 API 的（PubMed、Europe PMC、arXiv）**：点 **Search a database through its API**，选数据库，填检索轮次（第一次是 1）、检索式（原样）、可选的日期范围，点 Run。会取回全部记录；命中数超过上限会拒绝执行，需要缩小检索式或分段。
- **没有 API 的（Embase、Web of Science、Scopus 等）**：先在网站上检索并导出 RIS / MEDLINE / BibTeX / CSV 文件，然后点 **Import a database export**：选文件、填数据库名、轮次、检索日期、检索式（原样照抄）。
- **其他方法**（查参考文献、网站、专家推荐）：同样用 **Import a database export**，在 “Other method” 里写方法（例如 `citation searching`），检索式一栏写明怎么找到的。

全部导入后点 **▶ Deduplicate**。Details 里会显示每轮多少条、去重后多少条。

以后补检：轮次填 2，做法相同，再去重一次。

### 3.4 Title and abstract screening：摘要筛选

这一阶段要在“发表 → 等人填 → 导入”之间来回几次。每次都跟着 ▶ 按钮走。

**a. 校准（两位审稿人筛同样的随机一批，看一致性）**

1. 点 **▶ New calibration round**。“Papers given by the team” 一般留空（随机抽）；只有团队指定了文献时才选一个 CSV（会记成偏离）。
2. 点工具栏 **Sheets to send**，打开 `sheets/outbox/`，把两张表（文件名里有审稿人名字）分别发给两位审稿人。
3. 状态变成 **waiting for people**。审稿人各自填好交回后，把表放进 `sheets/inbox/`（工具栏 **Returned sheets** 打开这个文件夹）。
4. 点 **▶ Import returned sheets…**，选交回的表（可以一次选多张），点 Run。表有问题会拒绝整张表，日志里写出每一行错在哪；改好再导入。
5. 两人有分歧时，▶ 会变成 **Send disagreements to the adjudicator**：点它，把生成的裁决表发给裁决人，交回后同样导入。
6. Details 显示这一轮的 κ 和一致率。没通过（红色 failed）：两人讨论分歧，需要的话在 protocol 改标准，然后再点 **New calibration round**。

**b. 验证（AI 和人工共识比较）**

1. 点 **▶ New validation set**，把表发给审稿人，交回后导入，有分歧就交给裁决人。
2. 点 **▶ AI screens the validation set**。日志里显示 κ、敏感度、特异度；没通过就换模型或 prompt（在 review.toml 里），再点一次。

**c. 全量筛选**

1. 点 **▶ AI screens every record**。校准或验证没通过时会拒绝；必须先跑的话勾选 “Run although the gate has not passed”（会记成偏离，报告里会写出来）。
2. 点 **▶ Send screening sheets**，把表发给审稿人，交回后导入。
3. 点 **▶ Send disagreements to the adjudicator**，裁决表交回后导入。
4. abstract 变成 done。

### 3.5 Full-text retrieval：获取全文

1. 点 **▶ Download open-access full texts**，自动下载能下到的。
2. 点 **List the full texts to find (by number)**，生成 `sheets/outbox/fulltexts-to-find.csv`：还缺全文的论文，每篇有编号（去重后给每篇论文的编号 1、2、3…）、标题、DOI 和链接。
3. 把找到的全文按编号命名（`12.pdf`，也可以是 JATS XML 或 HTML），放进同一个文件夹，点 **Upload a folder of full texts** 选这个文件夹。已有全文的跳过，对不上的文件会列出来。
4. 找不到的：点 **Mark full texts unavailable**，勾选同一原因的所有论文，选原因（选 `other` 时要写 Note），一次标完。这些原因会进 PRISMA 流程图。
5. 点 **▶ Parse full texts**。

### 3.6 Full-text screening：全文筛选

和 3.4 完全一样（校准 → 验证 → 全量筛选），按钮名字相同。区别是全文排除时审稿人必须在表里写标准编号（例如 `E2`、`FT3`）。

### 3.7 Data charting / Data extraction：数据图表化或数据提取

范围综述里这一阶段叫 Data charting，系统综述里叫 Data extraction，做法一样，只是按钮名字不同（下面括号里是系统综述的名字）。

1. 点 **▶ Confirm the charting form**（**Confirm the extraction form**）。第一次会在 `protocol/extraction_form.md` 写一个模板。
2. 点 **Open protocol/extraction_form.md**，改成你们的字段（每个字段一行，格式见 GUIDE.zh.md 3.6），保存。
3. 再点一次，锁定表单。
4. 试提取：点 **New pilot round** → 发表、导入 → 点 **AI charts the pilot sources**（**AI extracts the pilot studies**） → 有分歧就 **Send disagreements to the adjudicator** 再导入。
5. 点 **▶ AI charts every included source of evidence**（**AI extracts every included study**）。
6. 点 **▶ Send checking sheets**，每条 AI 记录由一位审稿人核对；交回后导入。
7. 点 **▶ Send disagreements to the adjudicator**，交回后导入。

### 3.8 Risk of bias、Effect data、Certainty（系统综述）

三个阶段做法一样：

1. 先点 **Send … sheets**（例如 **Send appraisal sheets**）。第一次会写一个模板（`protocol/appraisal_tool.md` 或 `protocol/outcomes.md`）。
2. 点 **Open protocol/…** 把模板改成你们的工具（appraisal：`appraisal_tool.md`）或结局（effects：`outcomes.md`），保存。certainty 用 effects 里同一份结局表，没有自己的模板。
3. 再点 **Send … sheets**，每位审稿人一张表，各自填，交回后导入。
4. 点 **Send disagreements to the adjudicator**，交回后导入。

effects 做完再做 certainty（GRADE）。范围综述没有这三个阶段。

### 3.9 报告和导出

- 工具栏 **Reports**：生成全部报告，并打开 `reports/status.html`（从导航能看到 PRISMA 流程图、各阶段报告和 Methods 文字）。
- 工具栏 **Export results**：把每一步的结果导出成 CSV 和图（PDF、PNG、SVG），打开 `results/` 文件夹。
- 工具栏 **Project folder**：打开整个项目文件夹。

随时都可以生成报告；还有记录在等待时，流程图上会标 “Not final”。

## 4. 常见问题

| 情况 | 怎么办 |
| --- | --- |
| 打开窗口显示 “No project open” | 点 **Open project…** 进入项目文件夹，或者用 `--project <名字>` 打开 |
| 选了文件夹却说 “has no review.toml” | 要进入项目文件夹本身再确定，不是它的上一级 |
| 直接改了 review.toml 文件，窗口没变化 | 点工具栏 **Refresh**（用表单保存的会自动刷新） |
| 点按钮弹出错误 | 看日志里的完整输出；常见的是审稿人没设（去 review.toml 写 `reviewers`）、门控没过、表填错 |
| 按钮都是灰的 | 命令还在执行（底部显示 Working…），等它结束 |
| .md、.toml 文件用 Office 打开 | 窗口用系统默认程序打开文件；在系统里把这种文件的默认程序改成文本编辑器（Linux：`xdg-mime default nvim.desktop text/markdown`） |
| 审稿人只交了一半 | 照常导入，空着的行会跳过；页面上会显示还差多少 |
| 门控没过但必须先跑 | 在弹出的表单里勾选 “Run although the gate has not passed”；会记成偏离 |
| 想看某个按钮对应哪条命令 | 鼠标停在按钮上；点了以后日志里也会显示 |

窗口里做的每一步也都可以用命令行做（见 GUIDE.zh.md），两边可以混用：命令行做完后在窗口点 **Refresh** 就能看到。
