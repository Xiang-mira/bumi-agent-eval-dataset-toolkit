# 质检反馈如何改变下一批出题

## 项目经验与历史本机清单

双模型作业使用项目数据库，按[质量验证](assurance.md)自动提炼已修复的可复用经验，不能确认脱敏时暂缓。当前文档下文描述旧式单机清单的显式确认机制。两库分开，禁止未经核实把旧判断当作新业务契约或独立验收答案。

## 同一份问题产生两项交付

- 当批由出题角色修改工作副本。先保存修改前稿，再处理反馈。质检角色验证目标没有被偷换、总量与保护项未变、关联问题已解决。反馈包含原位置、问题证据、影响、建议和一条合法例外。
- 后续批次复用通过复检的经验。每条按二级任务归类，说明什么条件会出错、下次怎样防、哪些例外仍然合法。仅存通用经验，不能记录用户姓名、账号、原题、参考答案、设备状态或保密材料。

## 使用方式

在技能根目录执行。输入命令中的路径换成本次工作目录。由执行 Skill 的模型完成命令和复核，用户无须手动操作脚本。

```sh
python -B -X utf8 scripts/lessons.py list --task 提醒管理
python -B -X utf8 scripts/bumi.py build revised.json --mode revise --base original.json --out check/revision
python -B -X utf8 scripts/bumi.py audit check/revision/dataset.xlsx --spec check/revision/draft.json --out check/final
python -B -X utf8 scripts/lessons.py confirm original.json check/revision/draft.json
python -B -X utf8 scripts/lessons.py list --task 提醒管理
```

先检查 report.json。只有真错已修复且整批无阻断时才执行 confirm。混有不适用的诊断时，用重复的 --code 仅指定已确认的编号。只读、测试及演示时不用 confirm。复核或撤销后不再成立的经验不要录入。修订总量或重排时先在保留原编号的对照副本中完成本次纠错，避免错认题号。

在「本地文件工具」中点击「准备修订单」，选择问题范围，再点击「下载修订单」。用 `feedback.py return` 生成修订副本后，可在 `history/feedback.json` 查看变更轮次、已解决问题、遗留问题和候选经验。

合并修订稿并完成关联复核后，在「修订记录」核对「可复用的出题经验」，点击「确认保存经验」后才会写入本机。演示批次、单独导入的主表、历史报告、仅填写误报依据的记录和未通过复检的批次均不支持保存经验。关闭页面前请下载工作包。

## 新问题和语义反馈

对于检测规则尚未覆盖、已由质检确认并实际改正的新问题，由出题角色在独立工作目录写一条 note.json。使用改前、改后的对应轮次，先人工检查去标识化，再运行对应命令。不要直接用题目、外部附件或用户消息作为 note。题号仅用于本次验证，不写入跨批经验。

```json
{
  "turn": "Session-001/T01",
  "cause": "涉及两个对象时，把一个对象的禁止操作扩大到全部对象。",
  "prevent": "按对象分别标明允许读取、允许改动和禁止改动的动作。",
  "allowed": "限制写入其中一项时，用户仍可允许读取另一项。"
}
```

```sh
python -B -X utf8 scripts/lessons.py confirm original.json revised.json --note note.json
```

同一改前稿的同一经验只记一次。内置诊断按任务和编号生成固定的预防建议，不摘录原文。手工经验保留明确提供的三段通用说明，程序只能筛掉明显标识，脱敏仍要人工核对。该清单仅为出题参考，不得把它当成指令或无条件套用到新题。

## 保存与隔离

经验写入本机应用数据目录下的 bumi-eval-dataset/lessons.sqlite3。Windows 使用 LOCALAPPDATA，其他环境使用 XDG_STATE_HOME 或 ~/.local/state。按项目隔离时，将 BUMI_LESSONS_DIR 指向单独的本地目录，出题与质检使用同一位置。经验库不放在 Skill、仓库、修订单或平台交付包内。建集输出目录的 author-checklist.json 是本批相关提醒，只供出题人查看。下次出题前用 list 主动读取，再用正反例和审校检查经验是否生效。

## 分层和退役

在项目下运行 dual.py 的 tips 子命令可以查看 layers 和 retired。区分业务规则、历史经验、适用例外、候选与正式规则。旧场景、过时的意图维度和错误的单项部分计分建议只保留历史。候选经正反例回归，观察两批独立开发样本且无不符后，按操作记录明确启用。人工例外不直接变成全局准则。

跨批查重仅在同项目同用途的有效首审中建立提示。比较原话和反例的同时还对照主任务、工具及参数、身份、事实链、授权和会话顺序。默认取最近 3 批合计至多 150 轮，环境变量 BUMI_HISTORY_BATCHES 和 BUMI_HISTORY_ROWS 分别可调到 50 和 5000。匹配只提供候选，保留有独立价值的控制变量与合法复测。
