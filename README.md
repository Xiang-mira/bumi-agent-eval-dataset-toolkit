# 布米 Agent 评测集构建与质检

用 `$bumi-eval-dataset` 把一段建集需求变成多轮评测题。程序先规划整批会话和考点，模型 A 按计划出题，模型 B 独立质检。你会拿到 **Excel 题库、逐轮判据和首审报告**，再决定哪些题需要修改。

[快速开始](#快速开始) · [50 轮示例](#50-轮示例) · [规划规则](#规划规则) · [查看与恢复](#查看与恢复) · [修订与导出](#修订与导出) · [验证与性能](#验证与性能)

> $bumi-eval-dataset 帮我建 50 轮中文评测题，五类场景各 10 轮，记忆只用同一会话里的信息。安排长短会话，覆盖对象消歧、条件授权和证据不足时的判断。先给我原稿和逐轮质检报告。

![从整批规划、直接出题到独立盲审、开卷核验和只读首审交付](docs/workflow.svg)

[放大流程图](docs/workflow.svg) · [Mermaid 源文件](docs/workflow.mmd)

**一轮**对应一条用户输入及其判据。**一个会话**可以有多轮。**一次出题请求**可以处理一个或多个完整会话。你只需说明要考什么、考多少轮、允许使用哪些能力，通常无需手工分组。

## 快速开始

| 你的目标 | 从这里开始 | 是否调用模型 |
| --- | --- | --- |
| 先看看题目会怎样安排 | [预检 50 轮示例](#50-轮示例) | 否 |
| 新建题库并独立质检 | [配置双模型并建集](#配置双模型并建集) | 是 |
| 检查已有 Excel 或 JSON 的结构 | [本地文件工具](#检查已有题库) | 否 |
| 对已有 Excel 做语义审校 | [只读审校指南](references/quality.md#直接审校现有-excel) | 是 |
| 查看进度、耗时或下载原稿 | [查看与恢复](#查看与恢复) | 查看和下载不调用模型 |

本工具检查评测题本身。它不会操作真实设备，也不会给线上 Agent 的回答打分。

### 安装

需要 Git 和 Python 3.11 或更高版本。首次安装时，进入 Codex 的技能目录 `$CODEX_HOME/skills`（默认 `~/.codex/skills`），执行以下命令。已有仓库可直接进入项目根目录。

~~~sh
git clone https://github.com/Xiang-mira/bumi-agent-eval-dataset-toolkit.git bumi-eval-dataset
cd bumi-eval-dataset
~~~

**Windows PowerShell**

~~~powershell
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r scripts/requirements.txt
~~~

**macOS / Linux**

~~~sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r scripts/requirements.txt
~~~

下文命令均在仓库根目录执行。Windows 下请将开头的 `python` 换成 `.\.venv\Scripts\python.exe`。项目数据和模型回执建议保存在仓库外。

## 50 轮示例

### 先看计划

仓库附带 [50 轮配额文件](docs/quotas-50.json)，明确指定了五个场景、11 类二级任务和 10 轮同会话记忆。运行下面的命令即可查看整批安排，无需登录模型或配置项目。

~~~sh
python -B -X utf8 scripts/launch.py check-plan --turns 50 --quotas docs/quotas-50.json --request "考查对象消歧、条件授权和证据不足时的判断，记忆限同一会话。"
~~~

返回 `valid=true`、`model_requests_sent=0` 表示本地规划检查通过。`plan` 列出每轮任务、考点、典型错法和前文依赖，`coverage` 汇总数量与难度。下图来自没有近期历史、单次上限为 10 轮的预检。

![50 轮实际预排，11 个会话按行展示，包含 2 个 8 轮会话和 3 个含记忆的会话](docs/plan-50.svg)

[放大查看每轮任务](docs/plan-50.svg) · [查看配额文件](docs/quotas-50.json)

第 7 个会话的前 5 轮涉及设备和提醒，后 3 轮转入知识问答、实时查询和看图识物。出题时要让这些任务围绕同一件事展开，质检时再核实前文是否真的影响后续判断。

| 检查项 | 这份计划的结果 | 如何理解 |
| --- | --- | --- |
| 会话结构 | 11 个会话，39 个后续轮 | 两个会话各 8 轮，其余为 2～5 轮 |
| 跨场景 | 8 个普通多轮会话中有 5 个跨场景 | 另外 3 个含记忆任务的会话单独统计 |
| 意图理解 | 至少 25 轮 | 知识、陪伴、玩乐各至少 7 轮，办事至少 4 轮 |
| 多维考查 | 非记忆至少 22 / 40 轮，记忆至少 2 / 10 轮 | 同一轮的不同维度要能分别判错 |
| 高难度 | 至少 17 轮，设计参考为 20 轮 | 每个会话按其中最高一轮定档，计划低、中、高分别为 1、2、8 个 |

以上是**出题前的计划**。生成后可在首审包的 `report.json` 中比较 `coverage_plan` 与 `coverage`，核对实际题稿和独立质检结果。

### 配置双模型并建集

在线建集需要已登录的 Codex CLI。先运行 `models` 确认本机可用的型号，再为出题和质检各选一个不同的模型。以下是脚本默认值。

~~~sh
python -B -X utf8 scripts/launch.py models
python -B -X utf8 scripts/launch.py setup --root "~/bumi-data" --project 布米题库 --author gpt-6.2-sol --reviewer gpt-6.3-astra
~~~

**先核对能力范围。** 示例包含看图识物、实时查询等任务。预检只检查计划，不会验证设备可用性或授予权限。若项目不支持某类任务，请先[调整任务范围](#调整任务范围)，用同一份要求和参数重新预检。

配置完成后，可以在 Codex 中使用页首的自然语言示例。要按上面的配额直接建集，执行以下命令。

~~~sh
python -B -X utf8 scripts/launch.py create --turns 50 --quotas docs/quotas-50.json --request "考查对象消歧、条件授权和证据不足时的判断，记忆限同一会话。"
~~~

`create` 会使用原生模型额度，并打开本机检测器。请保留返回的任务编号 `job` 和地址 `url`，方便后续查看、下载或恢复。

<details>
<summary>多项目配置和平台导入</summary>

再次运行 `setup` 会更新当前配置。多个项目应使用不同配置文件，把 `--config 路径` 放在 `setup`、`check-plan`、`create` 等子命令之前。项目的题目历史、经验和权限应分别维护。

需要平台导入包时，在 `setup` 后加 `--repo 评测平台副本路径`。平台对账需要 Node.js 22+、Git 和已授权的平台副本。详见[配置说明](references/dual.md#本机条件)与[平台契约](references/platform.md)。

</details>

## 规划规则

### 调整任务范围

自动整批规划适用于 **至少 10 轮、至少 3 个有题的一级场景**，且场景精确配额或完整二级任务配额能覆盖全部轮次。显式 `--plan` 优先。专项建集和未给齐场景数量的任务沿用各自的调度方式。

- **只指定任务范围**时，用 `--task-pool` 列出本次要考的二级任务。程序先保证每类至少一轮，再分配余量。
- **指定准确数量**时，用 `--quotas`。只写一级场景不会自动覆盖全部 11 类二级任务。命令行里的自然语言比例也不会自动变成数量检查。
- **指定会话长度或来源关系**时，可用 `--plan` 传入完整计划。`--task-pool` 不能和 `--plan` 或已有的 `quotas.tasks` 同用。

例如，项目只开放知识问答、日常交流、语言娱乐、设备管理、提醒管理和记忆检索时，可以直接预检这六类任务。

~~~sh
python -B -X utf8 scripts/launch.py check-plan --turns 50 --task-pool 知识问答 日常交流 语言娱乐 设备管理 提醒管理 记忆检索 --request "仅使用同会话记忆。"
~~~

任务范围和操作授权分别核对。工具清单、身份、时区和跨会话记忆条件要由项目明确提供，写入操作还要核实当轮授权。详见[场景分类](references/scenarios.md)、[工具证据](references/tools.md)和[记忆来源](references/memory.md)。

### 怎样判断多轮题是否有效

**删掉前文后，正确的对象、动作或答案会不会改变？**

| 后续原话 | 删除前文后的影响 | 如何处理 |
| --- | --- | --- |
| “那段开场先别念。帮我查一下现在的电量。” | 查电量仍能独立完成 | 可作为自然转场，单独统计 |
| “按刚才说的时长，提醒我做那件事。” | 缺少时长和提醒事项，需要澄清 | 核验真实前文依赖 |
| “周日午饭那杯，还按平时的温度吗？” | 需要判断长期偏好和临时例外何时生效 | 核验事实来源和有效范围 |

远距离承接要回看至少三轮前的条件，最近两轮不能已把必要信息重新给齐。考点和典型错法也要有区别。仅换道具、姓名或重复改口，仍可能在质检时被标记。

<details>
<summary>维度、难度与历史去重</summary>

- **维度**　意图理解、上下文与记忆、工具决策、回复质量允许重叠。默认按场景轮数四舍五入，知识、陪伴、玩乐的意图下限各按 70% 规划，办事按 40%。非记忆多维下限按 55% 规划，记忆任务达到 4 轮时另按约 20% 安排多维考查。具体区间见 `mix.scenes`。
- **难度**　默认高难轮下限按总轮数的 33% 四舍五入，设计参考约 40%。会话最高档见 `mix.peaks`。显式维度或难度配额优先，不能为达比例虚增工具调用或重复扣分。
- **历史**　程序只在同项目、同用途下抽取最近最多 3 份符合条件的新建首审包，合计最多 150 轮。历史信号只用于选材和核对重复，盲审看不到这些信号。完全重合的原题默认转人工核对。明确要求复用上一批时，更早批次的独有题目仍需人工核对。局部复用和疑问句不视为整批授权。抽样外的同义重复仍需检查。

详见[整批会话和考点规划](references/dual.md#综合建集的会话和考点规划)与[难度判定](references/scoring.md)。

</details>

<details>
<summary>直接出题、并发与盲审顺序</summary>

- `--turns` 是整批轮数。`--limit` 默认 10，范围 1～32。整批能放进一个请求时，A 一次提交考点说明和题稿。超出容量时按完整会话派发，跨会话记忆和来源放在同一请求中。
- `--workers` 是出题、重交和质检共享的并发上限，默认 8，范围 1～8。相同输入、容量和历史快照下，调整并发不改变自动综合计划。可用 `--adaptive` 动态调整实际并发。
- 程序发现交稿错误时，优先局部重交。每个出题请求最多提交 3 次，重复相同错稿会提前停止。其他会话可继续，缺稿时整批不交付。
- B 先按原话、可见历史和授权事实独立判断，不看参考回复和评分判据。同一会话或有来源关系的轮次分开盲审。全部盲审结论封存后，B 再对照原稿、证据和判据开卷核验。

详见[并行出题和质检](references/dual.md#并行出题和质检)与[固定字段组装](references/dual.md#新稿字段组装)。

</details>

## 查看与恢复

把下文的 `任务编号` 换成 `create` 返回的 `job` 或 `list` 中的完整 ID。下列命令只读访问项目库，不会启动新一轮出题。

~~~sh
python -B -X utf8 scripts/launch.py list
python -B -X utf8 scripts/launch.py view 任务编号
python -B -X utf8 scripts/launch.py profile 任务编号 --requests
python -B -X utf8 scripts/launch.py report 任务编号 --out output/首审.zip
~~~

`view` 打开只读检测器。`profile` 显示进度、模型请求与耗时。`report` 下载已生成的首审包，请指定尚不存在的 ZIP 文件路径。

| 状态 | 当前进度 | 下一步 |
| --- | --- | --- |
| `reviewed` | 质检完成，仍有待办 | 先下载原稿，检查需要修订或裁决的题目 |
| `passed` | 当前稿通过质检 | 核对生产批次和正式导出条件 |
| `preview` | 修订预览已生成 | 对照差异，确认后应用并复检 |
| `paused` | 技术中断，已保存进度 | 排除原因后用 `resume` 恢复原任务 |
| `author_rejected` | 出题或合并校验未通过 | 查看退回记录和已保存原稿，处理原因后重新建批 |

<details>
<summary>恢复作业或关闭本机服务</summary>

`resume` 只自动继续 `pending`、`repair`、`paused` 状态的任务。它不会重启已退回的出题请求或自动修订已完成的首审。恢复时沿用已冻结的配置、历史快照和计时起点，并重新核对回执。

~~~sh
python -B -X utf8 scripts/launch.py resume 任务编号
~~~

关闭标签页不会停止服务。关闭只读服务用 `python -B -X utf8 scripts/launch.py stop 任务编号 --view`，去掉 `--view` 可在运行服务空闲后关闭它。旧批次恢复需匹配对应版本，见[恢复与回执复用](references/dual.md#复用恢复和交付)。

</details>

## 修订与导出

默认流程在**原稿与逐轮报告可下载**时结束。即使仍有待办，也可以先查看首审包。先读 `report.md`，再用 `report.json` 追溯每个题号的依据、反例与建议。

| 下载项 | 可用条件 | 包含内容 |
| --- | --- | --- |
| 只读首审包 | 默认新建流程完成首次完整质检 | `dataset.xlsx`、`dataset.json`、`draft.json`、`report.md`、`report.json` |
| 正式评测集 | 原生双模型生产批次整批通过，当前稿、规则、版本和回执一致 | 当前版本的 16 列 Excel 主表、逐格一致的 JSON、底稿和报告 |
| 平台导入包 | 符合正式导出条件，另通过平台离线导入与对账 | 导入文件、映射和清单。仅将 `platform/` 下的 JSON 导入平台 |

在检测器的「问题核验」里查看原话、判据和反例，在「修订记录」中对照差异。确认改稿后，程序复验整批结构和覆盖，重新核查受影响的会话、来源和未决问题。首审原稿保持不变。满足条件后，由用户在「导出」页正式导出。

<details>
<summary>查看检测器截图</summary>

以下为离线演示数据，与上面的 50 轮预检示例分开。

**覆盖分析** · 查看场景、难度、工具和记忆来源。

![检测器的场景和难度分布页](docs/coverage.png)

**问题核验** · 逐题对照出题依据、质检依据和人工裁决项。

![检测器的条件授权审核示例](docs/adjudication.png)

[出题退回记录](docs/rejected.png) · [本地文件工具](docs/inspector.png) · [操作指南](references/inspector.md)

</details>

<details>
<summary>用命令行请求修订</summary>

在 `reviewed` 状态下，从 `profile` 读取当前 `version` 和顶层 `eligible` 题号。把下面的版本号和题号换成实际值，任选一个命令。

~~~sh
python -B -X utf8 scripts/launch.py revise 任务编号 --revision 12 --keys Session-001/T01 Session-001/T02
python -B -X utf8 scripts/launch.py revise 任务编号 --revision 12 --all
~~~

`--all` 只覆盖当前可修题。仅考点说明有误时，每题最多重建一次说明，由 B 独立复核。需要用户裁决的争议会保留。

如在 `create` 时显式启用 `--auto-repair`，程序会自动准备修订预览，应用仍需确认。此兼容模式不生成默认的独立首审包。详见[按需修订](references/dual.md#首审与按需修订)。

</details>

### 检查已有题库

Windows 可双击「启动检测器.cmd」，或在项目根目录运行以下命令。

~~~sh
python -B -X utf8 scripts/inspector.py
~~~

本地文件工具可导入 Excel、JSON 或工作包，在独立副本中检查结构、编号、来源和配额。首审工作簿和带 `quality_pending` 标识的底稿保留只读状态。已有题库若要逐题做语义审校，请使用[只读审校流程](references/quality.md#直接审校现有-excel)。

## 验证与性能

**50 轮的首审计时目标是 10 分钟以内。新版整批规划尚无在线计时结果。** 从创建批次开始计时，到首审包通过完整性检查、可下载为止。排队、重交和暂停恢复均计入，按需修订、人工裁决和正式导出另计。计时目标不会触发自动终止。

2026 年 12 月 17 日的离线验证覆盖以下范围。

| 验证对象 | 结果 |
| --- | --- |
| 整批规划 | 177 组预检在 1、4、8 路并发下分别执行，同一输入的内容计划一致 |
| 边界条件 | 560 组不同轮数、记忆配额、难度和请求容量组合通过检查 |
| 程序与检测器 | 559 项离线测试、4 套 Edge 浏览器测试通过 |
| 500 轮模拟流程 | 使用预设模型响应，在开卷核验时模拟中断并恢复。500 轮均完成盲审封存和开卷核验，待办拦截与平台离线导入检查通过 |

这些检查验证规划、程序行为和交付链路。真实题目的多样性、语义漏检和误报仍需[独立质量验收](references/assurance.md#独立验收)。[50 轮性能对照](references/dual.md#50-轮性能对照)沿用 7 个固定请求单元，方便比较相同输入的耗时。日常综合建集按实际会话与来源安排请求。

<details>
<summary>复跑离线测试</summary>

在仓库根目录执行。部分用例需要本地评测平台副本，浏览器测试还需要 Playwright 和 Microsoft Edge。

~~~sh
python -B -X utf8 -m unittest discover -s evals -p "test_*.py" -v
python -m pip install playwright
python -B -X utf8 evals/browser_workspace.py --channel msedge
python -B -X utf8 evals/browser_quality.py
python -B -X utf8 evals/browser_batch.py --channel msedge
python -B -X utf8 evals/browser_flow.py --channel msedge --large-demo
~~~

</details>

[Skill 指令](SKILL.md) · [双模型作业](references/dual.md) · [建集规则](references/dataset-rules.md) · [检测器指南](references/inspector.md) · [逐轮验收](references/validation.md) · [平台导入](references/platform.md) · [Excel 模板](assets/template.xlsx)
