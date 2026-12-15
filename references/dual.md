# 双模型作业与项目工作区

## 本机条件

本机使用已登录的 Codex 原生 CLI 和 Python 3.11 以上版本。固定项目工作目录和项目名，不把数据库、原始题稿、收据或保留集放进仓库。原生会话通过 [Codex App Server](https://developers.openai.com/codex/app-server/) 的本机标准输入输出调度。原生模型需要连接原生服务。没有注册第三个业务角色。

首次安装或环境变化时，核对当前可用的原生型号。以下型号仅是本机验证组合。脚本先读取本次清单，启动显式指定的原生型号，核对会话型号、底层提供方、无重路由、独立会话、输入与完成回执。不同标识仍可能共享训练背景，事实依据须单独核实。不使用自报的模型名称作为证明。

~~~powershell
python -B -X utf8 scripts/native_session.py gpt-6.2-sol gpt-6.3-astra
~~~

该命令真实调用原生 A 与 B，返回五道合成题及初审，可能消耗原生额度。仅做静态检查无需执行。禁用继承的工作根、工具、MCP 与网络搜索，输入来自白名单，模型使用临时会话，不复用聊天历史。全局用户指令可能由原生宿主附加，须确保其中没有题库答案或验收内容。核对可见范围、允许的指令来源和回执，不具备隔离条件时不要传入业务数据。不要复制令牌、聊天记录或原始请求日志。

## 一次建集

示例以 PowerShell 说明。由执行 Skill 的模型完成操作，使用用户项目内一个专用工作区。同名项目使用同一路径。CLI 也可在其他平台使用。

~~~powershell
$common = @('scripts/dual.py','--root','D:/Bumi/work','--project','提醒管理')
python -B -X utf8 @common tips
python -B -X utf8 @common start --mode create --name 改期样例 --turns 1 --request '提醒管理，只有唯一匹配才改到从现在起45分钟后，并按原编号回查，其他情况只查询和澄清' --author gpt-6.2-sol --reviewer gpt-6.3-astra
python -B -X utf8 @common list
python -B -X utf8 @common run 任务编号
python -B -X utf8 @common show 任务编号
~~~

start 只登记作业。将“任务编号”替换为返回的 id。run 才发起原生会话，长任务从现有回执恢复，不重复已核实步骤。运行前记录型号、规则和提示版本，保持原项目、版本和命令一致。文件读取错误、返回格式不完整、服务不可用时保留现场。先解决原因，再继续。不能把技术暂停标成业务失败。

- 新建指定总轮数，按组生成。可用 --plan 传 JSON 数组，每个元素含 turns、request 和可选 quotas。一个元素须包含完整的来源与目标，最多 32 轮。各组要能独立生成，并使用相同身份、状态、时区和授权。先用小样验证，跨组不允许引用未来或别组的记录。
- --quotas 指向既有批次 quotas 对象，设置正式总量约束。按用户要求在分组需求中分配目标。自动合并调整会话编号与工具组行号，混用身份、工具或不兼容前提时暂停。不要把每组的相对时点当成同一绝对时刻。
- 已有题稿用 --draft 路径。只读用 --mode audit，修订用 --mode revise，可加 --columns G。原保护项继续生效。纯 Excel 先用原检测器检查或提取，不能从表格猜缺失的环境与结构化规则。
- --visible 可提供按题号索引的授权事实数组，例如 {"Session-002/T01":["当日处于访客模式"]}。只含该轮真实可见的事实。此前用户原话由程序加入，历史参考答复、整批环境备注、非公开答案、检测结论和经验不自动透传。作答所必需且真实可见的前一轮结果需单独提供。
- --purpose demo 或 development 使用独立的测试工作目录，禁止写生产经验或生成正式交付。保留验收使用单独的评测脚本，见[质量验证](assurance.md)。

## 人工裁决与继续

~~~powershell
python -B -X utf8 scripts/inspector.py --quality-root D:/Bumi/work --project 提醒管理 --allow-native-run
~~~

打开服务返回的本机地址，在“人工裁决”查看同项目任务。选择题号查看出题依据、盲审结论、反例、完整题稿、修订和收据。给出具体依据再作选择。仅针对当前稿和题号。采纳 A 或补充材料后重新独立核实，采纳 B 或指定修法将交回 A。已有题库不可借重出替换原题。无依据时可隔离，必要题和配额缺口仍会阻断正式交付。

使用“继续原生任务”执行后续步骤。未提供 --allow-native-run 时，检测器只保存裁决，回到原生任务执行同一 run 命令即可。关闭服务或切换标签不会让已保存的裁决自动变成通过。旧页面不能覆盖新版本。普通检测器的本地工作副本与双模型项目分别保存，不用静态页面的通过状态替代双模型验收。

## 生成交付

~~~powershell
python -B -X utf8 @common deliver 任务编号 --out D:/Bumi/成果/工作稿
python -B -X utf8 @common deliver 任务编号 --out D:/Bumi/成果/交付 --repo D:/Bumi/platform
~~~

每次指定新输出目录。history/quality.json 含证据映射、问题、决策、版本、差异和模型回执，仅本地使用。未通过或测试用途的 draft.json 带 quality_pending 标志，不能用普通导出绕开审核。正式导出需要通过全部检查及平台契约验证，详情见[平台文件](platform.md)。只把正式交付下的 platform JSON 用于导入。

## 自行接入的可选接口

默认命令不导入外部服务模块。自行部署者可以使用 scripts/optional_api.py 中的 CustomAPI 实现。兼容 HTTPS Chat Completions 形式的 JSON 接口。由部署者独立配置两个真实型号、端点、密钥环境变量名、超时和最多两次服务重试。只有确认数据传输范围后才可传入 consent=True，并在专用项目将该实例传给 dual.job 与 dual.Engine。原生流程不自动回退，不能在本机裁决页继续自定义任务。自定义接口返回的数据不作为本项目原生双模型验收证明。不要把密钥放在题稿、配置包或对话中。
