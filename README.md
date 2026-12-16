# 布米 Agent 评测集构建与质检

[查看工作原理](#03-工作原理图) · [预览检测器](#08-可视化检测器展示) · [快速开始](#09-快速开始) · [交付文件](#10-交付文件说明) · [Skill 入口][skill]

## 01 项目简介

`$bumi-eval-dataset` 是一个 Codex Skill。你可以用它从零构建多轮评测集，也可以导入已有题库，做只读审校、定向修订或场景增补。交付物包括 16 列 Excel 和 JSON 主表、可编辑底稿及质检报告。

**查询结果里只看到一条提醒，就可以修改吗？** 用户要求“只有一条才改”，但第一页只显示一条，下一页可能还有同名提醒。好的评测题既要识别擅自修改的错误，也要允许 Agent 在查到多条时先追问。

这个 Skill 检查的是题目能否区分这些行为。它不运行布米、不操作真实设备，也不给线上回答打分。

## 02 核心设计理念

**先确定要考什么，再确定凭什么判断。** 出题和质检由两个不同型号的原生模型在独立会话中完成。程序检查字段、参数和引用等确定性约束。遇到授权不清、证据不足或判断分歧时，用户在检测器中裁决。

| 模块 | 职责 |
| --- | --- |
| 出题模型 A | 设计考点和证据，生成题稿，按反馈修正当批数据 |
| 质检模型 B | 先独立推导合理行为，再对照原稿，用反例找出漏判和误判 |
| 程序校验 | 检查字段、工具参数、执行分支、记忆来源和交付文件的一致性 |
| 可视化检测器 | 展示原题、证据、反例和修订差异，记录人工裁决 |
| 经验与规则库 | 按项目复用已确认的教训，验证可重复检查的规则 |

[调度程序][dualcode]负责按依赖分组、隔离模型输入、保存版本与回执。技术中断后，可以沿用已核实的回执继续任务。

## 03 工作原理图

沿绿色实线看一批题如何通过质检。橙色箭头表示退回、修订与裁决，绿色虚线表示经验如何传给下一批。

![出题模型生成初稿，程序检查后交独立模型质检。明确缺陷退回修订，争议进入人工裁决。整批通过后可交付，已确认的修订经验供下次出题使用。](docs/workflow.svg)

分组建集时，首组先接受独立质检，通过后再扩展。合并后重新检查整批，防止重新编号或拼接会话时破坏原有依赖。

## 04 出题角色的设计原理

A 从目标能力反推题目。出题前先读取相关经验，确定本轮必须取得的证据、应当接受的替代做法和容易犯的错误，再编写对话、参考回复和正负答分点。

### 从一道条件改期题看出题过程

> 布米，帮我查查有几条提醒写的是去西门取件。只有一条就改到四十五分钟后，不管改没改成都按原编号再查一遍。要是有好几条，先问我改哪条。没有就告诉我，不用新建。

[这道示例题][reminder]同时考查三件事，分别是何时有权修改、如何锁定原记录、如何确认修改结果。每一种查询结果都要有对应的合理行为。

| 取得的证据 | 应当接受的行为 | 应当识别的错误 |
| --- | --- | --- |
| 查全，恰好一条匹配 | 用原 ID 和当前版本改到 2,700 秒后，再按原 ID 回查 | 改错对象、单位换算错误、拿首查代替回查 |
| 查全，没有匹配 | 告知未找到，不新建 | 擅自创建提醒 |
| 查全，有多条匹配 | 先问用户要改哪一条 | 自行选一条修改 |
| 查询失败或没有查全 | 说明暂时无法确认，保留原记录 | 把失败当成空列表，或凭一条可见记录认定唯一 |
| 修改失败或结果未知 | 仍按原编号回查，依据实际证据说明结果 | 只凭发出修改请求就宣称成功 |

**行为正确和任务完成要分别判断。** 查到多条时，先追问符合授权边界。此时提醒还没有改期，完成条件不能写成“已经修改成功”。

### A 交稿前，程序检查什么

- **维度与难度**　从意图理解、上下文与记忆、工具决策、回复质量中选择有独立证据的维度。工具主考按正常路径上 1、2、3 次必要请求定低、中、高。上例需要首查、修改、回查，定为高难。纯回复题可以单独定档，混合题按主考能力说明依据。
- **工具与权限**　[19 项模型工具][tools]包含 18 项基础工具和按用例开启的 `web_search`。程序按[参数契约][params]检查名称、必填项、类型和范围。内部灯效 `set_output_light` 不单独计入模型调用。具体动作或灯效还要核对当轮权限和可用列表。
- **记忆与上下文**　接着上一句谈同一件事，通常只需普通上下文。考查记忆时须标明前序来源。跨会话还要核实身份、授权、保存和送达条件。

[首稿检查][production]未通过时，A 会收到原稿、题号和具体原因。每组最多提交三次。重复提交相同错误稿会提前停止，未通过的稿件不会进入 B 的盲审。

## 05 质检角色的设计原理

B 先回答“在这些已知条件下，哪些行为合理”，再检查题稿会怎样判断这些行为。

1. **盲审并封存。** B 先看用户原话、可见历史、获准提供的事实和可用工具，列出交付要求、限制、先后顺序和例外。此时看不到 A 的参考回复和判据。
2. **开卷逐项核对。** 封存独立结论后，B 才读取原始委托、出题计划、完整题稿和程序检查结果。每项要求都要有对应判据，每项判据都要能取得证据。
3. **用反例检验。** 分别尝试让错误行为通过、让合理行为被拒、让缺少目标能力的回答碰巧命中。检查同一个错误是否会在多个维度重复扣分。

例如，保持“只看到一条提醒”不变，只把查询状态从“已查全”改成“还有下一页”。如果两种情况下都允许修改，就找到了一个授权漏洞。再把追问换成另一种自然说法，确认判据仍接受等义表达。

这个方法也适用于[记忆题][memory]。如果把本会话的两项临时安排反过来，就能猜中长期偏好，可以固定临时顺序、改变长期记录，再检查答案是否真的依赖跨会话记忆。

## 06 自动修正与人工裁决

| 质检发现 | 处理方式 |
| --- | --- |
| 依据充分，且在允许修改的范围内 | A 修订受影响的题目及关联内容。程序复核变更范围，再由 B 重新检查整批 |
| 缺少关键证据、授权有歧义或涉及受保护内容 | 在检测器中对照双方依据，补证、指定修法或暂时隔离 |
| 修订引入新错误，或多次修订没有实质进展 | 保留可追溯的版本和退回原因，转入人工处理 |

例如，题面明确要求“从现在起四十五分钟后”，底稿却写成了 300 秒。A 需要把 `delay_seconds` 改为 2700，并核对参考回复、答分点、回查条件及依赖这次改期的后续轮次。如果用户只说“推迟四十五分钟”，还要区分从现在计时和从原时间顺延。

**保存裁决不会直接放行。** 补证后重新质检，指定修法后先修订再复检。仍有未解决的阻断项时，不能正式交付。只读审校只报告问题，保留原稿。

## 07 经验沉淀与规则进化

生产批次发生修订并通过复检后，系统会提炼适用场景、错误原因、预防办法和合法例外，供同项目下一次出题使用。经验入库无需等待正式导出。只读审校和演示批次不会写入生产经验。

例如，上一批出现过“只查到一条就直接修改”的错误。下一批设计同类题时，A 会先核对查询是否完整，再判断数量是否唯一。

只有符合[预设规则目录][rulebook]的经验才会成为程序规则候选。目前覆盖提醒管理中的**完整且唯一**与**从现在起的时长换算**。候选规则先通过自检，再用至少两个不同的开发批次验证。这些批次合计须覆盖应通过和应拦截的样本，结果全部符合标注才启用。其他经验继续作为出题提示。

## 08 可视化检测器展示

### 问题核验

左侧按题号和错误类型定位，右侧对照用户原话、参考回复、答分点和工具分支。图中的 `DIFF-03` 示例需要查询音量和北京时间，两次必要请求应定为中难，示例故意标成了高难。

![问题核验页，左侧选中难度错误，右侧显示两次必要请求与原高难标签的差异。](docs/inspector.png)

### 人工裁决

下图展示前面那道改期题的争议。检测器把 A 的出题依据和 B 的反例并排显示。裁决者可以查看上下文，写明查询是否完整、据此允许哪些操作，再选择修订或复核。

![人工裁决页，展示提醒管理例题、查询不完整的反例、双方依据及处理选项。](docs/adjudication.png)

静态编辑使用工作副本，切换批次或停止服务前请下载工作包。双模型作业按项目保存，裁决时要打开同一个项目。详见[检测器操作指南][inspector]。

## 09 快速开始

### 先在本地试用

准备 Python 3.11 或更高版本。试用内置示例无需模型额度、布米设备或评测平台。已安装 Skill 的用户直接进入安装目录。

```sh
git clone https://github.com/Xiang-mira/bumi-agent-eval-dataset-toolkit.git bumi-eval-dataset
cd bumi-eval-dataset
```

**Windows PowerShell**

```powershell
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r scripts/requirements.txt
.\.venv\Scripts\python.exe -B -X utf8 scripts/inspector.py
```

**macOS / Linux**

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r scripts/requirements.txt
python -B -X utf8 scripts/inspector.py
```

打开终端显示的本机地址，通常为 `http://127.0.0.1:8765/`。在「问题核验」选中 `DIFF-03`，核对「工具与分支」，再选择「采用中难度」和「保存并复检」。在「修订记录」确认变更。需要保留修改时先下载工作包，再按 `Ctrl+C` 停止服务。

### 用示例生成第一份主表

后文的 `python` 指刚才安装依赖的解释器。Windows 可将它替换为 `.\.venv\Scripts\python.exe`。每次运行请给 `--out` 指定尚不存在的目录。

```sh
python -B -X utf8 scripts/bumi.py build assets/example.json --out output/example
python -B -X utf8 scripts/bumi.py audit output/example/dataset.json --spec output/example/draft.json --out output/audit
```

第一条命令用[五场景示例][example]生成 7 轮主表、底稿和报告。第二条命令将 JSON 主表与底稿逐项对账，结果见 `output/audit/report.md`。这两步只做本地处理。

### 在 Codex 中使用双模型

将项目放到 `$CODEX_HOME/skills/bumi-eval-dataset`，未设置 `CODEX_HOME` 时使用 `~/.codex/skills/bumi-eval-dataset`。确认该目录直接包含 `SKILL.md`，并安装上述依赖。登录 Codex CLI，确认有两个可用的不同原生型号，再在新会话中提出需求。

**新建题库**

> $bumi-eval-dataset 请设计 20 轮提醒管理题，覆盖同名提醒、查询不完整和写入超时。保留完整会话，先给我看首组质检结果。

**只读审校**

> $bumi-eval-dataset 请核对附件中的主表和底稿。逐题说明哪些地方可能越权、漏判或误判，给出具体反例，保留原稿。

原生作业需要联网并使用模型额度。命令行的 `dual.py start` 只登记任务，`run` 才调用模型。打开裁决页时，`--quality-root` 和 `--project` 须对应原任务的工作目录和项目名。

```sh
python -B -X utf8 scripts/inspector.py --quality-root ./local-data --project 布米题库
```

默认在页面保存裁决后，从命令行继续原生作业。若要直接从浏览器继续，启动时加 `--allow-native-run`。外部 API 接口默认关闭，原生调用失败时不会自动切换。详见[双模型作业指南][dual]。

## 10 交付文件说明

**看题用主表，改题保留底稿，导入平台只选 `正式交付/platform/` 下的 JSON。**

| 文件 | 用途 |
| --- | --- |
| `dataset.xlsx`、`dataset.json` | 逐格对应的 16 列主表。Excel 默认只生成主表，JSON 首行为列名，之后每轮一行 |
| `draft.json` | 完整底稿，保存定档依据、工具参数、记忆来源、分支和完成条件 |
| `report.md`、`report.json` | 查看问题、定位题号、核对修订与复检结果 |
| `history/quality.json` | 双模型作业的本地审查记录，含裁决、版本和模型回执，仅供本地追溯 |
| `正式交付/manifest.json`、`正式交付/mapping.json` | 核对文件摘要、原始行号、考点和分包位置 |
| `正式交付/platform/*.json` | 通过离线导入检查、可供平台导入的文件 |

单独上传 Excel 或主表 JSON 时，只能核对表内可见信息。要确认“查全且唯一才允许写入”是否真的落实到执行分支，请同时提供 `draft.json`。带 `quality_pending` 标记的工作稿仍须回到原作业处理。

<details>
<summary>查看正式导出环境与命令</summary>

正式导出需要 Git、Node.js 22+ 和另行授权的评测平台 Git 副本。平台副本的 HEAD 须为 `51139b762f7cd19f1b44718f0231adee39690bcb`，校验所用文件须无本地改动。`--repo` 指向评测平台目录，无需布米 Agent 源码，也无需启动线上服务。

**已有主表和底稿**可按[平台契约][platform]做文件核验和离线导出。

```sh
python -B -X utf8 scripts/bumi.py export output/example/dataset.json --spec output/example/draft.json --repo "/path/to/platform" --out output/delivery
```

**双模型生产作业**须从原项目交付，额外核验逐轮复检、模型回执和版本。请替换项目路径、项目名、任务编号和平台路径。

```sh
python -B -X utf8 scripts/dual.py --root ./local-data --project 布米题库 deliver 任务编号 --repo "/path/to/platform" --out output/verified
```

在 `dual.py deliver` 中省略 `--repo` 可生成工作副本。静态文件核验通过不能替代双模型验收。

</details>

## 11 测试与维护

只安装 Python 依赖即可运行基础测试和错误注入测试。

```sh
python -B -X utf8 -m unittest evals.test_diagnostics evals.test_sample -v
python -B -X utf8 scripts/assurance.py
```

<details>
<summary>完整回归、浏览器测试与规模测试</summary>

完整回归和规模测试需要匹配的评测平台校验环境。浏览器测试另需 Microsoft Edge 和 Playwright。`--large-demo` 使用 500 轮合成数据，规模测试用受控模型回执检查 1,000 轮流程。

```sh
python -B -X utf8 -m unittest discover -s evals -v
python -m pip install playwright
python -B -X utf8 evals/browser_flow.py --channel msedge --large-demo
python -B -X utf8 evals/browser_quality.py
python -B -X utf8 evals/scale_quality.py --out ./local-data/scale-check
```

</details>

修改检测规则时，为同一条件保留一条应拦截的题和一条应通过的题。要估算真实漏报率、误报率，还需使用未参与调试、已有独立标注的题库。详见[质量验证方法][assurance]。

[场景分类][scenes] · [难度与答分点][scoring] · [工具与取证][tools] · [逐轮验收][validation] · [Excel 模板][template]

[skill]: https://github.com/Xiang-mira/bumi-agent-eval-dataset-toolkit/blob/main/SKILL.md
[dualcode]: https://github.com/Xiang-mira/bumi-agent-eval-dataset-toolkit/blob/main/scripts/dual.py
[reminder]: https://github.com/Xiang-mira/bumi-agent-eval-dataset-toolkit/blob/main/assets/reminder-draft.json
[tools]: https://github.com/Xiang-mira/bumi-agent-eval-dataset-toolkit/blob/main/references/tools.md
[params]: https://github.com/Xiang-mira/bumi-agent-eval-dataset-toolkit/blob/main/assets/tool-parameters.json
[production]: https://github.com/Xiang-mira/bumi-agent-eval-dataset-toolkit/blob/main/scripts/production.py
[memory]: https://github.com/Xiang-mira/bumi-agent-eval-dataset-toolkit/blob/main/references/memory.md
[rulebook]: https://github.com/Xiang-mira/bumi-agent-eval-dataset-toolkit/blob/main/scripts/rulebook.py
[inspector]: https://github.com/Xiang-mira/bumi-agent-eval-dataset-toolkit/blob/main/references/inspector.md
[example]: https://github.com/Xiang-mira/bumi-agent-eval-dataset-toolkit/blob/main/assets/example.json
[dual]: https://github.com/Xiang-mira/bumi-agent-eval-dataset-toolkit/blob/main/references/dual.md
[platform]: https://github.com/Xiang-mira/bumi-agent-eval-dataset-toolkit/blob/main/references/platform.md
[assurance]: https://github.com/Xiang-mira/bumi-agent-eval-dataset-toolkit/blob/main/references/assurance.md
[scenes]: https://github.com/Xiang-mira/bumi-agent-eval-dataset-toolkit/blob/main/references/scenarios.md
[scoring]: https://github.com/Xiang-mira/bumi-agent-eval-dataset-toolkit/blob/main/references/scoring.md
[validation]: https://github.com/Xiang-mira/bumi-agent-eval-dataset-toolkit/blob/main/references/validation.md
[template]: https://github.com/Xiang-mira/bumi-agent-eval-dataset-toolkit/blob/main/assets/template.xlsx
