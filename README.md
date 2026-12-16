# 布米 Agent 评测集构建与质检

[工作原理](#03-工作原理图) · [检测器预览](#08-可视化检测器展示) · [快速开始](#09-快速开始) · [交付文件](#10-交付文件说明) · [Skill 入口][skill]

## 01 项目简介

用 `$bumi-eval-dataset` 为布米设计评测题。配置好项目和模型后，在 Codex 里说清楚想考什么、要多少轮。Skill 会分组出题、自动质检，并在本机打开检测器。

> $bumi-eval-dataset 帮我做 20 轮提醒管理评测，重点考查用户改口、同名提醒和修改失败后的处理。

你可以浏览全部题目，查看哪些已通过、哪些有问题，以及建议怎么改。确认后批量应用，也可以自己逐题修改。**整批通过后，由你导出评测集。**

这里检查的是题目本身。比如同名提醒有好几条时，先问用户要改哪条才合理。如果题目只接受“修改成功”，就会把正确的追问判错。Skill 会检查这类问题，不运行布米、不控制真实设备，也不给线上回答打分。

## 02 核心设计理念

**先确定要考什么，再确定用什么证据判断。** 出题和质检分别使用不同的原生模型和独立会话。下面列出默认型号。配置时可换成本机可用的其他两个不同型号。

| 模块 | 职责 |
| --- | --- |
| 出题模型 A · `gpt-6.2-sol` | 每组一次提交考点设计与完整题稿，按需准备修订稿 |
| 质检模型 B · `gpt-6.3-astra` | 根据每轮可见信息独立推理，对照判据，找出可能的漏判和误判 |
| 本地程序 | 预检分组与配额，修正可确定的结构错误，校验工具、证据、模型回执和交付文件 |
| 可视化检测器 | 展示整批结果、修改前后差异与裁决依据，支持抽检、修订和导出 |
| 经验与规则库 | 保存同项目已确认的教训，验证能转成程序检查的规则 |

**合理做法由大模型逐题推导。** 程序限定 B 能看到的材料，保存它的独立结论，并检查每个要求是否都能找到对应的判据。用户改了主意、工具权限不同或证据不足，都可能改变 B 的判断。

## 03 工作原理图

绿色实线表示出题、质检和交付，橙色表示退回、确认与复检，绿色虚线表示跨批次复用经验。

![每组一次提交设计与首稿。首组独立质检后并行出题，按计划合并。质检模型先盲审再开卷。用户确认修改，整批复检通过后可导出。](docs/workflow.svg?v=3)

**以自定义的 50 轮、7 组计划为例**，假设每组首稿都通过，A 共发起 7 次出题请求。首组单独生成并质检，第 2 至 4 组并行出题，随后第 5 至 7 组并行出题。质检和返修请求另计。默认分组按首组最多 5 轮、后续每组最多 10 轮安排。

每组应包含完整会话及其依赖的来源。程序按计划顺序合并，保留用户原话中的独立编号和工具实参，更新会话引用与评分行号。身份、时区或工具声明冲突时，程序会停止合并并说明原因。

## 04 出题角色的设计原理

A 在一次请求中返回本组的逐轮设计和完整题稿。程序验证并锁定设计后再核对题稿，题稿退回时只修题稿。[出题提示词][design]要求每轮回答六个问题。

| 设计要素 | 出题前要想清楚什么 |
| --- | --- |
| 目标能力 | 用户要完成什么？这一轮主要考查哪种能力？ |
| 证据 | 从哪句原话、哪轮上下文或哪次工具回执能判断对错？ |
| 错误路径 | 缺少这项能力时，能否靠猜测、照抄或跳过操作碰巧答对？ |
| 合法替代 | 哪些等义说法、操作顺序或追问也应当通过？ |
| 缺少证据 | 哪些情况下只能说明无法确认？ |
| 任务完成 | 哪条证据能证明用户的目标已经达成？ |

A 根据这份设计生成完整会话、参考回复、成对的正负答分点、条件分支和完成条件。正负答分点分别写明该奖励的表现和该扣分的错误。[首稿校验程序][production]再核对以下约束。

- **场景与难度**　按[场景分类][scenes]分配题量。只选有独立证据的评分维度，混合题明确主考能力。工具主考按正常路径上 1、2、3 次必要请求定低、中、高，可选调用和重试不凑次数。
- **工具与授权**　核对[19 项模型工具][tools]的入口、[参数声明][params]和本轮权限。按实际调用绑定首查、写入和回查证据，分别判断操作是否合理、目标是否完成。
- **对话与记忆**　普通承接不额外计记忆分。[记忆题][memory]要能追溯到前序事实。跨会话时还要核对身份、授权、持久化和送达，排除改口、撤回或提前泄题的影响。

设计未通过校验时，A 重新提交设计和题稿。设计通过后，程序将其锁定，后续只退回有问题的题稿。两种情况合计每组最多提交三次，重复提交相同错误稿会提前停止。未通过的首稿不能交给 B。

## 05 质检角色的设计原理

B 的任务是判断一道题能否公平、准确地检验目标能力。[质检提示词][review]要求它先独立判断，再逐条核对。

1. **盲审。** 只看用户原话、可见历史、获准提供的事实和可用工具。提取用户要求的结果、允许的动作、明确的禁止项、先后关系和触发条件。程序先保存这份结论。
2. **开卷。** B 此时才能看到原始建集要求、A 的设计、参考回复、判据和程序检查结果。逐项检查有没有漏掉要求、额外设限、引用错误证据，或把同一次失败重复扣分。
3. **反例测试。** 尝试让错误做法通过、让合理做法被拒，再检查能否绕过目标能力。比如只改设备读数，保持回答不变，核对读数的评分项应能看出差异。
4. **反馈。** 指明问题所在的题号和字段，给出依据、具体反例和修正方向。区分确定错误、材料不足、业务争议和普通优化建议。单纯的措辞偏好不阻断交付。

同一会话或有来源依赖的轮次会分开盲审，避免后文泄露答案。程序收齐并封存所有盲审结论后才开始开卷复核。

**首组结论只在同一批次的首次整批检查中复用。** 程序按题号核对该阶段的输入、回执和结论摘要。首组未决问题仍须开卷复核，实际改稿后整批重新质检。复用能减少重复处理的题量，分组取整后请求次数可能不变。

## 06 自动修正与人工裁决

**首稿阶段**，[本地程序][checks]可以重算会话数和轮数、整理编号和评分行号、补齐无参数状态查询的空参数对象。只有来源明确时才补写同一会话的记忆范围，只有定档依据明确时才修正难度标签。程序保留原始回执，修正后仍执行完整校验。

**质检后的改动需要你确认。** 单纯的难度标签错误符合条件时，程序可直接生成修订预览。需要语义判断的修改由 A 拟稿。你可以先看问题原因、修改前后差异及受影响的轮次，再决定是否应用。

| 你看到的情况 | 可以怎样处理 |
| --- | --- |
| 规则明确，修改范围清楚 | 对照原稿与建议稿，应用本题、应用所选或一键应用全部 |
| 题目需要重新设计 | A 提前重写，在同一页面展示完整改稿。可以采用，也可以自己编辑 |
| 依据不足、授权不明或涉及受保护内容 | 查看双方依据，补充事实、指定修法或暂时隔离 |
| 想检查已通过的题 | 自主抽检，发现问题后按原题号反馈给 A，或直接编辑 |

「一键应用全部」只应用本次预览中可修改的题，争议项仍需单独裁决。应用部分建议或手动编辑后，旧建议失效，B 重新质检整批。同一题修订三轮后仍有问题，或修订没有实质进展时，交给用户处理。

已通过的题无需逐题确认。仅浏览或抽检不影响导出。提交新问题或修改题目后，须等当前版本重新通过才能导出。

## 07 经验沉淀与规则进化

- **何时记录。** 生产批次发生修订且整批复检通过后，系统才提炼经验。只读审校、演示和测试不会写入生产经验库。
- **记录什么。** 保存适用场景、错误原因、预防方法和合法例外。下次出题按项目和任务读取，避免把原题、个人信息或设备读数带进新批次。
- **何时成为规则。** 只有匹配[预设规则目录][rulebook]的经验才会进入验证。目前支持提醒查询是否完整且唯一、明确从现在起算的时间换算。候选规则先自检，再用至少两个不同的开发批次对照验证，合计覆盖应通过和应拦截的样本。全部与标注一致才启用，其他经验继续作为提示。

## 08 可视化检测器展示

### 批次质检

一键建集会直接打开主批次，无需另外登录或手动导入题稿。按状态筛选全部轮次、已通过、待修正、待裁决和待质检的题，展开单题查看依据和修改前后差异。下图用离线测试数据展示两道已通过、两道待修正的题目。实际使用时，页首显示当前批次的模型名称。

![本机检测器的批次质检页，展示批次进度、不同状态的题目和逐题复核入口。](docs/adjudication.png)

### 已有文件的静态检查

也可以单独打开检测器，导入已有主表和底稿，按题号定位错误、修改工作副本并复检。下图是内置示例。

![静态问题核验页，展示题号、难度错误、原始内容和建议档位。](docs/inspector.png)

静态工作副本与原生作业分别保存。切换批次或停止静态服务前，请先下载工作包。详见[检测器操作指南][inspector]。

## 09 快速开始

### 第一次配置

准备 Python 3.11+、Git 和已登录的 Codex CLI。将本项目安装到 `$CODEX_HOME/skills/bumi-eval-dataset`，未设置 `CODEX_HOME` 时使用 `~/.codex/skills/bumi-eval-dataset`。已有安装可直接进入该目录，无需重复克隆。只想先看本地示例，可跳过 Codex CLI 配置和模型调用，使用下方的本地试用命令。

<details>
<summary>安装 Skill 和 Python 依赖</summary>

在 Codex 的 `skills` 目录下运行以下命令。确保项目目录直接包含 `SKILL.md`。

```sh
git clone https://github.com/Xiang-mira/bumi-agent-eval-dataset-toolkit.git bumi-eval-dataset
cd bumi-eval-dataset
```

**Windows PowerShell**

```powershell
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r scripts/requirements.txt
```

**macOS / Linux**

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r scripts/requirements.txt
```

</details>

在项目根目录运行。以下 `python` 均指已安装依赖的解释器。Windows 可使用 `.\.venv\Scripts\python.exe`。

```sh
python -B -X utf8 scripts/launch.py models
python -B -X utf8 scripts/launch.py setup --root ./local-data --project 布米题库 --author gpt-6.2-sol --reviewer gpt-6.3-astra
```

如果示例型号不可用，请从第一条命令的结果中选两个不同型号。`--root` 指定本机数据目录，建议选长期保留的目录。需要平台包时，配置时另加 `--repo` 指向匹配的评测平台副本。首次配置后，日常建集不必重跑这些命令。

### 以后只需描述需求

在新的 Codex 会话中调用 Skill。先写清**题量及单位、考查范围、重点能力**，有硬性配额或特殊约束再补充。

> $bumi-eval-dataset 构建 100 轮布米评测集，覆盖五大场景。重点考查用户改口、条件授权和跨会话记忆。难度低、中、高分别安排 30、50、20 轮。保留完整会话，禁止靠重复调用增加难度。

原生模型联网运行并使用额度。检测器自动在本机打开。等待整批结果后，按需抽检或预览修订建议，确认后复检。全部通过时点击「导出评测集」。外部 API 接口默认关闭，原生调用失败时不会自动切换服务。

<details>
<summary>命令行建集、统计调用和恢复任务</summary>

```sh
python -B -X utf8 scripts/launch.py create --turns 20 --request "请设计 20 轮提醒管理题，覆盖目标不唯一、用户改口和写入超时。"
python -B -X utf8 scripts/launch.py list
python -B -X utf8 scripts/launch.py profile 任务编号
python -B -X utf8 scripts/launch.py resume 任务编号
python -B -X utf8 scripts/launch.py stop 任务编号
```

将任务编号换成创建命令返回的 `job`。浏览器未自动打开时，访问返回的本机地址。`profile` 在本机统计已保存的回执，不发起模型请求。`by_role` 按阶段统计调用，`combined` 表示一次提交设计与题稿，`reused_rows` 分别列出复用盲审和开卷结论的轮数。未取得回执的请求不计入。

中断后用 `resume` 恢复原批次，程序会核对已保存的回执。`stop` 等作业空闲后停止检测器。**升级前请保留原版程序和项目数据。** 旧批次绑定创建时的程序版本。启动器只会在本机有匹配的受支持旧版副本时自动切换。否则需用原版恢复，已冻结的批次不会自动采用新逻辑。

</details>

<details>
<summary>本地预检分组与配额、调整并发数</summary>

按[分组与配额示例][plan]保存两个 JSON 文件。下面用同一份 10 轮计划先做本地预检，通过后再运行第二条命令。只有第二条会启动模型作业。

```sh
python -B -X utf8 scripts/launch.py check-plan --turns 10 --plan 分组计划.json --quotas 整批配额.json
python -B -X utf8 scripts/launch.py create --turns 10 --request "构建 10 轮提醒管理题，低中高分别为 3、5、2 轮。" --plan 分组计划.json --quotas 整批配额.json
```

程序检查分组轮数、配额范围、一级场景和二级任务之间的冲突。需要严格控制数量时，请把目标写入配额文件。

原生出题和质检各自默认最多并发 3 个会话。需要限流时，在建集前设置 `BUMI_AUTHOR_WORKERS` 和 `BUMI_REVIEW_WORKERS`，可分别取 `1`、`2` 或 `3`。出题并发上限随作业保存。以下 PowerShell 示例将出题并发设为 2，质检设为串行。

```powershell
$env:BUMI_AUTHOR_WORKERS = '2'
$env:BUMI_REVIEW_WORKERS = '1'
```

并发、工作目录和修订流程详见[双模型作业指南][dual]。

</details>

<details>
<summary>仅试用本地示例，无需调用模型</summary>

只需下载项目并安装 Python 依赖。以下命令分别用于打开静态检测器、从[五场景示例][example]生成 7 轮主表、将主表与底稿对账。第一条命令会占用当前终端，可按 `Ctrl+C` 停止后再运行其他命令。每次 `--out` 使用新目录。

```sh
python -B -X utf8 scripts/inspector.py
python -B -X utf8 scripts/bumi.py build assets/example.json --out output/example
python -B -X utf8 scripts/bumi.py audit output/example/dataset.json --spec output/example/draft.json --out output/audit
```

</details>

**只读审校**也可直接在 Codex 中提出。该模式需要原生模型，保留原始题稿。

> $bumi-eval-dataset 只读审校附件中的 Excel 和底稿。检查工具授权、判据覆盖、记忆来源和难度。按题号给出依据和反例，保留原稿。

## 10 交付文件说明

整批通过后，点击「导出评测集」下载主表、完整底稿和质检报告。若已配置匹配的评测平台，可另选「导出平台包」。**只有平台包中 `platform/` 目录下的 JSON 用于平台导入。**

| 文件 | 用途 |
| --- | --- |
| `dataset.xlsx`、`dataset.json` | 逐格一致的 16 列主表。Excel 默认只生成主表，JSON 首行为列名，之后每轮一行 |
| `draft.json` | 可编辑底稿。保存定档依据、工具参数、记忆来源、执行分支和完成条件 |
| `report.md`、`report.json` | 查看问题、核对题目分布与检查结果 |
| `manifest.json`、`mapping.json` | 平台包的文件摘要、原始行号、考点和分包位置 |
| `platform/*.json` | 经过离线导入检查的平台文件 |

只拿主表无法还原执行分支和证据绑定。请保留底稿。模型回执、完整决策记录和版本历史留在本机项目中。CLI 工作副本中的 `history/quality.json` 仅供本地追溯。

**正式导出前**，程序会核对当前版本、规则、题量、逐轮盲审和复核结果，并逐份比对模型回执。回执缺失或摘要不一致时停止交付。带 `quality_pending` 的工作副本抽样后仍保留待检标记，须回到原批次完成质检。

<details>
<summary>平台包的环境要求和离线导出命令</summary>

正式平台包需 Git、Node.js 22+ 和另行授权的评测平台 Git 副本。其 HEAD 须为 `51139b762f7cd19f1b44718f0231adee39690bcb`，校验使用的文件须无未提交改动。无需布米 Agent 源码，也无需启动线上服务。将下方项目、任务和路径替换为实际值。

双模型生产作业需在原项目内核对逐轮复检、模型回执和版本。CLI 导出后在 `正式交付/platform/` 查看导入文件。省略 `--repo` 可生成工作副本，带 `quality_pending` 标记的稿件仍需回到原作业处理。

```sh
python -B -X utf8 scripts/dual.py --root ./local-data --project 布米题库 deliver 任务编号 --repo "/path/to/platform" --out output/verified
```

已有主表和底稿也可独立做[文件核验和离线导出][platform]。文件核验通过只说明文件符合相关约束，无法证明已完成双模型语义质检。

```sh
python -B -X utf8 scripts/bumi.py export output/example/dataset.json --spec output/example/draft.json --repo "/path/to/platform" --out output/delivery
```

</details>

## 11 测试与维护

本版离线验证通过 234 项回归测试和 7 组错误注入测试。三组浏览器测试覆盖了桌面和移动布局、抽检、裁决、修订确认及导出。1,000 轮规模测试使用模拟模型回执，验证了中断恢复和本地平台导入。以上结果不代表在线模型耗时或布米的实测表现。

只安装 Python 依赖即可运行基础测试和错误注入测试。

```sh
python -B -X utf8 -m unittest evals.test_diagnostics evals.test_sample -v
python -B -X utf8 scripts/assurance.py
```

<details>
<summary>完整回归、浏览器测试与规模测试</summary>

完整回归和规模测试需要匹配的评测平台校验环境。浏览器测试另需 Microsoft Edge 和 Playwright。`browser_batch.py` 使用受控回执验证抽检、修订预览、应用和整批导出，不消耗原生模型额度。`--large-demo` 使用 500 轮合成数据，规模测试用受控模型回执检查 1,000 轮流程。

```sh
python -B -X utf8 -m unittest discover -s evals -v
python -m pip install playwright
python -B -X utf8 evals/browser_flow.py --channel msedge --large-demo
python -B -X utf8 evals/browser_quality.py
python -B -X utf8 evals/browser_batch.py --channel msedge
python -B -X utf8 evals/scale_quality.py --out ./local-data/scale-check
```

</details>

修改检测规则时，为同一条件保留一条应拦截的题和一条应通过的题。要估算真实漏报率、误报率，还需使用未参与调试、已有独立标注的题库。详见[质量验证方法][assurance]。

[场景分类][scenes] · [难度与答分点][scoring] · [工具与取证][tools] · [逐轮验收][validation] · [Excel 模板][template]

[skill]: https://github.com/Xiang-mira/bumi-agent-eval-dataset-toolkit/blob/main/SKILL.md
[design]: scripts/contracts.py
[checks]: scripts/fast_checks.py
[plan]: references/dual.md#需要精确配额时
[review]: https://github.com/Xiang-mira/bumi-agent-eval-dataset-toolkit/blob/main/scripts/qa_contract.py
[production]: https://github.com/Xiang-mira/bumi-agent-eval-dataset-toolkit/blob/main/scripts/production.py
[rulebook]: https://github.com/Xiang-mira/bumi-agent-eval-dataset-toolkit/blob/main/scripts/rulebook.py
[params]: https://github.com/Xiang-mira/bumi-agent-eval-dataset-toolkit/blob/main/assets/tool-parameters.json
[example]: https://github.com/Xiang-mira/bumi-agent-eval-dataset-toolkit/blob/main/assets/example.json
[template]: https://github.com/Xiang-mira/bumi-agent-eval-dataset-toolkit/blob/main/assets/template.xlsx
[scenes]: https://github.com/Xiang-mira/bumi-agent-eval-dataset-toolkit/blob/main/references/scenarios.md
[scoring]: https://github.com/Xiang-mira/bumi-agent-eval-dataset-toolkit/blob/main/references/scoring.md
[tools]: https://github.com/Xiang-mira/bumi-agent-eval-dataset-toolkit/blob/main/references/tools.md
[memory]: https://github.com/Xiang-mira/bumi-agent-eval-dataset-toolkit/blob/main/references/memory.md
[dual]: https://github.com/Xiang-mira/bumi-agent-eval-dataset-toolkit/blob/main/references/dual.md
[inspector]: https://github.com/Xiang-mira/bumi-agent-eval-dataset-toolkit/blob/main/references/inspector.md
[platform]: https://github.com/Xiang-mira/bumi-agent-eval-dataset-toolkit/blob/main/references/platform.md
[assurance]: https://github.com/Xiang-mira/bumi-agent-eval-dataset-toolkit/blob/main/references/assurance.md
[validation]: https://github.com/Xiang-mira/bumi-agent-eval-dataset-toolkit/blob/main/references/validation.md
