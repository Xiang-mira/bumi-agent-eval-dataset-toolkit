# 布米 Agent 评测集构建与质检

`bumi-eval-dataset` 是面向布米 Agent 的评测集构建与质检工具，以 Codex Skill 形式提供。它支持新建、增补、修订和只读审校单轮与多轮对话评测集，提供逐轮评分判据、参考回复及独立质检报告。

[评测设计](#评测设计) · [工作流程](#工作流程) · [安装与配置](#安装与配置) · [使用方法](#使用方法) · [交付与验收](#交付与验收) · [参考文档](#参考文档)

本工具仅处理评测数据，不操作真实设备。Agent 的运行与回答评分由外部评测系统负责。

## 评测设计

评测集以**会话**组织上下文，以**轮次**记录用户输入和评分判据。一个会话可包含多轮交互。每轮对应一个主要任务，可同时考查多个维度。每个维度均须具备独立的评分依据。

| 要素 | 设计要求 |
| --- | --- |
| 场景 | 在知识与学习、闲聊与陪伴、玩乐与互动、行动与办事、个性化记忆五类场景中，选取符合项目范围的任务。 |
| 维度 | 根据任务目标选定考查维度，包括意图理解、上下文与记忆、工具决策和回复质量。 |
| 难度 | 依据每轮主要考查的能力确定难度。会话难度取各轮中的最高等级。 |
| 判据 | 明确正确行为、可接受的替代方案和错误情形，规定判定所需的对话记录、工具调用或执行结果。 |

多轮题须区分自然话题转换与实际的上下文依赖。对于依赖前文的任务，质检时应核实移除相关信息后，目标对象、应执行的操作或正确答案是否发生变化。

## 工作流程

综合建集先统一规划整批内容，再按完整会话安排出题。程序负责校验题稿结构、任务覆盖、信息来源和工具权限。出题与质检由两个不同的模型在独立会话中完成。

![从整批规划、出题与程序校验，到独立质检、首审交付及正式导出的工作流程](docs/workflow.svg)

- **独立盲审**　质检模型依据用户原话、可见历史和授权信息逐轮判断应采取的行动。盲审期间，参考回复和评分判据对质检模型不可见。
- **开卷核验**　全部盲审结论封存后，质检模型再对照题稿、参考回复和评分判据，核实证据是否充分，并检查是否存在误判合理答案、放过错误行为或重复扣分的情形。

## 安装与配置

### 安装依赖

- **基础环境**　Python 3.11 或更高版本。使用下方命令克隆仓库需安装 Git。
- **模型服务**　生成题目或进行语义审校需安装并登录 Codex CLI。仅检查本地文件时可跳过模型配置。
- **平台集成**　如需验证平台导入包，另需 Node.js 22 或更高版本、Git 和与目标版本匹配的评测平台仓库副本。

在 Codex 的技能目录 `$CODEX_HOME/skills`（默认为 `~/.codex/skills`）中执行以下命令。

~~~sh
git clone https://github.com/Xiang-mira/bumi-agent-eval-dataset-toolkit.git bumi-eval-dataset
cd bumi-eval-dataset
~~~

**Windows PowerShell**

~~~powershell
py -3 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r scripts/requirements.txt
~~~

**macOS / Linux**

~~~sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r scripts/requirements.txt
~~~

### 配置项目

以下命令均在仓库根目录执行。激活虚拟环境后，先查询当前可用的模型标识。

~~~sh
python -B -X utf8 scripts/launch.py models
~~~

为出题和质检分别选择不同的模型。将下列命令中的项目名称和模型标识替换为实际值。

~~~sh
python -B -X utf8 scripts/launch.py setup --root "~/bumi-data" --project "项目名称" --author "出题模型标识" --reviewer "质检模型标识"
~~~

建议将题库、质检记录和模型回执保存在仓库之外。管理多个项目时，在子命令前使用 `--config 配置文件路径` 指定各自的配置文件。再次执行 `setup` 会更新所选配置。

## 使用方法

### 新建评测集

在 Codex 中调用 `$bumi-eval-dataset`，提供评测目标、总轮数、任务范围和授权条件。对会话长度、难度分布或记忆来源有明确要求时，应在需求中一并说明。

> 请使用 `$bumi-eval-dataset`，依据所附评测方案和产品能力清单构建评测集。按方案规定的轮数和任务范围出题，完成独立质检并提交首审原稿与逐轮报告。

<details>
<summary>命令行预检与创建</summary>

`--turns` 按用户输入的轮数计量，一个会话可包含多轮。将 `总轮数` 替换为正整数，将 `建集要求` 替换为实际需求。

~~~sh
python -B -X utf8 scripts/launch.py check-plan --turns 总轮数 --request "建集要求"
python -B -X utf8 scripts/launch.py create --turns 总轮数 --request "建集要求"
~~~

`check-plan` 在本地检查计划，不调用模型。`create` 启动出题和独立质检，返回任务编号 `job` 与本机检测器地址 `url`。如需严格控制各类题量，预检和创建时应通过 `--quotas` 传入同一份[配额文件](references/dual.md#需要精确配额时)。工具可用范围与当轮操作授权须分别核实。

</details>

### 处理已有题库

- **本地检查**　运行 `python -B -X utf8 scripts/inspector.py`，在检测器中导入 Excel、JSON 或工作包，核对结构、编号、来源与覆盖情况。此操作不调用模型。
- **只读审校**　按[已有题库审校指南](references/quality.md#直接审校现有-excel)对原题、判据和证据进行逐轮语义核验，保留原文件。
- **增补与修订**　按[建集与修订规范](references/dataset-rules.md)明确可变更的题目、字段及保护范围。涉及工具参数、条件分支或证据来源的修改需以完整底稿为依据。

### 管理任务

以下命令均以 `python -B -X utf8 scripts/launch.py` 开头。将 `任务编号` 替换为创建任务时返回的 `job`。

| 子命令 | 用途 |
| --- | --- |
| `list` | 查询已保存的任务及其状态 |
| `view 任务编号` | 以只读方式打开检测器，查看题稿、覆盖情况和质检结果 |
| `profile 任务编号` | 查询任务进度、版本和耗时 |
| `report 任务编号 --out 首审.zip` | 将已生成的首审包保存至未占用的 ZIP 文件路径 |
| `resume 任务编号` | 恢复可继续执行的任务，后续步骤可能调用模型 |

## 交付与验收

### 首审交付

首次完整质检结束后，默认生成**只读首审包**。即使仍有待处理问题，用户也可下载原稿和报告，查看逐轮依据、修订建议与待裁决事项。

| 交付文件 | 内容与用途 |
| --- | --- |
| `dataset.xlsx`、`dataset.json` | 内容逐格一致的评测主表，用于查阅题目与评分判据 |
| `draft.json` | 结构化底稿，保存会话关系、工具参数、条件分支和证据要求 |
| `report.md`、`report.json` | 首审摘要与逐轮质检记录，用于追溯问题依据及处理建议 |

### 修订与正式导出

用户可按需生成[修订预览](references/dual.md#首审与按需修订)，核对差异后确认是否应用。改稿后，程序保留首审原稿，重新检查整批结构与覆盖情况，并复核受影响的会话及关联题目。

- **正式评测集**　仅限由两个原生模型完成出题与质检的生产批次。整批通过质检且当前题稿、规则版本与审核回执一致后，用户可在检测器的「导出」页生成正式评测集。
- **平台导入包**　在满足正式导出条件的基础上，还须通过离线导入和数据核对。导入时仅使用 `platform/` 目录下的 JSON 文件。

## 参考文档

- **评测规范**　[场景与任务](references/scenarios.md) · [难度与评分判据](references/scoring.md) · [工具调用](references/tools.md) · [记忆与信息来源](references/memory.md)
- **操作指南**　[Skill 使用说明](SKILL.md) · [双模型作业](references/dual.md) · [检测器](references/inspector.md) · [平台导入](references/platform.md) · [Excel 模板](assets/template.xlsx)
- **质量管理**　[逐轮验收](references/validation.md) · [独立验收](references/assurance.md#独立验收) · [修订与裁决](references/dual.md#确认修订与人工裁决)
