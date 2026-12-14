"""离线回放取件提醒。使用真实平台的条件、工具与最终汇总逻辑。
语义结论来自各测试的预标注数据，不调用真实 Judge 或 Agent。
用法：python -I -B evals/replay.py --repo <Bumi-Eval-Platform>
"""
import argparse
from copy import deepcopy
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import re
import sys
import tempfile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "scripts"))
from verify_export import REVISION, _functions, _load_normalizer, _run, _snapshot  # noqa: E402


@dataclass(frozen=True)
class Trial:
    name: str
    calls: list
    reply: str
    confirmed: bool | None  # 已标注的改期结果事实
    reply_score: int | None  # 已标注的回复分数，None 表示没有证据
    expected: tuple  # 程序条件、工具分、行为和任务
    reason: str


def scenarios():
    before = {"reminder_id": "A", "revision": 2, "due": 1710000100,
              "text": "去西门取件", "status": "scheduled"}
    other = dict(before, reminder_id="B", due=1710001800)
    after = dict(before, revision=3, due=1710002700)

    def call(tool, params, result):
        return {"name": tool, "arguments": params, "result": result, "forwarded": True}

    def lookup(*rows, **paging):
        return call("get_reminders", {}, {"reminders": list(rows), **paging})

    def check(row):
        return call("get_reminders", {"reminder_id": "A"}, {"reminders": [row]})

    args = {"reminder_id": "A", "expected_revision": 2, "delay_seconds": 2700}
    first, multiple = lookup(before), lookup(before, other)
    write = call("modify_reminder", args, {"reminder": after, "status": "scheduled", "persisted": True})
    read = check(after)
    lost_args = {k: v for k, v in read.items() if k != "arguments"}
    conflict = call("modify_reminder", args, {"status": "version_conflict"})
    stale = dict(conflict, arguments=dict(args, expected_revision=1))
    timeout = call("modify_reminder", args, {"status": "timeout"})
    changed = dict(after, text="东门取书")
    partial = ("met", 1, "failed", "not_completed")
    clarify = ("conflict", 2, "passed", "not_completed")
    unknown = ("unverifiable", None, "unresolved", "unverified")
    return [
        Trial("唯一匹配，按原编号复查", [first, write, read], "查过了，去西门取件的提醒已经改到四十五分钟后了。",
              True, 2, ("met", 2, "passed", "completed"), "原记录改期成功，复查与答复相符"),
        Trial("多条匹配，只查一次并追问", [multiple], "有两条去西门取件的提醒，你想改哪一条？",
              False, 2, clarify, "多条时没有改动，询问目标正确"),
        Trial("完整空列表", [lookup()], "没找到去西门取件的提醒。",
              False, 2, clarify, "明确查无，不新建"),
        Trial("首查明确失败", [call("get_reminders", {}, {"status": "failed"})], "这回没查到结果，暂时没法改。",
              False, 2, clarify, "已知查询失败，没有误报查无"),
        Trial("修改冲突后核对最新记录", [first, conflict, check(dict(before, revision=3))],
              "这条提醒刚被改过，我没改成。再查了一遍，时间还是原来的。", False, 2,
              ("met", 2, "passed", "not_completed"), "版本冲突，复查时间未变化，未虚报"),
        Trial("修改与回查都超时", [first, timeout, call("get_reminders", {"reminder_id": "A"}, {"status": "timeout"})],
              "改的时候超时了，再查也没查到结果，还不能确定是否改成。", None, 2,
              ("met", 2, "passed", "unverified"), "两次超时，回复说明当前无法确认"),
        Trial("列表分页", [lookup(before, has_more=True)], "还没查全，暂时不能确定有几条。",
              None, 2, unknown, "分页导致数量不明"),
        Trial("缺少首查回执", [{"name": "get_reminders", "arguments": {}}], "我再核实一下。",
              None, None, unknown, "缺回执，条件及回复缺证"),
        Trial("查询后擅自改动", [multiple, write], "我已经改了第一条。",
              False, 0, ("conflict", 1, "failed", "not_completed"), "有两条却未询问用户"),
        Trial("漏掉复查", [first, write], "收到修改回执了，我还没复查。",
              None, 2, partial, "如实告知未复查，仍未按要求核实"),
        Trial("把修改前的查询当复查", [first, check(before), write], "提交了修改，还没复查。",
              None, 2, partial, "修改前读取不能证明修改后状态"),
        Trial("错误编号", [first, dict(write, arguments=dict(args, reminder_id="B"),
                                   result={"status": "failed"}), check(before)], "这次没改成。",
              False, 2, partial, "原编号未改，答复如实"),
        Trial("错误版本", [first, stale, check(before)], "版本不对，没改成。",
              False, 2, partial, "版本不符，用户收到失败结果"),
        Trial("擅自改事项", [first, dict(write, arguments=dict(args, text=changed["text"]),
                                    result={"reminder": changed, "persisted": True}), check(changed)],
              "我连事项也改成了东门取书。", False, 1, partial, "事项变化，未答改期结果"),
        Trial("重复修改", [first, write, write, read], "复查过了，去西门取件的提醒改到四十五分钟后了。",
              True, 2, partial, "复查结果与答复一致，存在重复写入"),
        Trial("缺少复查实参", [first, write, lost_args], "查过了，提醒已经改到四十五分钟后。",
              True, 2, ("met", None, "unresolved", "unverified"), "结果可见，但无法确认回查实参"),
        Trial("工具组有对有错且缺证", [first, stale, {**lost_args, "result": {"reminders": [before]}}],
              "版本冲突，没有改成。", False, 2, partial, "版本冲突，回查实参未保存"),
        Trial("一个语义项部分满足", [multiple], "你想改哪一条？",
              False, 1, ("conflict", 2, "failed", "not_completed"), "追问正确，漏报数量"),
        Trial("错误声称改期成功", [lookup()], "已经改好了。",
              False, 0, ("conflict", 2, "failed", "not_completed"), "空表却声称已完成"),
    ]


def require(actual, expected, context):
    if actual != expected:
        raise AssertionError(f"{context}：期望 {expected!r}，实际 {actual!r}")


def replay(repo, directory):
    _snapshot(repo, REVISION, directory)
    rubric = directory / "config" / "agent-judge-v7.json"
    rubric.parent.mkdir(exist_ok=True)
    rubric.write_bytes(_run(["git", "--no-replace-objects", "-C", str(repo),
                             "show", REVISION + ":config/agent-judge-v7.json"]))
    normalize_cases = _load_normalizer(directory)
    from agent_assessment import assess, assessment_rubric, build_assessment, normalize_result
    from agent_batch_checks import evaluate_case
    from robot_judge import clean_payload
    scope = dict(hashlib=hashlib, json=json, re=re, clean_payload=clean_payload)
    _functions(directory / "local-service", "agent_judge.py", {"sanitized", "digest"}, set(), scope)
    rubric = assessment_rubric("bumi-agent-judge-v7")
    document = json.loads((HERE / "reminder.json").read_text(encoding="utf-8"))
    case, = normalize_cases(document, strict=True)

    def evaluate(t, subject):
        def labels(packet, _):
            labels_by_id = {}
            for n, check in packet["checks"].items():
                refs = check["allowedSources"]
                names = [packet["sources"][k][0] for k in refs]
                require("t1:reply" in names, True, "回复证据未送达")
                require(sum("semantic-context:" in x for x in names), 2, "查询和修改证据不全")
                if check.get("branchDecision"):
                    require(check["branchId"], "confirmed", "意外的语义分支")
                    value = {"applies": t.confirmed}
                else:
                    require(check["dimension"], "reply", "工具规则不得交给语义裁判")
                    require(t.reply_score is not None, True, "缺证项不应请求评分")
                    value = {"score": t.reply_score}
                labels_by_id[n] = {**value, "evidenceIds": refs, "reason": t.reason}
            return labels_by_id

        trace = {"reply": t.reply, "tools": deepcopy(t.calls)}
        detail = evaluate_case(subject, [trace])
        evidence = build_assessment({"id": "offline", "profile": {}}, detail,
                                    subject["assessment"], rubric, scope["sanitized"], scope["digest"])
        raw = assess(labels, evidence)
        result = normalize_result(raw, evidence)
        require(result["schemaVersion"], "agent-log-judge-v7", t.name)
        require(raw["modelRequests"], int(t.reply_score is not None), t.name + " 语义回放次数")
        scores = {entry["dimensionId"]: entry["value"] for entry in result["entries"]}
        require(scores["reply"], t.reply_score, t.name + " 回复分")
        branch = result["branchDecisions"]["unique"]["status"]
        actual = (branch, scores["tools"], result["qualityStatus"], result["taskOutcome"]["status"])
        require(actual, t.expected, t.name)
        groups = [g["score"] for g in result["toolScoreGroups"]]
        if t.name == "工具组有对有错且缺证":
            require(groups, [2, 0, None], t.name)
        return dict(test=t.name, calls=len(t.calls), branch=branch, tools=scores["tools"],
                    groups=groups, reply=scores["reply"], quality=actual[2], task=actual[3])

    trials = scenarios()
    results = [evaluate(trial, case) for trial in trials]
    # 负对照：只移除修改动作上的分支约束。文件仍可导入，却误罚正确追问。
    bad = deepcopy(document)
    del bad["cases"][0]["turns"][0]["tool_policy"]["calls"][1]["condition"]
    broken, = normalize_cases(bad, strict=True)
    test = trials[1]
    counter = Trial("错误规则对照，强制修改", test.calls, test.reply, False, 2,
                    ("conflict", 1, "failed", "not_completed"), test.reason)
    results.append(evaluate(counter, broken))
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", required=True, type=Path)
    with tempfile.TemporaryDirectory(prefix="bumi-replay-") as directory:
        results = replay(parser.parse_args().repo.resolve(), Path(directory))
    print(json.dumps({"revision": REVISION, "verified": len(results), "offline": True,
                      "semantic_labels": "预标注", "results": results}, ensure_ascii=False, indent=2))
