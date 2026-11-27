# 图形界面（GUI）操作手册

这份手册写给**操作员**：用窗口代替命令。窗口是浏览器里的一个网页，由本机的 LitReview 提供，只有这台电脑能打开（127.0.0.1）。一步步做完一个综述。窗口里每个按钮执行的就是一条 `litreview` 命令（日志里会显示出来），所以检查、门控、记录和用命令行完全一样。每一步背后的规则见 [GUIDE.zh.md](GUIDE.zh.md) 和 [WORKFLOW.zh.md](WORKFLOW.zh.md)。

审稿人和裁决人**不用**这个窗口：他们只填操作员发过去的 CSV 表（填表规则见 GUIDE.zh.md 第 4 节）。

窗口里的文字是英文，下面写到按钮时用的是窗口上的原文。

## 1. 安装和打开

不用另外安装。在 LitReview 文件夹里：

```bash
uv run litreview gui                                   # 打开上次的项目
uv run litreview gui --project agentic-ai-2027         # 打开指定项目（名字或文件夹路径）
```

它会自动在浏览器里打开 `http://127.0.0.1:8765/`。终端要一直开着，按 Ctrl+C 关掉窗口的服务。端口被占用时会自动换一个，终端里会打印实际地址。`--no-browser` 只打印地址、不自动打开浏览器。

浏览器里刷新页面不会打断正在运行的命令，刷新后会继续显示它的输出。

AI 写 prompt、筛选和提取都要用 OpenRouter 的 API key：打开窗口后点顶栏 **Settings**，在第一页的 **OpenRouter API key** 里填一次就行。key 只存在这台电脑上（`~/.config/litreview/keys.env`），不会写进项目文件夹，所以项目可以放心分享给别人。

**整个窗口不用自己选文件。** 要放进项目的文件都放在项目里固定的文件夹，按钮会自己去那里找：

| 文件夹 | 放什么 | 哪个按钮读它 |
| --- | --- | --- |
| `searches/` | 数据库导出的检索结果（RIS、MEDLINE、BibTeX、CSV） | Import a database export（导入后移到 `searches/imported/`） |
| `sheets/outbox/` | 系统生成、要发给审稿人的表 | （你从这里拿表发出去） |
| `sheets/inbox/` | 审稿人填好交回的表 | Import returned sheets（导入后移到 `sheets/imported/`） |
| `fulltexts/` | 自己找到的全文，按编号命名：`12.pdf` | Upload the full texts in the fulltexts folder |

## 2. 认识窗口

```
┌ 顶栏 ───────────────────────────────────────────────────────────────────┐
│ LitReview  [项目名 · Scoping ⇄]     Import sheets · To send · Reports ·   │
│                                      Export · Settings · 文件夹 · 刷新     │
├──────────────┬──────────────────────────────────────────────────────────┤
│ STAGES       │  Stage 3 of 6                                            │
│ ✔ Protocol   │  Title and abstract screening  [状态]                    │
│ ✔ Searches   │  ┌ Next step ─────────────────────────────────────────┐ │
│ ③ Title and… │  │ 现在该做的一步和它的按钮；Or: 其他可选的做法          │ │
│ ④ Full-text… │  └────────────────────────────────────────────────────┘ │
│ ...          │  [Calibration] [Validation] [AI screening] [People]      │
│ 审稿人、裁决人 │   每组一张卡片，卡片里是这一组的按钮                        │
│ 偏离数        │  Details · Deviations                                    │
├──────────────┴──────────────────────────────────────────────────────────┤
│ Output（点一下展开：执行的命令和输出）                                      │
└─────────────────────────────────────────────────────────────────────────┘
```

**顶栏。** 左边是当前项目名和综述类型（绿色 Scoping、紫色 Systematic），点它可以换项目或新建项目。右边：**Import sheets**（导入 `sheets/inbox/` 里所有交回的表，旁边的数字是 inbox 里有几张；inbox 空时是灰的）、**To send**（打开要发出的表）、**Reports**、**Export**、**Settings**（Review settings）、项目文件夹、刷新。浏览器跟随系统的深色模式。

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
2. **Next step 卡片**：现在该做的一步，右边是它的按钮（蓝色）。按钮是灰的时候，卡片里写着为什么（例如 “sheets/inbox is empty: put the filled sheets there first.”）。**Or:** 后面是这时也可以做的其他事（例如撤回没做完的一轮）。
3. **Waiting for these sheets to come back**：还没交回的表，**Open sheets to send** 打开它们所在的文件夹。
4. **按钮按用途分组**，每组一张卡片，卡片上写着这组是干什么的、现在有几个能用。例如摘要筛选是 **Calibration**、**Validation**（可选）、**AI screening**、**People**（发表、发裁决、导入、撤回表）。组里的按钮按使用顺序排。
   - **现在不能用的按钮是灰的，下面一行小字写着原因**（例如 “Calibration has not passed yet.”、“No sheet is out.”）。所以只要点得动的按钮，都是现在可以做的。
   - 蓝色的是下一步该点的。
   - 打开文件或文件夹的按钮（铅笔、文件夹图标）随时都能点。
5. **Details**：数字（κ、一致率、篇数等），可以用鼠标选中复制。
6. **Deviations**：这个阶段偏离默认规则的地方。每一项要么改正，要么在论文 Methods 里说明理由。

**下面：Output。** 平时收起，只显示最后一行；点一下展开。命令运行时会自动展开：先显示执行的命令（`$ litreview ...`），再显示输出。命令出错时会弹出一个提示框，写出错误（例如表里每一行的问题），完整输出在日志里。

**运行中：** 命令在后台执行，顶栏显示 “Running …”，这时按钮是灰的，不能点。执行完会自动刷新所有阶段。

**点按钮之后：**

- 不需要参数的按钮直接执行。
- 需要参数的会弹出一个表单：带 “(optional)” 的可以不填；按 **Run** 执行，按 **Cancel** 取消。必填项空着会提示 “required”，不会执行。不用选文件：文件都放在项目的固定文件夹里（见第 1 节）。
- “Edit …” 按钮（铅笔图标）直接在网页里编辑项目的文本文件（review.toml、protocol.md、prompt、表单等）：改完按 **Save** 或 Ctrl+S。review.toml 保存前会检查，写错了会提示哪一行，不会写进去；有没保存的改动时关掉编辑框会先问一下。想用自己的编辑器就点 **Open in another app**。文件还不存在时会提示：这个阶段的第一条命令会先写一个模板。
- “Open …” 按钮（文件夹图标）用系统的文件管理器打开项目里的文件夹。

## 3. 一步一步

下面每一步都可以简单地这样做：**选中左边第一个不是 done 的阶段，点 ▶ 蓝色按钮，按提示操作。** 下面把每一步具体是什么写出来。

### 3.1 新建项目：先选综述类型

1. 点顶栏左边的项目名（还没有项目时，页面中间有 **New review** 按钮），选 **New review…**，弹出 “New review” 窗口。
2. **先选综述类型**（两个选项都不默认选中，必须选一个）：
   - **Scoping review**（范围综述）：回答宽泛的问题、梳理证据（JBI；按 PRISMA-ScR 报告）。做数据图表化和描述性综合，不做偏倚风险评价、合并分析和 GRADE。
   - **Systematic review**（系统综述）：回答聚焦的问题（按 PRISMA 2020 报告）。做数据提取、偏倚风险评价、合并分析和 GRADE。

   类型决定：左边有哪些阶段、阶段叫什么、方案模板（范围综述是 PCC 和 PRISMA-ScR 的各节，系统综述是 PICO、偏倚风险、合并分析、GRADE 的各节）、流程图和报告用哪个指南。
3. 在 Name 里输入名字（例如 `agentic-ai-2027`），会建在 LitReview 文件夹的 `reviews/` 下；也可以输入完整路径，建在别处（例如 Dropbox）。
4. 点 **Create**。没选类型或没写名字会提示，不会创建。
5. 建好后自动打开。以后再打开窗口会自动打开上次的项目；要换项目点顶栏左边的项目名，在列表里双击项目（列出的是 `reviews/` 下的所有项目；放在别处的项目在下面输入完整路径）。

命令行也一样：`litreview init <名字> --type scoping` 或 `--type systematic`；不写 `--type` 会在终端里问你选哪个。

### 3.2 Protocol：写方案，AI 写 prompt，锁定

1. 点顶栏 **Settings**（或这一阶段的 **Review settings…**），填：
   - **Reviewers**：审稿人，一行一个名字，至少两个（每人会收到自己的表）。
   - **Adjudicator**：裁决人，处理分歧的第三个人。
   - **Registration**：注册号（OSF、PROSPERO 等）；没注册留空，会列为偏离。
   - **Screening prompts**：筛选 prompt 就是 AI 筛每篇文献时用的指令（纳入排除标准、判断规则、示例）。
     - **Who writes them**：选 "The AI, from protocol.md"（默认，AI 根据方案写，你们再改）或 "We write them ourselves"（自己照模板写）。
     - **Model that writes them**：AI 写 prompt 用哪个模型。
   - **OpenRouter API key**：见第 1 节。
   - **AI models** 页：筛选和提取每个 AI 步骤选模型。筛选和提取还可以选 **Strategy**：`single`（一个模型，没把握的交给人）或 `dual`（两个模型，不一致时由 judge 决定）。

   点 **Save**。
2. 点 **Edit the protocol (protocol.md)**，在弹出的编辑框里写方案：研究问题、纳入排除标准（范围综述是 PCC，系统综述是 PICO 和研究设计）、文献类型、年份、语言等。**AI 是照着这份方案写 prompt 的，所以纳入排除标准要写清楚。**
3. 点 **▶ AI writes the screening prompts from the protocol**（大约一分钟）。AI 会写好：
   - `protocol/prompts/abstract.md`：题目摘要筛选的 prompt；
   - `protocol/prompts/fulltext.md`：全文筛选的 prompt。

   每个 prompt 里有纳入标准（I1、I2…）、排除标准（E1、E2…）、全文专用的排除标准（FT1…，只在全文 prompt 里）、判断规则和几个示例。之前改过的 prompt 不会丢，会存到 `protocol/prompts/previous/`。

   AI 照着 `protocol/prompts/drafting.md` 里的指令写 prompt。想改它怎么写（比如标准写得更细、示例多几个、用中文写），点 **Edit how the AI writes them** 改这份指令，保存后再点第 3 步。指令里的 `{kind}`、`{frame}`、`{abstract}`、`{fulltext}` 会自动换成综述类型、PCC/PICO 和两个 prompt 的模板；最上面 `<!-- -->` 里的说明不会发给 AI。把文件清空保存，就回到默认指令。每个项目有自己的一份。
4. 点 **Edit the title and abstract prompt** 和 **Edit the full-text prompt**，**一定要读一遍并修改**：标准对不对、示例合不合适。两个 prompt 的 I 和 E 编号要一致（锁定时会检查）。不满意也可以改方案后再点一次第 3 步，重新生成。
5. 点 **▶ Lock the protocol**。日志显示 locked，Protocol 变成 done。

以后要改方案或 prompt：改好文件，再点 **Amend the protocol**，写清楚为什么改。受影响阶段的校准会重新来。锁定后也可以再点 **AI writes the screening prompts** 让 AI 重写：旧 prompt 存到 `protocol/prompts/previous/`，新 prompt 要点 Amend 之后才会用于筛选。

### 3.3 Searches：检索和去重

每个数据库做一次：

- **有 API 的（PubMed、Europe PMC、arXiv）**：点 **Search a database through its API**，选数据库，填检索轮次（第一次是 1）、检索式（原样）、可选的日期范围，点 Run。会取回全部记录；命中数超过上限会拒绝执行，需要缩小检索式或分段。
- **没有 API 的（Embase、Web of Science、Scopus 等）**：先在网站上检索并导出 RIS / MEDLINE / BibTeX / CSV 文件，点 **Open the searches folder** 把文件放进去，然后点 **Import a database export**：在下拉框里选这个文件，填轮次、检索日期、检索式（原样照抄）。数据库名一般能从文件里读出来，可以不填。导入后文件会移到 `searches/imported/`，下拉框里只剩还没导入的。
- **其他方法**（查参考文献、网站、专家推荐）：同样用 **Import a database export**，在 “Other method” 里写方法（例如 `citation searching`），检索式一栏写明怎么找到的。

全部导入后点 **▶ Deduplicate**。Details 里会显示每轮多少条、去重后多少条。

以后补检：轮次填 2，做法相同，再去重一次。

### 3.4 Title and abstract screening：摘要筛选

这一阶段要在“发表 → 等人填 → 导入”之间来回几次。每次都跟着 ▶ 按钮走。

**a. 校准（两位审稿人筛同样的随机一批，看一致性）**

1. 点 **▶ New calibration round**，系统随机抽一批（默认 25 篇），给每位审稿人生成一张表。
2. 点顶栏 **To send**（或页面上的 **Open sheets to send**），打开 `sheets/outbox/`，把两张表（文件名里有审稿人名字）分别发给两位审稿人。
3. 状态变成 **waiting for people**。审稿人各自填好交回后，把表放进 `sheets/inbox/`。
4. 点 **▶ Import returned sheets**，不用选文件：`sheets/inbox/` 里所有的表一次导入，导入成功的移到 `sheets/imported/`。有问题的表留在 inbox，弹窗里写出每一行错在哪；改好再点一次。
5. 两人有分歧时，▶ 会变成 **Send disagreements to the adjudicator**：点它，把生成的裁决表发给裁决人，交回后同样导入。
6. Details 显示这一轮的 κ 和一致率。没通过（红色 failed）：两人讨论分歧，需要的话在 protocol 改标准，然后再点 **New calibration round**。

**b. 验证（可选：AI 和人工共识比较）**

验证**默认是可选的**，校准通过后就可以直接让 AI 筛全部（c）。想先检验 AI 的话：

1. 点 **New validation set (optional)**，把表发给审稿人，交回后导入，有分歧就交给裁决人。
2. 点 **AI screens the validation set (optional)**。Details 里显示 κ、敏感度、特异度；结果不好就改 prompt 或换模型。

要把验证设成必须做：在顶栏 **Settings** 的筛选页勾选 **Required before the AI screens every record**。

**c. 全量筛选**

1. 点 **▶ AI screens every record**。校准没通过时会拒绝（验证设成必须时，验证没过也会拒绝）。
2. 点 **▶ Send screening sheets**，把表发给审稿人，交回后导入。
3. 点 **▶ Send disagreements to the adjudicator**，裁决表交回后导入。
4. abstract 变成 done。

### 3.5 Full-text retrieval：获取全文

1. 点 **▶ Download open-access full texts**，自动下载能下到的。
2. 点 **List the full texts to find (by number)**，生成 `fulltexts/to-find.csv`：还缺全文的论文，每篇有编号（去重后给每篇论文的编号 1、2、3…）、标题、DOI 和链接。
3. 点 **Open the fulltexts folder**，把找到的全文按编号命名（`12.pdf`，也可以是 JATS XML 或 HTML）放进去，再点 **Upload the full texts in the fulltexts folder**。已有全文的跳过，对不上的文件会列出来。
4. 找不到的：点 **Mark full texts unavailable**，勾选同一原因的所有论文，选原因（选 `other` 时要写 Note），一次标完。这些原因会进 PRISMA 流程图。
5. 点 **▶ Parse full texts**。

### 3.6 Full-text screening：全文筛选

和 3.4 完全一样（校准 → 可选的验证 → 全量筛选），按钮名字相同。区别是全文排除时审稿人必须在表里写标准编号（例如 `E2`、`FT3`）。

### 3.7 Data charting / Data extraction：数据图表化或数据提取

范围综述里这一阶段叫 Data charting，系统综述里叫 Data extraction，做法一样，只是按钮名字不同（下面括号里是系统综述的名字）。

1. 点 **▶ Confirm the charting form**（**Confirm the extraction form**）。第一次会在 `protocol/extraction_form.md` 写一个模板。
2. 点 **Edit the form**，改成你们的字段（每个字段一行，格式见 GUIDE.zh.md 3.6），保存。
3. 再点一次，锁定表单。
4. 试提取：点 **New pilot round** → 发表、导入 → 点 **AI charts the pilot sources**（**AI extracts the pilot studies**） → 有分歧就 **Send disagreements to the adjudicator** 再导入。
5. 点 **▶ AI charts every included source of evidence**（**AI extracts every included study**）。试提取没通过时会拒绝：试提取是必须的。
6. 点 **▶ Send checking sheets**，每条 AI 记录由一位审稿人核对；交回后导入。
7. 点 **▶ Send disagreements to the adjudicator**，交回后导入。

### 3.8 Risk of bias、Effect data、Certainty（系统综述）

三个阶段做法一样：

1. 先点 **Send … sheets**（例如 **Send appraisal sheets**）。第一次会写一个模板（`protocol/appraisal_tool.md` 或 `protocol/outcomes.md`）。
2. 点 **Edit protocol/…** 把模板改成你们的工具（appraisal：`appraisal_tool.md`）或结局（effects：`outcomes.md`），保存。certainty 用 effects 里同一份结局表，没有自己的模板。
3. 再点 **Send … sheets**，每位审稿人一张表，各自填，交回后导入。
4. 点 **Send disagreements to the adjudicator**，交回后导入。

effects 做完再做 certainty（GRADE）。范围综述没有这三个阶段。

### 3.9 报告和导出

- 顶栏 **Reports**：生成全部报告，并在浏览器新标签页打开 `reports/status.html`（从导航能看到 PRISMA 流程图、各阶段报告和 Methods 文字）。
- 顶栏 **Export**：把每一步的结果导出成 CSV 和图（PDF、PNG、SVG），打开 `results/` 文件夹。
- 顶栏的文件夹图标：打开整个项目文件夹。

随时都可以生成报告；还有记录在等待时，流程图上会标 “Not final”。

## 4. 常见问题

| 情况 | 怎么办 |
| --- | --- |
| 打开窗口没有项目 | 点 **Open a review** 或顶栏左边，在列表里选，或者用 `--project <名字>` 打开 |
| 选了路径却说 “has no review.toml” | 要写项目文件夹本身的路径，不是它的上一级 |
| AI 步骤报 “missing_key” 或 “could not be reached” | 在顶栏 **Settings** 第一页填 OpenRouter API key |
| 直接改了 review.toml 文件，窗口没变化 | 点顶栏的刷新图标（用表单保存的会自动刷新） |
| 点按钮弹出错误 | 看日志里的完整输出；常见的是审稿人没设（去 review.toml 写 `reviewers`）、门控没过、表填错 |
| 按钮都是灰的 | 命令还在执行（顶栏显示 Running…）就等它结束；否则看按钮下面的小字，写着为什么现在不能用 |
| 想用自己的编辑器改 .md、.toml | 编辑框左下角点 **Open in another app**，用系统默认程序打开；默认程序不对时在系统里改（Linux：`xdg-mime default nvim.desktop text/markdown`） |
| 审稿人只交了一半 | 照常导入，空着的行会跳过；页面上会显示还差多少 |
| 门控没过但必须先跑 | 窗口里不能跳过校准和试提取；确实需要时用命令行加 `--force`（会记成偏离） |
| 想看某个按钮对应哪条命令 | 鼠标停在按钮上；点了以后日志里也会显示 |

窗口里做的每一步也都可以用命令行做（见 GUIDE.zh.md），两边可以混用：命令行做完后在窗口点 **Refresh** 就能看到。
