# Bumi Agent 评测数据集工具箱

[质检如何核对工具约束、用户要求和裁决类型](references/quality.md)

这个 Skill 用两个不同的原生模型构建布米评测集。A 根据能力和所需证据出题，B 先盲审再用反例检查。正常修订交回 A，异常和争议在本地检测器里裁决。工具箱不运行被测布米，不给真实回答打分。

[运行双模型作业](references/dual.md) · [查看质量验证方法](references/assurance.md) · [打开静态检测器](#快速启动)

新建前先冻结各轮的考点和证据。开卷复核将原始需求、分组目标与题稿逐项核对，识别偏题、隐藏步骤和重复扣分。核对后的经验按任务复用，撤销一批不会删除其他批次仍在使用的经验。

## 出题与质检流程

![原生模型 A 根据目标能力和证据生成初稿。B 先盲审再核对反例，争议交检测器人工裁决。修正当批数据集后整批复检。无遗留问题即可交付，已确认的修订经验留给下一批。](docs/workflow.svg)

- **橙色箭头**表示当批修订。改题后要复检整批数据，包括未改动的关联题。
- **绿色虚线**表示跨批次复用。下一批出题前先读相关经验，误报和演示题不写入经验库。

[如何修订当批题库](references/inspector.md) · [如何让下一批出题复用经验](references/lessons.md) · [Mermaid 流程图源码](docs/workflow.mmd)

## 两种使用方式

| 任务 | 使用入口与边界 |
| --- | --- |
| 原生建集、修订或语义质检 | 在 Codex 中使用本 Skill。先核对不同型号、会话和可见范围。用双模型作业登记和运行任务。 |
| 检查已有表格、整理题稿、离线对账 | 本地 Python 即可做静态检查。Excel 单表只能检查可见内容。静态零告警不等同于双模型通过。 |

### 在检测器中裁决

使用与作业相同的工作目录和项目名启动检测器。进入“人工裁决”，查看问题、证据、反例和修改历史。普通作业不必逐题确认。遇到规则冲突或缺少授权时，先确认依据。保存决定后仍需复检。需要从浏览器继续原生任务时可明确添加 --allow-native-run，默认不发起模型调用。

~~~sh
python -B -X utf8 scripts/inspector.py --quality-root ./local-data --project 布米题库
~~~

### 怎样核验题目有价值

给每个主考点写出必要证据、合理替代和缺失能力时的失败方式。只关心会改变评测判断或交付结果的差异。用输入变换查语义关系，用已知缺陷验证检测器，再按同源题族隔离独立验收集。业务经验只在确认修正后跨批复用。候选规则先观察，不允许执行模型生成的任意代码。

## 裁决页预览

![检测器内的裁决演示，包含用户原话、可见上下文、两方依据、反例、待办和处理入口](docs/adjudication.png)

图中使用合成争议演示界面。按批次查看实际原生任务时，可按场景、争议和隔离状态筛选，沿来源跳到关联轮次。批次核准前单独记录已修订轮数，避免重复计入通过量。

## 检测器预览

**想先看效果？** 按[快速启动](#快速启动)打开检测器。首页自带一批故意留有错误的合成题，可以直接修改、撤销和复检。运行静态示例、格式审校和抽测只需本地 Python 环境。完整建集和语义质检另需能使用两个不同型号的已登录 Codex 原生环境。正式导出另需[平台校验环境](#正式导出)。

[建集 Skill](SKILL.md) · [五场景示例](assets/example.json) · [Excel 模板](assets/template.xlsx) · [检测器指南](references/inspector.md) · [平台契约](references/platform.md)

![检测器的左侧按会话和轮次列出异常，右侧对照题目、判据和工具策略，示例展示两次必要请求误标为高难的情况](docs/inspector.png)

## 快速启动

准备 Python 3.11 或更高版本。用 Git 下载项目，也可以在 GitHub 选择 **Code → Download ZIP**，解压后进入项目根目录。

```sh
git clone https://github.com/Xiang-mira/bumi-agent-eval-dataset-toolkit.git bumi-eval-dataset
cd bumi-eval-dataset
```

### Windows

首次使用建议在 PowerShell 中创建独立环境。

```powershell
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r scripts/requirements.txt
.\.venv\Scripts\python.exe -B -X utf8 scripts/inspector.py
```

也可以双击 **启动检测器.cmd**。它优先使用 Codex 自带的 Python，找不到时使用 `py -3`。这个入口不会自动选用 `.venv`，请确认对应解释器已安装依赖。

### macOS 和 Linux

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r scripts/requirements.txt
python -B -X utf8 scripts/inspector.py
```

### 打开检测器

浏览器会自动打开 `http://127.0.0.1:8765/`。端口被占用时，请用终端打印的地址。需要手动指定端口时，在启动命令末尾加 `--port 8766 --no-browser`。

**退出前先下载工作包。** 检测器只监听本机地址。保存操作会更新当前工作副本，原文件保持不变。切换批次、另开标签页或停止服务前，下载工作包和需要保留的修订记录。按 `Ctrl+C` 停止服务。

## 跟着示例修一道题

1. 打开「问题核验」，选中 `DIFF-03`。示例里，用户刚碰过音量键，请布米重新查音量，再报北京时间。
2. 在「工具与分支」中核对两项必要请求。设备状态和时钟各查一次，工具难度应为中，题目却标成了高。
3. 回到「题目与回复」，点击「采用中难度」和「保存并复检」。本例只纠正档位，两次读取及顺序要求未变，可选「已核实，继续沿用」。核对差异后确认保存，再到「修订记录」查看改动。
4. 想看一批通过静态检查的题，导入 [assets/example.json](assets/example.json)。它包含 **5 个会话、7 轮对话**，覆盖五类场景。首页演示用的是另一批 8 轮合成题。

检测器还能对照 `dataset.xlsx` 与 `draft.json`。只有 Excel 时，可先检查表头、编号、标签和可见的答分点。正式导出需要配套建集稿，其中保存了工具参数、记忆来源、执行分支和完成条件。

## 用 Codex 建集

项目根目录就是一个 Skill。将项目放在 Codex 技能目录下，文件位置应为 `$CODEX_HOME/skills/bumi-eval-dataset/SKILL.md`。未设置 `CODEX_HOME` 时，默认目录是 `~/.codex/skills`。若已有同名安装，先确认要使用的副本。单独使用检测器或命令行时可以跳过安装。

在新会话中调用 `$bumi-eval-dataset`，说明题量单位、考查范围和允许改动的内容。

> $bumi-eval-dataset 帮我设计 20 轮提醒管理题，覆盖目标唯一、同名提醒需要追问和写入超时。保留完整会话，先交 Excel 和核验报告。

> $bumi-eval-dataset 只读检查所附的主表和建集稿。逐轮列出缺少定档依据、工具调用次数可能误判、跨会话题提前透露答案的问题。不要改原题。

在检测器里选中需要协助的题，点「反馈给出题角色」下载修订单。把 `bumi-skill-review.zip` 和修改要求一起交给 Codex。拿到 `bumi-return.zip` 后，回到原页面选择「下载 → 合并修订稿」，核对差异后再确认。详见[修订单与合并流程](references/inspector.md)。

## 命令行批量处理

下文的 `python` 指安装了依赖的解释器。Windows 使用上面的虚拟环境时，可以将它替换为 `.\.venv\Scripts\python.exe`。所有命令从项目根目录执行，每次给 `--out` 指定一个新目录。

```sh
# 从建集稿生成 16 列 Excel、配套底稿和核验报告
python -X utf8 scripts/bumi.py build assets/example.json --out output/example

# 逐轮对照主表与底稿，只读审校
python -X utf8 scripts/bumi.py audit output/example/dataset.xlsx --spec output/example/draft.json --out output/audit

# 按完整会话抽取 4 轮，保留跨会话依赖和编号对照
python -X utf8 scripts/bumi.py sample assets/example.json --turns 4 --out output/sample
```

旧版工作稿升级前请看[检查与迁移](references/validation.md)。有动态读数的题目，要给回复考点绑定真实回执，并明确结果可得性。仅填写本地说明会漏掉必要的取证字段。旧版返包请从当前副本重新下载修订单并用新版脚本处理。

先读 `report.md` 看覆盖情况和问题，程序处理可用 `report.json`。旧表提取、增补、等量修订和保护指定轮次的参数见[命令行与字段说明](references/platform.md)。

### 核验时重点看什么

| 检查项 | 如何判断 |
| --- | --- |
| 难度 | 每轮都要有定档依据。意图理解、上下文与记忆、必要工具请求参与定档。只考回复质量时，即使填了难度也会报错。 |
| 工具 | 正常路径的 1、2、3 次必要请求对应低、中、高。若查到多个候选，只追问就符合题意，应保留这条合法分支。 |
| 记忆 | 跨会话题保留来源与目标的先后关系，检查题面或提醒正文是否泄露答案。题稿需写明持久化和送达前提。 |
| 答分点 | 核对用户原话、参考回复、正负条款、适用维度和证据。工具和标签可自动检查，语义是否准确仍需复核。 |

举例来说，用户问「刚才报的音量是多少」，前文已有数字就可以直接回答。用户说「我刚碰了音量键，再帮我看一下」，才需要本轮的新读数。[常见误判](references/pitfalls.md)里还有写后回查、重复创建和版本冲突的对照。

## 正式导出

正式导出需要 **Git、Node.js 22+ 和另行授权的平台源码副本**。副本的 HEAD 必须与[平台契约](references/platform.md)指定的提交一致。公开仓库不包含该平台源码。缺少这一环境时，仍可保存工作包、Excel 和核验报告。

先修复全部明确错误，补齐待核验材料。需复核的项目逐条核实，确认属于合法分支或误报时写明依据。检测器中进入「平台导出」运行预检，也可用命令行指定本地平台目录。

```sh
python -X utf8 scripts/bumi.py export output/example/dataset.xlsx --spec output/example/draft.json --repo "/path/to/platform" --out output/delivery
```

所有分包通过离线导入和回读检查后，才生成 `output/delivery/正式交付/`。

| 文件 | 用途 |
| --- | --- |
| `platform/*.json` | **只将这些文件导入评测平台。** |
| `manifest.json`、`mapping.json` | 核对文件摘要、原始行号、考点和分包位置。 |
| `dataset.xlsx`、`draft.json` | 保存主表和完整规则，供后续修订。 |
| `report.md`、`report.json` | 供人工阅读或程序核对检查结果。 |

导出过程不会提交线上任务、调用真实 Agent 或执行设备操作。工作包和报告可能包含完整题目与业务资料，请保存在本地，避免将其提交到公开仓库。

## 测试与维护

无需平台源码即可运行难度、业务异常与抽测测试。

```sh
python -B -X utf8 -m unittest evals.test_diagnostics evals.test_sample -v
```

完整测试需要匹配的平台副本。可用环境变量 `BUMI_PLATFORM_REPO` 指定测试路径。浏览器回归另外需要 Microsoft Edge 和 Playwright（`python -m pip install playwright`），`--large-demo` 会临时生成 500 轮合成数据。

```sh
python -B -X utf8 -m unittest discover -s evals -v
python -B -X utf8 evals/browser_flow.py --channel msedge --large-demo
python -B -X utf8 evals/browser_quality.py
python -B -X utf8 scripts/assurance.py
python -B -X utf8 evals/scale_quality.py --out ./local-data/scale-check
```

规模测试对 1,000 轮合成题使用受控模型回执，执行真实离线格式检查。原生五题探测和独立样本验收需要原生会话及额度，详见[双模型作业](references/dual.md)。

[试用与回归测试](evals/trigger-cases.md)只检查题库和编辑流程。修改业务规则时，建议同时加入一条应通过的题和一条应拦截的题。

**设计参考**　[建集与修订](references/dataset-rules.md) · [场景分类](references/scenarios.md) · [定档与条款](references/scoring.md) · [工具与取证](references/tools.md) · [记忆依赖](references/memory.md) · [条件改期示例](assets/reminder-draft.json)
