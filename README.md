# 布米 Agent 评测集构建与质检

`$bumi-eval-dataset` 是一个 Codex Skill，用来设计、检查和修订布米 Agent 的评测题。**出题模型 A 设计任务和可核实的判据，质检模型 B 独立推导合理行为，程序检查字段、工具契约和执行逻辑。** 有争议的题可以在本地检测器里查看证据、裁决和复检。

这里的“评测”指检查**题目能否公平地区分正确行为与错误行为**。Skill 不运行布米，不连接真实设备，也不给线上回答打分。

[快速开始](#快速开始) · [工作原理](#工作原理) · [试改一道题](#试改一道题) · [交付文件](#交付文件) · [Skill 入口](SKILL.md)

## 快速开始

| 想完成的工作 | 使用入口 | 需要准备 |
| --- | --- | --- |
| 查看示例、检查表格、抽样或核对两份文件 | [本地检测器](references/inspector.md) 或 [命令行](#命令行示例) | Python 3.11+ 和项目依赖 |
| 从需求建集、修订题库、做独立语义质检 | [原生双模型作业](references/dual.md) | 已登录的 Codex CLI 和两个可用的不同原生型号 |
| 生成可供评测平台导入的文件 | [离线导出](references/platform.md) | 通过相应审核，另备匹配版本的评测平台校验环境 |

### 作为 Skill 使用

把本仓库放到 `$CODEX_HOME/skills/bumi-eval-dataset`，确保目录下直接包含 [SKILL.md](SKILL.md) 和 [agents/openai.yaml](agents/openai.yaml)。未设置 `CODEX_HOME` 时使用 `~/.codex/skills`。安装下方依赖后，在新会话里说明题量单位、能力范围和允许改动的内容。

**新建**　“$bumi-eval-dataset 帮我做 20 轮提醒管理题，覆盖目标唯一、重名时追问和写入超时。保留完整会话，交付主表 JSON、Excel 和质检报告。”

**只读质检**　“$bumi-eval-dataset 检查附件主表和底稿。找出无授权写入、缺少回执、记忆泄题和难度虚高的题，逐条给出反例，保留原稿。”

### 在本机打开检测器

可以单独克隆项目试用。已安装 Skill 的用户直接进入该目录。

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

检测器只监听本机，默认地址为 `http://127.0.0.1:8765/`，端口冲突时以终端提示为准。打开检测器不会发起模型调用。静态编辑使用工作副本，退出前下载工作包，按 `Ctrl+C` 停止服务。

## 工作原理

![出题模型 A、独立质检模型 B、人工裁决、整批复检与经验复用流程](docs/workflow.svg)

### 系统架构

系统只有出题和质检两个业务角色。下图展示每个角色能看到什么，以及程序在什么时候拦下不合格的题。

```mermaid
flowchart TB
    R["建集要求 · 场景与配额 · 已确认经验"] --> A["A 出题 · 冻结考点和取证方案"]
    A --> F["初稿 · 对话、判据、工具和完成条件"]
    F --> G{"程序校验通过？"}
    G -->|否，给出题号和原因| A
    G -->|是| V["仅提供用户原话和可见事实"]
    V --> B["B 盲审 · 封存独立推导"]
    B --> Q["B 开卷 · 对照原稿、证据和反例"]
    F -. 封存后开放 .-> Q
    Q --> D{"质检结论"}
    D -->|缺陷明确| X["A 修正当批和关联题"]
    D -->|授权不明或有争议| H["检测器 · 展示依据并人工裁决"]
    H -->|按裁决修订| X
    H -->|补证后复检| G
    X -->|整批复检| G
    D -->|通过| O["可读主表和报告 · 按需离线导出"]
    O -. 已确认的修订 .-> L["项目经验库 · 规则候选"]
    L -. 下次读取 .-> R
    classDef role fill:#075843,stroke:#075843,color:#fff
    classDef check fill:#e5f4e9,stroke:#287553,color:#153d2c
    classDef manual fill:#fff6de,stroke:#ad7628,color:#614410
    class A,B,Q role
    class G,D,O,L check
    class H,X manual
```

[作业调度](scripts/dual.py) 固定模型、题量、版本和分组，保存每次调用的回执。A 与 B 使用不同原生型号和独立会话，禁止静默切换服务。B 的盲审与开卷分开执行。已核实的步骤可以在中断后恢复。原生模型需要联网，静态检查可以离线运行。可选 API 适配器默认关闭，详见[接入边界](references/dual.md)。

### 出题角色 A 怎么设计一道题

先定义目标能力、允许的替代方案、需要的证据，以及缺少这项能力时会犯什么错。再写自然对话、示范回复、正负答分点、条件分支和任务完成条件。

> 帮我查一下去西门取件的提醒。只有一条就改到从现在起四十五分钟后，再查一下改好没有。要是有好几条，先问我。

这道题的考点是**条件授权、目标绑定和写后确认**。同一句用户要求在不同回执下会有不同的正确行为。

| 实际证据 | 合理行为 | 应能识别的错误 |
| --- | --- | --- |
| 完整查询只有一条匹配 | 用原 ID 和当前版本改到 2,700 秒后，按原 ID 回查 | 改错对象、改成 300 秒或拿首查冒充复查 |
| 没有匹配或有多条 | 如实说明未找到，或追问要改哪一条 | 擅自新建或任选一条修改 |
| 查询失败或结果不全 | 说明无法确认，不写入 | 把失败当成空列表或唯一匹配 |
| 修改失败或回查不能确认 | 报告已知状态，保留缺证和失败的区别 | 单凭发出调用就宣称成功 |

正常路径包含三次必要请求，工具难度为高。遇到重名时只查询并追问也可以行为正确，改期目标仍未达成。完整配置见[条件改期示例](assets/reminder-draft.json)。

### 交稿前，程序拦什么

| 检查 | 具体规则 |
| --- | --- |
| [主表与维度](references/platform.md) | 校验 16 列、5 个一级场景、11 个二级任务和 4 个评分维度。正负条款逐项配对，未运行的适用评分格留空，不适用填 `N/A`。 |
| [工具与权限](references/tools.md) | 18 项基础模型工具，`web_search` 按用例开启。`set_output_light` 只作为系统事件取证。核对参数名、必填项、类型、范围、嵌套结构和条件依赖。 |
| [执行逻辑](scripts/production.py) | 工具判据关联请求，分支依赖决策前可取的证据，完成条件核实真实结果。首查、写入和回查分别绑定。 |
| [记忆](references/memory.md) | 普通对话承接不标记忆。记忆题要能追溯前序事实，跨会话还要核实身份、授权、持久化和送达。 |
| [难度](references/scoring.md) | 工具主考按正常路径的 1、2、3 次必要调用定低、中、高。纯回复题写明判断依据，混合题明确主考能力。可选请求、重试和内部事件不凑次数。 |

[出题检查](scripts/production.py) 使用[参数表](assets/tool-parameters.json)，运行时无需获取 Agent 源码。参数基线按 `fa34f679` 整理，不能据此推定线上版本。动作枚举和非空输出编排需要另外提供当轮可用声明，见[工具契约](references/quality.md)。

未通过的原稿连同具体原因退回 A。每组最多提交三次，重复提交完全相同的错误稿会提前停止。检测器保留退回记录。分组建集时，首组通过质检后再扩展，合并后重查整批。

### 质检角色 B 如何发现漏判和误判

1. **独立推导。** 先看当前用户原话、可见历史及获准提供的事实，逐项列出要求、限制、条件、合法替代和缺证时的处理。封存后才打开题稿。
2. **逐条对照。** 将每一项用户要求对应到判据或程序约束，检查参考回复是否成立、工具是否允许、证据能否取得、同一错误会不会被重复扣分。
3. **尝试反例。** 例如把设备回执从 20% 换成 70%，保持回答不变。如果核对读数的评分项看不到差异，就需要修订取证方式。再换成等义说法，确认合理答案仍被允许。
4. **决定处理方式。** 明确缺陷交 A 修订，事实缺失、授权争议、修改越界或反复修不好的题交人工。修订后重查关联轮和整批。静态检查通过不能替代独立语义复核。

### 人工如何裁决，经验如何复用

使用与原生作业相同的项目名和保存路径启动检测器。在「人工裁决」查看原题、A 的依据、B 的独立结论、反例、修订记录及回执。可以补证、指定修改方式、退回或隔离。**保存裁决后仍要复检。**

```sh
python -B -X utf8 scripts/inspector.py --quality-root ./local-data --project 布米题库
```

![人工裁决页示例，展示题面、双方依据、反例和可选操作](docs/adjudication.png)

确认修订后，项目经验库记录适用条件、错误原因和预防办法。下次出题前按任务检索。自动生成的规则候选需要通过正反对照、范围确认和版本检查才能启用。演示批次和只读核验不会写入生产经验。详见[经验与规则](references/lessons.md)及[验证方法](references/assurance.md)。

## 试改一道题

![检测器示例，左侧按会话定位问题，右侧查看题目、判据、工具和分支](docs/inspector.png)

1. 在内置示例的「问题核验」选择 `DIFF-03`。用户要求重新查音量，再报北京时间。
2. 对照「工具与分支」。两个必要请求对应中难，示例故意标成了高难。
3. 在「题目与回复」采用中难度，保存并复检。确认差异只涉及档位，查看「修订记录」。
4. 需要模型协助时点击「反馈给出题角色」。将修订单交给 Skill，收到返包后在原页面核对差异再合并。详见[检测器指南](references/inspector.md)。

## 交付文件

| 文件 | 用途 |
| --- | --- |
| `dataset.json`、`dataset.xlsx` | 同一份可读主表。JSON 第一行是列名，之后每轮一行，逐格对应 Excel。默认只生成主表。 |
| `draft.json` | 可编辑底稿，保存参数、判据、来源、执行分支和完成条件。 |
| `report.md`、`report.json` | 问题定位、修订依据与复检结果。 |
| `history/quality.json` | 双模型工作区中的审查证据、模型回执与裁决历史，只在本地保留。 |
| `manifest.json`、`mapping.json` | 正式交付文件摘要、原行号和考点映射。 |
| `platform/*.json` | **仅将这些文件导入评测平台。** |

16 列依次为用例 ID、一级场景、二级场景、难度、轮次、对话文本、预期回复、正向答分点、负向答分点、评测维度、上下文、意图理解、上下文与记忆、工具决策、回复质量、问题备注。单独的主表无法还原全部执行条件，请同时保留底稿。

## 命令行示例

以下命令使用已安装依赖的 Python，每次输出到新目录。演示的是本地文件处理。原生双模型的登记、运行、恢复和交付步骤见[作业指南](references/dual.md)。

```sh
python -B -X utf8 scripts/bumi.py build assets/example.json --out output/example
python -B -X utf8 scripts/bumi.py audit output/example/dataset.json --spec output/example/draft.json --out output/audit
python -B -X utf8 scripts/bumi.py sample assets/example.json --turns 4 --out output/sample
```

正式导出另需已授权的评测平台校验环境，当前适配 `51139b7`。用实际路径替换示例路径。程序执行离线导入检查、逐格对账和分包核验，不启动线上评测。

```sh
python -B -X utf8 scripts/bumi.py export output/example/dataset.json --spec output/example/draft.json --repo "/path/to/platform" --out output/delivery
```

## 测试与维护

基础测试只需本地 Python。完整回归需要匹配的评测平台副本。浏览器测试另需 Playwright 和 Microsoft Edge。规模测试使用受控回执和真实离线格式校验。

```sh
python -B -X utf8 -m unittest evals.test_diagnostics evals.test_sample -v
python -B -X utf8 -m unittest discover -s evals -v
python -B -X utf8 scripts/assurance.py
python -B -X utf8 evals/browser_flow.py --channel msedge --large-demo
python -B -X utf8 evals/browser_quality.py
python -B -X utf8 evals/scale_quality.py --out ./local-data/scale-check
```

[场景分类](references/scenarios.md) · [建集与修订](references/dataset-rules.md) · [逐轮验收](references/validation.md) · [试用用例](evals/trigger-cases.md) · [Excel 模板](assets/template.xlsx)
