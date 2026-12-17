# 布米 Agent 评测集构建与质检

用 `$bumi-eval-dataset` 生成多轮对话评测题，核对题面、参考回复和评分判据，并在本机检测器里审阅、修订和导出。也可以直接打开已有的 Excel、JSON 或工作包，先做本地检查。

[快速开始](#快速开始) · [检测器](#检测器) · [工作原理](#工作原理) · [修订与复检](#修订与复检) · [交付文件](#交付文件) · [测试与性能](#测试与性能) · [Skill 指令](SKILL.md)

> $bumi-eval-dataset 帮我构建 50 轮评测集。五类场景各 10 轮，覆盖用户改口、条件授权和记忆来源。先给原稿和完整质检报告。

**默认交付首审包。** 出题模型 A 一次提交每组的考点与题稿，质检模型 B 先盲审再开卷核验。程序检查全部轮次及原始回执，保存只读原稿和逐题报告。发现问题时仍可查阅报告，由你决定需要修订哪些题。正式导出另需整批通过。

这里的“轮”指一条可单独评分的用户输入及其判据。一个会话可包含多轮，生成分组可包含多个会话。检测对象是评测题本身，程序不控制真实设备，也不为线上回答打分。

## 快速开始

### 安装

准备 Python 3.11 或更新版本。在 `$CODEX_HOME/skills` 目录中克隆仓库。未设置 `CODEX_HOME` 时，默认目录为 `~/.codex/skills`。已有安装请直接进入原目录，并在升级前保留正在使用的程序版本和项目数据。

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

以下命令均在 Skill 根目录执行。`python` 指已安装依赖的解释器，Windows 可替换成 `.\.venv\Scripts\python.exe`。

### 先看本地示例

无需配置模型。Windows 可以双击「启动检测器.cmd」，其他环境也可执行以下命令。

~~~sh
python -B -X utf8 scripts/inspector.py
~~~

浏览器会打开本机地址。内置样例故意保留了一些问题，可试用条件分支核验、修订预览、撤销与覆盖分析。演示样例可以练习预检，不能正式导出。下载的示例底稿和工作副本带只读标记。关闭服务前先下载需要保留的工作包。命令行窗口按 `Ctrl+C` 停服。

### 配置双模型项目

原生建集需要已登录的 Codex CLI。先查询本机可用型号，再选择两个不同的型号。下方给出脚本默认值，实际可用性以本机目录为准。

~~~sh
python -B -X utf8 scripts/launch.py models
python -B -X utf8 scripts/launch.py setup --root ../local-data --project 布米题库 --author gpt-6.2-sol --reviewer gpt-6.3-astra
~~~

`setup` 保存项目名、数据目录、模型、单请求超时和可选的平台配置。需要导入平台时，可加 `--repo 评测平台副本路径`。多项目可以分别使用 `scripts/launch.py --config 配置文件路径 子命令`。项目数据应放在仓库外，勿上传题库、令牌和审查回执。

### 建立第一批题

配置后，在 Codex 中写明轮数、场景、重点能力与硬性约束，即可调用本 Skill。也可在命令行执行。

~~~sh
python -B -X utf8 scripts/launch.py create --turns 20 --request "设计 20 轮提醒管理题，覆盖目标不唯一、用户改口和写入失败。"
~~~

保存返回的 `job` 和 `url`。浏览器会打开本批检测器。模型请求需要联网并使用额度。程序不会在原生请求失败时自动改用外部 API。

**需要固定分布时**，按[分组与配额示例](references/dual.md#需要精确配额时)准备两个 UTF-8 JSON 文件。先在本地预检，再开始生成。程序分别核对每组与整批的约束，复检和正式导出时也会核查。

~~~sh
python -B -X utf8 scripts/launch.py check-plan --turns 10 --plan 分组计划.json --quotas 整批配额.json
python -B -X utf8 scripts/launch.py create --turns 10 --request "生成 10 轮提醒管理题，低中高分别为 3、5、2 轮。" --plan 分组计划.json --quotas 整批配额.json
~~~

## 检测器

**批次质检**直接读取所选项目的版本、逐题结论和回执。右上角「本地文件工具」打开独立工作副本，可以导入文件、对账和做静态修订。切换界面不会把本地修改写回模型作业。

![批次质检示例，左侧筛选轮次，右侧核对判据、反例和修改差异](docs/adjudication.png)

| 页面 | 可以做什么 |
| --- | --- |
| 问题核验 | 按状态与场景筛选，查看原话、正负判据、参考回复、盲审结论、证据和建议。可写窗口支持修订、反馈与裁决 |
| 题库浏览 | 检索题号、原话和参考回复，按场景、任务、难度和状态过滤。点击题号查看详细判据 |
| 覆盖分析 | 查看场景配额、难度、二级任务、会话长度、工具与记忆来源。点击图表查看对应题目 |
| 修订记录 | 对照预览和实际改动，追踪裁决、重交间隔、批次时间线、独立回执及项目规则 |
| 导出 | 分别查看首审包、正式评测集与平台导入包是否可下载，定位尚未满足的条件 |

![覆盖分析示例，按场景与难度定位题目，并对照计划轮数](docs/coverage.png)

**表达肤感**位于「覆盖分析」。本地程序提示重复原话、超过 100 个非空白字符的参考回复，以及直接出现工具英文名的回复，便于复读核查。提示不参与评分、改稿或正式导出判定。

**出题退回时**，首屏展示停止原因、退回记录和已保存进度。可查看已经保存的分组。若各组环境不一致，浏览和统计均按组隔离，保留组内题号和来源，不拼成未经核验的全批数据。

<details>
<summary>查看退回状态与本地文件工具示例</summary>

![分组未通过时展示已保存轮数、退回原因和分组进度](docs/rejected.png)

![本地文件工具中核对既有工作表的字段与规则](docs/inspector.png)

所有截图使用离线示例或模拟回执。详见[检测器操作指南](references/inspector.md)。

</details>

### 查看、恢复与下载

将下方“任务编号”替换成 `list` 返回的完整 ID。**只想查看时用 `view`**。它会在独立端口以只读方式打开当前检测器，可以查看历史批次，不启动或恢复模型，也不能提交修改。

~~~sh
python -B -X utf8 scripts/launch.py list
python -B -X utf8 scripts/launch.py view 任务编号
python -B -X utf8 scripts/launch.py profile 任务编号 --requests
python -B -X utf8 scripts/launch.py report 任务编号 --out output/首审.zip
~~~

`profile` 查看进度、分组退回、耗时和回执统计。`report` 只提取已保存并通过完整性核验的首审包，输出文件须为新的 ZIP 路径。

如需继续模型处理或编辑原任务，请在原项目中使用 `resume`。原生作业绑定创建时的程序、模型和规则版本。具备匹配的受支持本地归档时可由启动器切回原版运行。无法匹配时仍可用 `view` 查阅原作业。

~~~sh
python -B -X utf8 scripts/launch.py resume 任务编号
python -B -X utf8 scripts/launch.py stop 任务编号 --view
python -B -X utf8 scripts/launch.py stop 任务编号
~~~

关闭标签页不会停止服务。带 `--view` 的 `stop` 只关查看窗口对应的服务，普通 `stop` 等运行服务空闲后再关闭。

## 工作原理

深绿色实线表示默认流程，绿色虚线表示复用首组中仍有效的核验结果，琥珀色表示退回、按需修订或人工处理。单组任务直接进入整批质检。

![分组出题、独立盲审、首审交付及按需修订后的导出流程](docs/workflow.svg?v=6)

[打开矢量图](docs/workflow.svg) · [查看 Mermaid 流程定义](docs/workflow.mmd)

### 1. 一组一次提交设计与题稿

模型 A 给出目标能力、证据、错误路径、合法替代、缺证处理和完成条件，同时提交完整会话及成对判据。程序按任务选择示例与参数材料，组装平台版本、计划配额、会话数、轮数和工具评分组。A 决定每条判据对应哪些调用、哪些分支必须成立。程序根据明确绑定填写编号、来源行、条款序号和缺省的评分要求，并按轮次展开工具检查。多分支共同成立的依据、授权和结果证据仍由模型提供。详见[新稿字段组装规则](references/dual.md#新稿字段组装)。

设计不合格时重新提交本组设计和题稿。设计通过后锁定。多轮组中能定位的错误只退回相应题号和可修改字段，合并补丁后重验整组。单轮组也可局部重交完成条件和工具评分组。只缺分支说明时，仅开放 `completion_review`，不允许顺带替换工具顺序或判据。全局冲突、定位不明和单轮组的其他错误按组重交。只有题面特例需要额外说明时才另写 `review`，其余由程序按设计中的合法替代和错解生成。每组最多提交三次，重复相同错误稿会提前停止。首稿结构检查发生在独立质检之前，与首审后的按需修订分开计数。

**设备读数在首稿阶段确定。** 单轮只查设备状态或时钟时，A 先写明需要哪些有效读数，把回复判据逐项绑定到当前回执。使用 `standard` 简写且来源明确时，程序在首次检查前同时生成读数结果分支和完成条件引用。比较题要求取得比较所需的数据，不强制用户听到中间值。查询失败时如实说明可以符合回复要求，此时仍未取得读数。设置后回查等复杂场景由 A 分别设计结果证据。

### 2. 首组通过后并行调度

建批时核对原始委托及分组计划里的工具清单，明确的清单会按顺序冻结。首组通过后，模型 B 提前盲审首组，模型 A 同时生成后续独立组。每组返回后立即校验，本地检查不占用模型请求名额。需要重交的组可以并行处理，最终按原计划顺序合并，逐轮核对题面、编号和来源引用。

- 自动分组默认首组最多 5 轮，后续每组最多 10 轮。`--plan` 可指定完整分组，每组 1 至 32 轮，需保留完整依赖。记忆题组必须容纳更早的来源轮。原始要求或分组里的 `batch.tools=[...]` 与计划组的 `tools` 数组均声明整批能力范围，彼此须一致。每轮实际调用还需当轮授权。
- 出题和质检共享并发上限，默认 3 路。新建时 `--workers` 可选 1 至 8，`--adaptive` 从不超过 3 路开始逐步增加。收到明确限流通知时减少新请求名额。
- 中断后核对已保存的设计锁、输入和回执。恢复使用原批次计时，不重复发送已有有效回执的请求。`performance.resubmissions` 显示各次重交前的等待时间。
- Windows 原生子进程可沿用已启用的单一 HTTP 回环代理，保留显式代理、自动配置与相关绕过设置。可用 `BUMI_TRANSPORT=inherit` 关闭自动补齐。详见[调度和传输设置](references/dual.md#并发与提示词设置)。

### 3. 独立盲审与开卷核验

B 先只看用户原话、可见历史、明确提供的事实和可用工具，推导允许的操作、限制和合理结果。相关轮次分开盲审。收齐并封存盲审结论后，B 再对照原始委托、设计、参考回复和程序检查结果，查找漏判、重复扣分与不合理的限制。

例如，用户要求“只有一条同名提醒才修改”。查到多条时，先追问才合理。质检要检查判据是否接受追问，也要确认没有在未获授权时执行写入。

早期只封存首组盲审。核实输入、角色、回执和逐题结果后，整批盲审收齐，B 再按合并后的编号与依据统一开卷。相同的委托、工具与上下文只在同一开卷请求中共享，程序核对逐项还原结果。未解决的问题保留在报告中。详见[出题与质检分工](references/dual.md)和[逐项核对](references/quality.md)。

## 修订与复检

默认新建任务首审结束后停止。`reviewed` 表示仍有待办，`passed` 表示当前稿已通过。两种结果均可下载已生成的首审包。只有用户提出修订请求，才会继续准备修订建议。

| 情况 | 处理方式 |
| --- | --- |
| 需要修改题稿 | 选择题号，查看修订差异和关联影响。确认后整批复检。材料改变时重做盲审，受影响会话、关联来源和待办题重新开卷 |
| 仅考点说明出错 | 每题最多重建一次说明。先核对全批盲审封存，再由 B 独立复核本题及实际关联题。通过后更新说明，保留原设计与题稿 |
| 多个会话需要修改 | 同一会话和真实来源依赖须一起处理。一组修订无效时，其他独立组通过检查的预览可保留 |
| 材料不足、受保护或存在争议 | 补充证据、指定修法或暂时隔离。未解决前整批不能正式导出 |
| 需要抽检已通过题目 | 可按场景随机抽取，只浏览不会修改结论。手动反馈产生新的待办 |

通过 `profile` 读取当前 `version` 和 `eligible` 后，用实际版本号与题号替换下方示例，任选一种请求。`--all` 只覆盖当前可修订项，不自动应用候选稿。

~~~sh
python -B -X utf8 scripts/launch.py revise 任务编号 --revision 12 --keys Session-001/T01 Session-001/T02
python -B -X utf8 scripts/launch.py revise 任务编号 --revision 12 --all
~~~

**复检时的复用。** 修改判据不会自动使未变的盲审输入失效。程序逐题核验原生回执、原稿依赖、当前风险和完整输入。未改题的未决问题仍交给 B，人工裁决由用户处理。首次报告保持不变。`profile` 中的 `reused_rows` 表示最近一次复检或首审的复用轮数，`performance.first_pass` 记录首次处理的调用数和用时。

确需首审后自动生成候选稿时，可在 `create` 添加 `--auto-repair`。该兼容流程不生成默认独立首审包，应用前仍需确认。生产批次实际改稿并通过复检后，才会提炼[项目经验](references/lessons.md)。撤销会撤回相应经验。

## 交付文件

| 下载项 | 内容与用途 |
| --- | --- |
| 首审包 | 首次原稿与 `report.md`、`report.json`。附 16 列 `dataset.xlsx`、`dataset.json` 和带 `quality_pending` 的 `draft.json`。仅供核验，后续修订不覆盖它 |
| 正式评测集 | 当前通过质检的主表、完整建集稿和报告。完整回执及修订历史保留在本机项目 |
| 平台导入包 | 经过平台离线导入与对账的交付文件，含摘要与映射。仅将 `platform/` 目录内的 JSON 导入平台 |

正式交付要求原生双模型生产批次整批通过，并核对题量、配额、当前稿、规则版本、盲审封存和模型回执。带待检标记的底稿在本地工具中只读，不能借合并修订稿移除标记。

平台包需要 Node.js 22+、Git 和另行授权的评测平台副本，基线为 `51139b762f7cd19f1b44718f0231adee39690bcb`。平台代码不随本项目分发。[平台契约与离线导出](references/platform.md)说明了环境准备、校验和导入方式。

<details>
<summary>仅使用文件工具构建与对账</summary>

从仓库内的七轮示例生成主表，随后将主表与底稿逐轮对账。每次使用新的输出目录。

~~~sh
python -B -X utf8 scripts/bumi.py build assets/example.json --out output/example
python -B -X utf8 scripts/bumi.py audit output/example/dataset.json --spec output/example/draft.json --out output/audit
~~~

只有 Excel 时无法还原所有工具参数、分支和证据。可先用本地文件工具检查格式，或按[只读审校说明](references/quality.md#直接审校现有-excel)启动双阶段审查。
</details>

## 测试与性能

### 离线验证

基础错误注入、全量回归和浏览器测试都使用本地样例或受控回执。部分测试需要上述评测平台副本。浏览器测试另需 Playwright 和 Microsoft Edge。

~~~sh
python -B -X utf8 scripts/assurance.py
python -B -X utf8 -m unittest discover -s evals -p "test_*.py" -v
python -m pip install playwright
python -B -X utf8 evals/browser_workspace.py --channel msedge
python -B -X utf8 evals/browser_quality.py
python -B -X utf8 evals/browser_batch.py --channel msedge
python -B -X utf8 evals/browser_flow.py --channel msedge --large-demo
python -B -X utf8 evals/scale_quality.py --out ../local-data/scale-check
~~~

`browser_workspace.py` 检查五个页面、筛选联动、退回状态和只读导入。`browser_batch.py` 可加 `--repo 评测平台副本路径` 测试平台包。规模测试默认生成 1,000 轮合成数据，检查中断恢复、交付限制与导出回读。

### 50 轮性能验收

目标是从建立批次到首审包通过完整性检查并可下载不超过 **600 秒**，含排队、出题、退回重交、程序检查、全批盲审、开卷、暂停恢复和归档。后续按需修订、裁决与正式导出另计。兼容模式按包含预览的 1,200 秒历史口径统计。

[在线验收流程](references/dual.md#50-轮性能对照)先验证三组代表性长度的传输请求，再以 8 路为上限运行一批 50 轮，五类场景各 10 轮。默认预检不调用模型，联网探针和真实验收会使用原生额度。单批用时不能证明长期稳定性。语义检出率、误报率和修复效果须另做[独立质量验收](references/assurance.md#独立验收)。

[场景分类](references/scenarios.md) · [定档与评分](references/scoring.md) · [工具与证据](references/tools.md) · [记忆来源](references/memory.md) · [逐轮验收](references/validation.md) · [Excel 模板](assets/template.xlsx)
