# 布米 Agent 评测集构建与质检

用 `$bumi-eval-dataset` 从一句建集需求生成多轮评测题。模型 A 设计考点并出题，模型 B 独立质检。你可以在本机检测器里逐题查看原话、参考回复、评分判据和修改建议。

> $bumi-eval-dataset 帮我构建 50 轮评测集，五类场景各 10 轮，覆盖用户改口、条件授权和同一会话内的记忆。先给我原稿和逐轮质检报告。

**一次提交，默认交付只读首审包。** 程序自动分组，出题和盲审共享最多 8 路并发。有待办时，你可以先下载完整报告，再决定修订哪些题。正式导出需要整批通过。

[快速开始](#快速开始) · [建立 50 轮评测集](#建立-50-轮评测集) · [查看与恢复](#查看与恢复) · [工作原理](#工作原理) · [检测器](#检测器) · [修订与复检](#修订与复检) · [交付文件](#交付文件) · [测试与性能](#测试与性能)

一轮是一条可单独评分的用户输入及其判据。一个会话可以包含多轮。Skill 检查评测题本身，不操作真实设备，也不为线上回答打分。

## 快速开始

| 你想做什么 | 从哪里开始 | 是否调用模型 |
| --- | --- | --- |
| 看示例，检查已有 Excel、JSON 或工作包 | [本地文件工具](#先看本地示例) | 否 |
| 查看 50 轮怎么分组、配额能否满足 | [预检计划](#建立-50-轮评测集) | 否 |
| 新建题库并完成独立质检 | [配置双模型项目](#配置双模型项目)后运行 `create` | 是 |
| 看历史批次、查耗时、下载首审包 | [查看与恢复](#查看与恢复)中的只读命令 | 否 |
| 继续中断的作业，或为选定题目准备修订稿 | `resume` 或 [`revise`](#修订与复检) | 视待处理步骤而定 |

### 安装

准备 Git 和 Python 3.11 或更高版本。首次安装时，在 `$CODEX_HOME/skills` 下执行克隆命令。未设置 `CODEX_HOME` 时使用 `~/.codex/skills`。已有安装可直接进入 Skill 根目录，升级前请保留旧版程序和项目数据。

~~~sh
git clone https://github.com/Xiang-mira/bumi-agent-eval-dataset-toolkit.git bumi-eval-dataset
cd bumi-eval-dataset
~~~

**Windows PowerShell**

~~~powershell
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r scripts/requirements.txt
~~~

**macOS 或 Linux**

~~~sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r scripts/requirements.txt
~~~

下文均在 Skill 根目录执行。请用安装依赖的解释器运行命令。Windows 下可将开头的 `python` 替换为 `.\.venv\Scripts\python.exe`。

### 先看本地示例

Windows 可双击「启动检测器.cmd」，也可以运行以下命令。

~~~sh
python -B -X utf8 scripts/inspector.py
~~~

浏览器会打开本机检测器。用内置样例试试筛选、修订预览和撤销，或导入自己的文件做静态检查。演示样例不能正式导出。关闭服务前先下载需要保留的工作包，按 `Ctrl+C` 停服。

### 配置双模型项目

在线建集需要已登录的 Codex CLI。先用 `models` 查询本机可用型号，再为 A 和 B 选择两个不同的型号。示例使用脚本默认值，若本机清单不同，请替换为可用型号。

~~~sh
python -B -X utf8 scripts/launch.py models
python -B -X utf8 scripts/launch.py setup --root "~/bumi-data" --project 布米题库 --author gpt-6.2-sol --reviewer gpt-6.3-astra
~~~

再次运行 `setup` 会更新同一份配置。多个项目请各用一份配置文件，在每条命令的子命令前加 `--config 路径`。需要平台导入包时，在 `setup` 命令末尾加 `--repo 评测平台副本路径`。项目数据库、题稿和模型回执请保存在仓库外。详见[项目配置](references/dual.md#本机条件)。

## 建立 50 轮评测集

在 Codex 中，配置完成后直接发送页首的建集需求即可。使用命令行时，按下面三步操作。**只想查看分组时，完成前两步即可，无需配置模型。**

### 1. 写明五类场景的配额

将以下内容以 UTF-8 保存为当前目录下的 `quotas.json`。命令行用 `--quotas` 强制核对数量，`--request` 描述要考查的能力。只写自然语言比例不会自动生成配额检查。

~~~json
{
  "scenes": {
    "知识与学习": 10,
    "闲聊与陪伴": 10,
    "玩乐与互动": 10,
    "行动与办事": 10,
    "个性化记忆": 10
  }
}
~~~

### 2. 在本地预检

~~~sh
python -B -X utf8 scripts/launch.py check-plan --turns 50 --workers 8 --limit 10 --quotas quotas.json --request "五类场景各 10 轮，覆盖用户改口、条件授权和同一会话内的记忆。"
~~~

返回 `valid=true`、`model_requests_sent=0` 时，查看 `plan` 里的各组轮数和配额。默认设置下，这份示例分为 **8 组，分别为 7、7、6、6、6、6、6、6 轮**。最后两组各安排 1 轮闲聊提供事实、5 轮考查记忆。来源轮计入自身场景，全批仍为 50 轮。

### 3. 使用相同参数建集

~~~sh
python -B -X utf8 scripts/launch.py create --turns 50 --workers 8 --limit 10 --quotas quotas.json --request "五类场景各 10 轮，覆盖用户改口、条件授权和同一会话内的记忆。"
~~~

`create` 会联网并使用原生模型额度。保存返回的 `job` 和 `url`，浏览器会打开本批检测器。模型不可用时保留进度，不会自动切换到外部 API。

<details>
<summary>调整分组、授权和并发</summary>

- `--turns` 指总轮数。`--limit` 控制自动分组和每次盲审请求的轮数上限，默认 10。总轮数不超过上限时，自动计划保留单组。
- `--workers` 取 1～8，表示出题、重交和质检共用的请求上限。实际并发取决于就绪任务和限流情况。`--adaptive` 从不超过 3 路开始逐步升档。
- `--quotas` 指定整批约束。需要固定组别时加 `--plan`，显式计划优先，每组 1～32 轮。同一会话及其来源依赖应放在同组。为满足记忆来源要求，自动计划可调整组数和大小。
- 已确认的身份、时区和记忆设置可以统一声明。整批工具清单用 `batch.tools` 或计划组的 `tools` 数组表示。引用的示例不授予权限，每轮操作还须核对当轮授权。

详见[分组与配额示例](references/dual.md#需要精确配额时)、[并发与提示词设置](references/dual.md#并发与提示词设置)和 [Windows 原生传输](references/dual.md#windows-原生传输)。

</details>

## 查看与恢复

把 `任务编号` 换成 `create` 返回的 `job` 或 `list` 中的完整 ID。以下命令只读访问项目库，不调用模型。`report` 会把已保存的首审包写到一个新的 ZIP 路径。

~~~sh
python -B -X utf8 scripts/launch.py list
python -B -X utf8 scripts/launch.py view 任务编号
python -B -X utf8 scripts/launch.py profile 任务编号 --requests
python -B -X utf8 scripts/launch.py report 任务编号 --out output/首审.zip
~~~

| 当前状态 | 含义 | 下一步 |
| --- | --- | --- |
| `reviewed` | 首审完成，仍有待办 | 下载首审包，查看可修订题号和人工裁决项 |
| `passed` | 当前稿已通过质检 | 核对[正式导出条件](#交付文件) |
| `paused` | 技术中断，已保存进度 | 查看错误和回执，排除原因后用 `resume` 继续原任务 |
| `author_rejected` | 出题或合并校验未通过 | 核对退回原因和已保存原稿，修正要求后新建批次。`resume` 不会重启已退回的组 |
| `preview` | 已有修订预览 | 核对差异和关联影响，确认后应用并复检 |

**查看历史批次用 `view`，继续处理原批次用 `resume`。** `resume` 只会自动继续 `pending`、`repair` 或 `paused` 的任务。恢复时核对程序版本和已登记回执，沿用原计时起点。已完成首审的批次不会自动开始修订。旧版归档不匹配时仍可只读查看。[了解版本恢复与回执复用](references/dual.md#复用恢复和交付)。

~~~sh
python -B -X utf8 scripts/launch.py resume 任务编号
~~~

关闭标签页不会停服。要关只读服务，用 `python -B -X utf8 scripts/launch.py stop 任务编号 --view`。去掉 `--view` 可在运行服务空闲后将其关闭。

## 工作原理

**哪组先通过校验，哪组就先进入盲审队列。** 各组从一开始即可并行出题，完成顺序不影响最终题号。整批盲审封存后，才开始开卷核验。

![统一规划、各组并行出题与独立盲审、整批开卷核验、首审交付及按需修订](docs/workflow.svg)

[打开矢量图](docs/workflow.svg) · [查看 Mermaid 源文件](docs/workflow.mmd)

| 阶段 | 谁来做 | 核对什么 |
| --- | --- | --- |
| 规划与出题 | 程序和模型 A | 程序分配配额并核对共享条件。A 每组一次提交考点与题稿 |
| 组装与校验 | 本地程序 | 补齐固定字段，检查任务、来源、工具参数和完成条件，不占模型名额 |
| 独立盲审 | 模型 B | 只依据用户原话、可见历史、授权事实和可用工具判断合理行为，不看参考答案和判据 |
| 合并与封存 | 本地程序 | 按计划重编号，逐轮核对原稿、来源、盲审输入和回执。匹配的结论直接复用 |
| 开卷核验 | 模型 B | 对照考点、参考回复、证据和判据，找出漏判、误判和重复扣分 |

**为什么能跨组盲审？** 假设两组各有一段 6 轮的对话。为避免后文泄露答案，同一段对话的 6 轮必须分开发送。如果两组共享条件一致且互不依赖，程序可以从每段对话各取一轮，一次审两轮。每轮通过独立标识对应到自己的结论和原始回执。

<details>
<summary>盲审何时发送，异常如何处理</summary>

- 首个盲审请求有名额即发。出题期间，后续请求满额即发。未满时，新组首次送审最多主动等 2 秒，后续零散轮次从该组上次送审起最多等 15 秒。入队满 30 秒或全批出题和校验结束后，不再主动等待合并。等待并发名额的时间另计。
- 同一会话或通过来源相连的轮次分开送审。若额外可见事实依赖全局题号，先合并映射，再交给 B。
- 某组交稿未通过校验时，只退回该组。设计已锁定且能定位问题时，优先局部重交。每组最多提交 3 次，重复相同错稿会提前停止该组，其他组继续。
- 跨组盲审返回格式无效时，按出题组拆开，各重送一次。网络中断则保存原请求成员和顺序，恢复时核对已有回执。

详见[并行出题和质检](references/dual.md#并行出题和质检)、[固定字段组装](references/dual.md#新稿字段组装)和[设备读数首稿检查](references/validation.md#设备读数首稿回归)。

</details>

## 检测器

在「问题核验」查看每轮的用户原话、判据、证据和反例。用「题库浏览」按会话定位题目，用「覆盖分析」核对场景、难度、工具与记忆来源。「修订记录」保留版本差异和计时，「导出」显示每个下载项是否可用。

![在问题核验中对照题目、判据和修改差异](docs/adjudication.png)

**进度怎么读？** 题稿保存、盲审完成和开卷核验是三个阶段。检测器显示的已盲审轮数包含尚未整组完成的有效回执，`profile` 的 `blind_group_turns` 只累计已完成整组的轮次。合并前请按真实组号和组内题号核对，临时编号可能变化。

<details>
<summary>查看覆盖分析、分组退回和本地文件工具截图</summary>

![按场景和难度查看覆盖情况](docs/coverage.png)

![查看已保存轮数、分组进度和退回原因](docs/rejected.png)

![检查已有工作表的字段与规则](docs/inspector.png)

截图均来自离线样例或模拟回执。「表达肤感」只提示重复原话、过长回复和工具英文名，供抽查使用。

</details>

右上角的「本地文件工具」在独立工作副本上操作，不会把修改写回模型批次。[检测器操作指南](references/inspector.md)提供导入、修订和导出步骤。

## 修订与复检

默认流程在首审包可下载时停止。打开报告查看待办，或在「问题核验」里选择需要修订的题。**题稿修改先预览，确认后才应用。**

- 同一会话及实际来源相连的可修题一起处理。复检时重新核对整批结构和覆盖，受影响的会话、关联题及未决问题重新开卷。盲审材料变化时重做盲审。
- 仅考点说明有误时，每题最多重建一次说明，由 B 独立复核本题和关联轮次，保留原设计与题稿。
- 授权不明、材料不足或仍有争议时，保留原稿与待办，交由用户裁决。

<details>
<summary>用命令行申请修订</summary>

在 `reviewed` 状态下运行 `profile`，读取顶层的 `version` 和 `eligible` 题号列表。`performance.eligible` 是首审时的数量。将以下版本号和题号换成实际值，按需选择一条命令。

~~~sh
python -B -X utf8 scripts/launch.py revise 任务编号 --revision 12 --keys Session-001/T01 Session-001/T02
python -B -X utf8 scripts/launch.py revise 任务编号 --revision 12 --all
~~~

`--all` 仅覆盖当前可修题。若在 `create` 时使用 `--auto-repair`，会进入自动准备修订预览的兼容流程，不生成默认的独立首审包，应用改稿仍需确认。详见[首审与按需修订](references/dual.md#首审与按需修订)。

</details>

## 交付文件

| 下载项 | 可用条件 | 主要内容 |
| --- | --- | --- |
| 首审包 | 默认流程首次质检完成，有待办也可下载 | 只读原稿、16 列主表、逐题报告和修改建议 |
| 正式评测集 | 原生双模型生产批次整批通过，当前版本、规则和回执一致 | 当前稿的 `dataset.xlsx`、`dataset.json`、`draft.json` 和报告 |
| 平台导入包 | 满足正式导出条件，并通过平台离线导入与对账 | 平台文件、映射和清单。仅将 `platform/` 下的 JSON 导入平台 |

**首审包建议完整保留。** 先读 `report.md`，再用 `report.json` 逐轮追溯。另附 `dataset.xlsx`、`dataset.json` 和带 `quality_pending` 的 `draft.json`。后续修订不会覆盖这份原稿。检测器把带标识的首审工作簿作为只读文件打开。单独的二维 JSON 无法证明来源或质检状态。

程序逐题核对冻结考点、原始回执、盲审封存和开卷结论。即使两道题原话相同，也不能交换结论。平台包另需 Node.js 22+、Git 和已授权的平台副本，基线版本为 `51139b762f7cd19f1b44718f0231adee39690bcb`。详见[平台契约与离线导出](references/platform.md)。

## 测试与性能

**50 轮在线验收上限为 10 分钟，优化目标为 5～8 分钟。新版尚未在线计时。** 从建批开始计时，到首审原稿和逐轮报告通过完整性核验并可下载为止。排队、重交、暂停恢复均计入。后续修订、人工裁决和正式导出另计。

### 为什么示例是 8 组，验收是 7 组？

日常建集按可用并发和约束自动分组。为便于跨版本比较，[性能验收](references/dual.md#50-轮性能对照)固定使用历史 7 组计划，每组依次为 5、5、10、8、10、6、6 轮，仍共享 8 路并发。

下表使用同一份历史 50 轮题稿。逐组分别送审需要 21 次请求。跨组合并后的请求数取决于各组何时就绪。

| 离线条件 | 盲审请求数 |
| --- | ---: |
| 全部同时就绪，模拟调度 | 6 |
| 第 7 组先交稿，其余组随后就绪，完整流程回放 | **7** |
| 按历史首次出题耗时错峰，模拟调度 | 9 |
| 计入历史两组重交耗时，模拟调度 | 11 |
| 各组交稿相隔 40 秒，模拟调度 | 21 |

完整回放中，50 轮盲审结论全部复用，50 轮均完成开卷核验。这次回放的盲审请求数从 21 次降到 7 次，减少了 **66.7%**。实际耗时还取决于排队、首字等待和生成速度。

用 `profile 任务编号 --requests` 查看[请求明细](references/dual.md#耗时和回执统计)。`blind_batch_sizes` 列出每次成功盲审的轮数，`cross_group_blind_requests` 统计成功的跨组盲审请求，`performance.first_pass` 记录首审调用数和耗时。

### 离线验证

2026 年 12 月 17 日，457 项自动化测试、7 组规则错误注入对照、4 套 Edge 浏览器测试和 240 组合成调度测试通过。1,000 轮合成题稿完成了中断恢复、离线平台导入和导出回读。详见[调度与回执检查](references/validation.md#调度与回执检查)。模型回复由测试程序模拟，语义检出率与误报率另做[独立质量验收](references/assurance.md#独立验收)。

<details>
<summary>运行离线测试与本地文件对账</summary>

规模测试及部分回归用例需要本地评测平台副本。浏览器测试需要 Playwright 和 Microsoft Edge。文件命令使用尚不存在的输出目录。

~~~sh
python -B -X utf8 scripts/assurance.py
python -B -X utf8 -m unittest discover -s evals -p "test_*.py" -v
python -m pip install playwright
python -B -X utf8 evals/browser_workspace.py --channel msedge
python -B -X utf8 evals/browser_quality.py
python -B -X utf8 evals/browser_batch.py --channel msedge
python -B -X utf8 evals/browser_flow.py --channel msedge --large-demo
python -B -X utf8 evals/scale_quality.py --out output/scale-check
~~~

以下两条命令可以单独运行，从七轮示例生成主表，再与底稿逐轮对账。

~~~sh
python -B -X utf8 scripts/bumi.py build assets/example.json --out output/example
python -B -X utf8 scripts/bumi.py audit output/example/dataset.json --spec output/example/draft.json --out output/audit
~~~

</details>

[Skill 指令](SKILL.md) · [双模型作业](references/dual.md) · [建集与修订规则](references/dataset-rules.md) · [场景分类](references/scenarios.md) · [定档与评分](references/scoring.md) · [工具与证据](references/tools.md) · [记忆来源](references/memory.md) · [已有 Excel 审校](references/quality.md#直接审校现有-excel) · [逐轮验收](references/validation.md) · [Excel 模板](assets/template.xlsx)
