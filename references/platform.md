# 执行与平台契约

## 本地运行

使用 Python 3.11 或更高版本，安装 scripts/requirements.txt 中的 openpyxl 与 tzdata。离线平台验证另需 Git、Node.js 22 或更高版本，以及已核对版本的本地平台仓库。无需启动平台、语音服务或裁判服务。

Windows 若 `python` 指向商店占位程序，改用已安装依赖的 Python 3.11+ 解释器。PowerShell 可用 `& ".\.venv\Scripts\python.exe"` 调用已配置的虚拟环境。脚本接受绝对路径。以下命令从技能根目录运行，各 --out 必须是尚不存在的目录。不要在原题库、平台源码或其他已有项目中建临时文件。

```sh
python -B -X utf8 scripts/bumi.py audit 题库.xlsx --sheet 评测数据集 --out out/check
python -B -X utf8 scripts/bumi.py extract 题库.xlsx --out out/extract
python -B -X utf8 scripts/bumi.py build assets/example.json --out out/new
python -B -X utf8 scripts/bumi.py build 增补稿.json --mode append --base 原稿.json --out out/append
python -B -X utf8 scripts/bumi.py build 修订稿.json --mode revise --base 原稿.json --columns FGHI --protect Session-003/T02 --out out/revised
python -B -X utf8 scripts/bumi.py sample assets/example.json --turns 4 --out out/sample
python -B -X utf8 scripts/bumi.py export out/new/dataset.xlsx --spec out/new/draft.json --repo 平台源码目录 --out out/checked
```

以下命令只在本地处理文件，不启动原生模型。双模型批次的首审包用于核对，带 `quality_pending` 标记的稿件须回原批次处理。从带只读标识的工作簿执行 `extract` 会保留该状态。重新生成主表和抽样也会保留只读限制。请勿删除标记或将首审底稿当作正式交付稿。

- audit 读取未合并的 XLSX、带表头的二维 JSON 或本地建集稿。XLSX 可加 --spec 比对底稿。扫描全部行，不依赖当前筛选。只有平台 JSON 时不逐题报缺档。
- extract 只提取可还原的本地字段。保留原表，有运行记录时另存原始证据后再处理空白评分模板。提取稿还需补齐业务目标、定档依据、分支和完成条件。
- build 可用 --template 指定同列位的空白 XLSX。默认模板使用深绿表头、浅绿一级场景列和细框线，支持筛选。J 列用逗号连接多个维度，按包含文字筛选。Excel 本地表不模拟飞书多选控件。
- --base 取修订前的建集稿。--protect 可列多个完整会话或轮次。--columns 限制原题主表可改列，仍须复核配套规则。抽测按原顺序重编号，renumber 留对照，单独核对抽测覆盖。
- 返回码 2 表示有阻断或调用失败。仅在导出时，尚未给出复核依据的风险也会阻止放行。检查 report.json 和 report.md。已确认的错误、尚未补全的必需信息都会阻止导出。review 是语义复核线索，逐一判断后再执行导出，不能用 review 注释豁免明确错误。

新旧文件差异、原始行号、定向修订和执行清单的处理方式见[检查与迁移](validation.md)。

## 可读主表

构建、抽样和交付生成 dataset.json。首行是 A 到 P 的原始列名，后续每轮一个 16 项数组，按原顺序排列。保留空格位的空字符串、N/A、正负条款换行和中文标签。正式包用摘要和逐格比对核实 Excel、JSON 与底稿。检测器同时收到同目录同名两种主表时要求逐格相同。主表不能替代分支、参数和取证所在的 draft.json。导入评测平台只选 platform 目录里的对应文件。

## 建集稿

先看 assets/example.json，再按任务选用 assets/reminder-draft.json 的分支写法。主表、平台包与报告都由同一份建集稿生成。直接改动 XLSX 后要先反查并同步建集稿。不要覆盖原件。

| 层级 | 字段及作用 |
| --- | --- |
| batch | turns、sessions 至少填写用户指定的一项。schema 为 v3 或 v2。revision 为 51139b7 或完整提交号。tools 列本批实际可用的模型工具。跨会话使用 memory 为 true、identity 填测试身份别名。时区、环境说明和 execution 执行顺序留在此处。 |
| batch.quotas | 只填任务要求的配额。按 scenes、tasks、difficulty、dimensions、context 或 tools 分组。键为原表标签或工具名，值为精确数或闭区间数组。工具配额按基准请求数。 |
| cases | 依次写 sample_id、task_goal、turns 和 completion。支持平台允许的 scenario、preconditions、expected_behavior、allow_web_search。多项必需分支要用本地 completion_review 说明能同时成立的理由。 |
| turns | task 为二级任务，自动映射一级。difficulty 为低、中或高。text、reply 为用户原话和自然参考回复。顺序自动生成 T01 起的轮次。review 记录等义回答和迷惑性错答的区别。 |
| points | 按 intent、context_memory、tools、reply 选择评分维度。每项写正负文本对，或含 yes、no 的对象。多项自动按圈号归组。无需重复写维度和编号。工具组按实际策略生成程序检查。 |
| basis | 为适用的 intent、context_memory 及独立定档的 reply 提供形如 ["中","先定位两个候选中的指定对象"] 的档位与理由。工具档位从必要调用推算。 |
| context、sources、evidence | 记忆题写同一会话或跨会话记忆，sources 用 Session-001/T01 形式列出早于本轮的来源。evidence 写事实、授权、回执与取证要求。任何需要跨用例保留的依赖都应写入 sources。 |
| tool_policy | mode 取 required、optional、forbidden 或 not_applicable。前两者配 calls，后两者为空数组。省略表示不评。每次调用含 name 和 arguments。选择实际入口支持的工具。 |
| primary | 档位不一致时指定 intent、context_memory、tools 或 reply，须有真实对应判据。只影响主表难度，不改变评分或条件。 |
| normal | 条件调用时显式列出正常路径的必要调用下标，从 0 开始。普通必调路径可以省略。备选、重试上限、内部事件和外部核验读回不参与定档。 |
| rules、branches、tool_semantics、tool_score_groups | 仅按真实契约配置。依赖调用用必要的顺序与状态取证。工具组 source.row 是含表头的主表行号，number 是该行工具组内的条款序号，从 1 开始。 |

每条语义要求的默认编号为 t 加轮次、英文维度、组内序号，例如 t1_reply_1。复杂条款用对象指定稳定 id、condition 和 evidence。记忆范围默认由 K 列映射，兼用两类证据时按实际情况设置 contextScope 为 both。高风险调整须重新核对 completion 引用。正反条款合成同一条判定要求，只计分一次。

## 平台导出

离线校验依赖单独授权的平台源码，基线为提交 `51139b762f7cd19f1b44718f0231adee39690bcb`。v3 对应 v7 量表，v2 对应 v6。默认仓库路径为 ~/.codex/bumi-platform-51139b7。执行前核对目标部署信息。未核实部署时只说明已通过该提交的离线校验。新版本先重新验证文件结构、字段映射和导入兼容性，不自动降级。

1. 正常路径、可选路径、失败路径分别核对。依赖同一工具不同次回执时明示调用索引和取证时间。`readback_after` 仅写在提醒写入后同一轮的 `get_reminders` 调用对象内，值为对应的写入工具名。静态值和语义字段不能对同一参数重复评分。工具组须覆盖辅助查询及全部工具语义项。
2. completion 必须包含 required_checks、required_branches、verification_turns 三组数组，至少一组非空。考点用实际 ID，工具评分组 ID 不能当考点 ID。多条必需分支必须同时成立。回查轮只能列符合平台条件的无条件、带结果断言的必调提醒查询或时钟查询。跨会话来源、主表难度和独立设备证据保留在本地。
3. 保留完整会话和来源依赖区间分包。每包 1 至 2,000 个用例，每例 1 至 32 轮，每轮原话最多 4,000 字符、最多 8 个分支，每例含自动项与分支最多 128 个。文件与展开后的两类请求各限 8 MiB。优先保持原顺序。依赖跨度过大时只分开彼此独立的组，保留来源先于目标，按 mapping.json 对照原始行号与分包位置。无法安全拆分时保留草稿。
4. verify_export.py 从指定提交提取所需文件，前端运行原始 JSON 解析，后端独立运行原始 strict 归一函数及其依赖，不加载无关的语音服务。核对投影、工具规则和原始输入。只将“正式交付/platform”下的 JSON 用于导入。manifest.json 记录版本与摘要，mapping.json 保留来源和考点位置。
5. 导入成功仅说明格式与字段可对账。由质检角色独立核对题目、正负条款、取证和条件设计，参见[试用清单](../evals/trigger-cases.md)。实际运行和评分留在外部平台。

检测器与命令行共用核验逻辑。batch.followups 记录需要复核的关联轮，batch.resolutions 按问题和证据摘要保存人工判断。不要手工删除、伪造或批量复制这些记录。入口、来源或本轮内容改变后，原判断需要重新核实。参见[修订流程](inspector.md)。
