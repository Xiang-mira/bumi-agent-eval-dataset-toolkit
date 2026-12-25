# 主表、底稿与平台导入

## 文件命令

在 Skill 根目录运行，输出写入新目录。以下命令只用本地文件。`audit` 可单独核对表格，附上底稿才能检查工具、记忆和完成条件。`extract` 保存可提取的原值，不会补造遗漏的负向判据。

~~~sh
python -B -X utf8 scripts/bumi.py build assets/example.json --out ../example-build
python -B -X utf8 scripts/bumi.py audit ../example-build/dataset.xlsx --spec ../example-build/draft.json --out ../example-audit
python -B -X utf8 scripts/bumi.py extract assets/gold-500.xlsx --out ../historical
python -B -X utf8 scripts/bumi.py sample assets/example.json --turns 2 --out ../example-sample
~~~

支持带表头的二维 JSON 及 Excel。默认主表 12 列，F 列说话人。`dataset.json` 是主表的二维表示，`draft.json` 是完整题稿。仅主表、审校稿或迁移稿不能恢复未提供的执行前提。识别旧 12 列金表与 16 列模板时按全部表头核对，遇到退休维度、旧场景及部分给分保留原始内容等待迁移。存在阻断问题时即使生成了提取稿，命令也会返回非零值。只读副本不能冒充正式底稿。

当前主表按实际列号定位。G 是用户指令，H 是参考回答，I 至 K 的考点按项编号。旧金表的意图原文在盲审封存后供开卷比对，保留原始行，迁移后仍只设三个维度。

`build --format gold` 或 `--format legacy` 可输出旧样式，限旧表能表达的字段。旧样式不能承载多身份。`--template` 使用匹配的空模板。修订加 `--mode revise --base 原底稿.json`，增补用 `--mode append`，`--protect` 保护指定会话或轮次。为兼容历史脚本，`--columns` 仍按旧 16 列的权限代码解释，`F` 为用户指令、`G` 为参考回答。限定列时身份、特殊规则和环境条件受保护。

## 离线验证

平台使用独立目录。需要 Python 3.11+、Git、Node.js 22+，并具备读取对应版本的权限。`--repo` 传入平台副本，示例路径需按本机修改。不能把 Agent 源码或平台副本放进 Skill。

~~~sh
python -B -X utf8 scripts/bumi.py export ../example-build/dataset.xlsx --spec ../example-build/draft.json --repo ../Bumi-Eval-Platform --out ../offline-export
~~~

新稿使用 `v3` 和固定版本 `9925d1a3ef020dc2ff59d23ad10a3e97024c119a`。核对前端导入、后端归一化和 v7 二元配置。`a6f88c3` 和 `51139b7` 作为历史版本保留，需要匹配的源码副本。接受可验证的干净检出或与固定摘要相符的源码归档。动态枚举等需另传 `--tool-contract`。每个导入文件最多 2,000 个完整会话，按平台体积限制分包，先回读对账再发布。

**正式导出的检查范围**

- 题稿、工具声明和离线平台需指向同一受支持版本。同一提交的已登记短号与完整提交号等价。两个分别受支持的版本不能混用。
- 回复考点逐个提供分类。记忆事件与 `contextScope` 一致。`both` 需要真实的短期和长期来源。工具调用的正反判据都不能用回复好坏推定。
- 特殊规则保存在主表和底稿中。V3 无对应字段时，将实质性判定条件写入可执行的判据或分支。仅在主表声明给分条件会提示复核，不能据此声称平台已经执行。

## 交付与身份

检测器的[平台包和评测集](../README.md#10交付文件说明)分开下载。平台 ZIP 根目录仅有 `agent-001.json` 等文件，按编号各导入一次。命令行的 `正式交付/` 是本地对账目录，保留主表、底稿、报告、`mapping.json` 和 `manifest.json`，仅 `platform/` 下的 JSON 供平台使用。

评测集 ZIP 的 `准备材料/` 按需生成。只向接收预置事实的部门交接 `预置记忆.xlsx` 和 `memory_preload.json`。多身份批次核验 `说话人映射.json` 与接收方的账号映射。不要在平台文本开头加人名，也不能把同一账号当作多位说话人。

正式平台导出核对文件格式、版本、映射和批次内容。单独的文件命令不生成原生双模型回执。原生批次请从原任务完成复检和用户确认，实际执行和评分另由目标环境完成。
