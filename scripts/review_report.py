"""生成静态审校结果。轮数按主表统计，工具请求量只来自可核对的基准路径。"""
from collections import Counter, defaultdict
from pathlib import Path
import html
import json
from check_dependencies import MODES, normal, policy
from dataset_io import CTX, DIM, LEVELS, PARENT, SCENES, HISTORICAL_TASKS, TOOLS, iter_turns, labels, save

STATUS = {"error": "明确错误", "review": "需复核", "pending": "待核验", "info": "提示"}
MODE_LABELS = {"required": "必调", "optional": "可选", "forbidden": "禁调", "not_applicable": "不评工具"}


def _ordered(values, expected):
    counts = Counter(values)
    return {name: counts[name] for name in expected}


def _tool_coverage(doc):
    counts, requests, involved, declared = (Counter() for _ in range(4))
    distribution = {str(i): 0 for i in range(4)}
    unresolved = []
    combined = ordered = optional = 0
    for case, n, t in iter_turns(doc):
        p = policy(t)
        name = f"{case.get('sample_id', '')}/T{n:02}"
        mode = p.get("mode")
        calls = p.get("calls", [])
        if mode not in MODES or not isinstance(calls, list) or not all(isinstance(c, dict) for c in calls):
            unresolved.append(name)
            continue
        counts[mode] += 1
        names = [c.get("name") for c in calls]
        declared.update({tool for tool in names if tool in TOOLS})
        optional += int(mode == "optional" or any(c.get("optional") for c in calls))
        slots = normal(t)
        needed = {i for i, c in enumerate(calls) if mode == "required" and not c.get("optional")
                  and not c.get("condition")}
        if (not isinstance(slots, list)
                or any(type(i) is not int or i < 0 or i >= len(calls) for i in slots)
                or len(slots) != len(set(slots)) or not needed.issubset(slots)
                or any(calls[i].get("optional") for i in slots)
                or (mode == "required") != bool(slots)
                or bool(calls) != (mode in ("required", "optional"))
                or any(tool not in TOOLS for tool in names)
                or ("normal" not in t and any(c.get("condition") for c in calls))):
            unresolved.append(name)
            continue
        active = [names[i] for i in slots]
        distribution[str(len(active))] = distribution.get(str(len(active)),0)+1
        requests.update(active)
        involved.update(set(active))
        if "web_search" in active and len(set(active)) > 1:
            combined += 1
            ordered += int(t.get("rules", {}).get("orderedTools") is True)
    return {
        "tools": {k: {"turns": involved[k], "requests": requests[k], "declared_turns": declared[k]}
                  for k in TOOLS},
        "tool_modes": _ordered(counts, MODES), "normal_calls": distribution,
        "normal_requests": sum(requests.values()), "optional_turns": optional,
        "unexercised_tools": sorted(t for t in (doc.get('batch',{}).get('tools') or []) if t in TOOLS and not declared[t]),
        "outside_normal_path": sorted(t for t in declared if not involved[t]),
        "web_combo_turns": combined, "web_combo_ordered": ordered,
        "unresolved_paths": unresolved,
    }


def coverage(rows, doc=None):
    """Retain zero coverage for valid labels. Unknown paths have no estimated request count."""
    data = [r for _, r in rows]
    # The compact workbook intentionally omits the memory scope. Only an
    # attached, row-matched draft can supply it. Preserve mismatches for audit.
    scopes = {(c.get("sample_id"), f"T{n:02}"): t.get("context") or ""
              for c,n,t in iter_turns(doc)} if doc is not None else {}
    by_session = defaultdict(list)
    for r in data:
        if r[0]:
            by_session[r[0]].append(r[3])
    histogram = Counter(map(len, by_session.values()))
    highest = [max(levels, key=LEVELS.index) for levels in by_session.values()
               if all(level in LEVELS for level in levels)]
    result = {
        "turns": len(data), "sessions": len(by_session),
        "session_lengths": {str(k): histogram[k] for k in sorted(histogram)},
        "session_difficulty": _ordered(highest, LEVELS),
        "scenes": _ordered((r[1] for r in data), SCENES),
        "tasks": _ordered((r[2] for r in data), PARENT),
        "difficulty": _ordered((r[3] for r in data), LEVELS),
        "invalid_difficulty": sum(r[3] not in LEVELS for r in data),
        "dimensions": _ordered((d for r in data for d in set(labels(r[9]))), DIM.values()),
        "context": _ordered((scopes.get((r[0],r[4]),r[10]) if getattr(r,"source_format","") in ("current","gold") else r[10] for r in data), CTX),
        "tools": None,
    }
    historical = Counter(r[2] for r in data if r[1]=='个性化记忆' and r[2] in HISTORICAL_TASKS)
    if historical:
        result['scenes']['个性化记忆'] = sum(historical.values())
        result['tasks'].update(historical)
    if doc is not None:
        result.update(_tool_coverage(doc))
    return result


def _affected(findings):
    # A malformed row without a usable logical key can still be located by sheet row.
    locations = set()
    for issue in findings:
        if issue.get("session") and issue.get("turn"):
            locations.add((issue["session"], issue["turn"]))
        elif issue.get("row") is not None:
            locations.add((None, issue["row"]))
    return len(locations)


def _cell(value, limit=140):
    if isinstance(value, (dict, list)):
        value = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    s = str(value if value is not None else "").strip().replace("\r", " ").replace("\n", " ")
    if len(s) > limit:
        s = s[:limit-1] + "…"
    return html.escape(s, quote=False).replace("\\", "\\\\").replace("|", "\\|").replace("[", "\\[")


def _table(out, headings, records):
    out.extend(("", "| " + " | ".join(headings) + " |", "| " + " | ".join(["---"] * len(headings)) + " |"))
    for record in records:
        out.append("| " + " | ".join(_cell(v) for v in record) + " |")
    out.append("")


def _counts(counts):
    return "、".join(f"{k} {n}" for k, n in counts.items())


def _markdown(report):
    c, totals = report["coverage"], report["counts"]
    out = ["# 布米 Agent 数据集核验报告", "",
           f"共 **{c['sessions']} 个会话、{c['turns']} 轮**。"
           f"发现 {totals['error']} 项明确错误、{totals['review']} 项需复核、"
           f"{totals['pending']} 项待核验，另有 {totals['info']} 条提示。"]
    if totals["error"] or totals["pending"] or totals["review"]:
        out.extend(["", "**暂缓正式导出。** 处理未解决的问题后，重新核验整批。"])
    out.extend(["", "## 覆盖情况"])
    difficulty = _counts(c["difficulty"])
    if c["invalid_difficulty"]:
        difficulty += f"、缺失或无效 {c['invalid_difficulty']}"
    _table(out, ("项目", "统计"), [
        ("会话长度", "、".join(f"{k} 轮 {v} 个" for k, v in c["session_lengths"].items()) or "无"),
        ("难度标签（轮）", difficulty),
        ("适用维度（轮）", _counts(c["dimensions"])),
        ("记忆类型（轮）", _counts(c["context"])),
    ])
    _table(out, ("一级场景", "轮数", "二级任务及轮数"),
           ((s, c["scenes"][s], _counts({k: c["tasks"].get(k,0) for k in tasks})) for s, tasks in
            (SCENES | ({'个性化记忆':HISTORICAL_TASKS} if '个性化记忆' in c['scenes'] else {})).items()))
    out.append("## 工具覆盖")
    if c.get("tool_source") == "gold_baseline":
        out.extend(["", f"预置金集基准路径涉及 {len(c['tools'])} 种工具，{c['tool_turns']} 轮共 {c['normal_requests']} 次预期请求。"
                    f"另有 {c['zero_tool_turns']} 轮考查不调用工具。统计不代表实际执行结果。",
                    "", "、".join(f"{k} 次调用 {v} 轮" for k, v in c["normal_calls"].items()) + "。",
                    "", f"联网与其他工具同轮 {c['web_combo_turns']} 轮，其中 {c['web_combo_ordered']} 轮有先后依赖。"])
        _table(out, ("工具", "涉及轮数", "基准调用次数"),
               ((tool, stats["turns"], stats["requests"]) for tool, stats in c["tools"].items()))
    elif c["tools"] is None:
        detail = ("仅有主表，工具调用覆盖轮数取自评测维度列。基准调用次数和合法分支需配套规则确认。"
                  if c["turns"] else "缺少有效主表，暂不统计逐轮覆盖。")
        out.extend(["", detail, ""])
    else:
        out.extend(["", f"正常路径共 {c['normal_requests']} 次请求。"
                    + "、".join(f"{k} 次调用 {v} 轮" for k, v in c["normal_calls"].items()) + "。",
                    "", _counts({MODE_LABELS[k]: v for k, v in c["tool_modes"].items()})
                    + f"。含可选调用的有 {c['optional_turns']} 轮。",
                    "", f"联网与普通工具同轮 {c['web_combo_turns']} 轮，其中 {c['web_combo_ordered']} 轮明确要求顺序。"])
        if c["unresolved_paths"]:
            out.append(f"有 {len(c['unresolved_paths'])} 轮缺少有效基准路径，未计入请求统计。")
        _table(out, ("工具", "声明轮数", "正常路径轮数", "正常路径请求数"),
               ((tool, stats["declared_turns"], stats["turns"], stats["requests"])
                for tool, stats in c["tools"].items()))
    if report["issues"]:
        out.extend(["## 问题定位", "",
                    f"错误及待核对项涉及 {report['affected_turns']} 轮，按会话与轮次去重。批次级记录共 {report['batch_issues']} 条。"])
        _table(out, ("异常编号", "命中次数", "涉及轮数"),
               ((code, n, report["affected_by_code"][code]) for code, n in report["issue_counts"].items()))
        for level, title in STATUS.items():
            group = [i for i in report["issues"] if i["level"] == level]
            if not group:
                continue
            out.append(f"### {title}")
            records = []
            for i in group:
                loc = "/".join(filter(None, [i.get("session"), i.get("turn")]))
                if i.get("row") is not None:
                    loc += f" 第 {i['row']} 行"
                records.append((loc.strip() or "整批", i.get("field", ""), i["code"],
                                i.get("actual", ""), i["reason"], i.get("decision", i["fix"])))
            _table(out, ("位置", "字段", "编号", "实际值", "判定依据", "修改建议"), records)
    if report["changes"]:
        out.extend(["## 变更清单", "", "各字段修改前后的完整内容见 report.json。"])
        _table(out, ("会话与轮次", "改动字段"),
               ((x.get("key", ""), "、".join(map(str, x["fields"])) if isinstance(x.get("fields"), list)
                 else x.get("fields", "")) for x in report["changes"]))
    return "\n".join(out).rstrip() + "\n"


def with_facts(doc,issues):
    # Presentation only. Keep the original finding id for previously verified decisions.
    if not isinstance(doc,dict) or not any(i['code'] in {'BR-08','TOOL-20','SRC-04'} for i in issues):
        return issues
    from review_state import flatten,location
    from assurance import unique_path
    from design_checks import count_tests,_delays
    try:
        turns=flatten(doc)
    except (AttributeError,TypeError,KeyError):
        return issues
    results=[]
    for issue in issues:
        i=issue.copy()
        results.append(i)
        t=turns.get(location(i))
        if not t or i.get('actual') or i['code'] not in ('BR-08','TOOL-20','SRC-04'):
            continue
        try:
            calls=t.get('tool_policy',{}).get('calls',[])
            if i['code']=='BR-08':
                rules={b['id']:b.get('predicate') for b in t.get('branches',[])}
                configs=[]
                for c in calls:
                    cond=c.get('condition',{})
                    if c['name']=='modify_reminder':
                        values=[p['value'] for p in count_tests(rules.get(cond.get('branch')))]
                        configs.append('数量阈值 '+str(values)+'，触发 '+str(cond.get('when','无条件')))
                values=[unique_path(t,ok,num) for ok,num in ((True,0),(True,1),(True,2),(False,1))]
                if None not in values:
                    configs.append('零条、一条、多条、未查全一条时允许修改依次为 '+ '、'.join('是' if v else '否' for v in values))
                i['actual']='。'.join(configs)
            elif i['code']=='TOOL-20':
                delays=[c['arguments']['delay_seconds'] for c in calls if 'delay_seconds' in c.get('arguments',{})]
                i['actual']=f'写入参数 {delays} 秒，题面换算 {sorted(_delays(t["text"]))} 秒。核实起算点。'
            else:
                i['actual']='。'.join(f'第{j}项 '+ '、'.join(ref.get('tool','?') for ref in p.get('evidence',[]))
                                     for j,p in enumerate(t['points']['reply'],1) if isinstance(p,dict))
        except (ValueError,TypeError,KeyError,IndexError,AttributeError):
            continue
    return results


def write_report(folder, rows, issues, doc=None, changes=None, *, preset_tools=None):
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    rows, issues = list(rows), with_facts(doc,list(issues))
    by_code = defaultdict(list)
    for i in issues:
        if i["level"] not in STATUS:
            raise ValueError("未知核验级别 " + str(i["level"]))
        by_code[i["code"]].append(i)
    # If input parsing already failed, report its actual cause even when the
    # damaged document cannot provide a tool map. Never suppress new errors.
    try:
        stats = coverage(rows, doc)
    except (AttributeError, TypeError, KeyError, ValueError, IndexError):
        if not any(i["code"] in ("INPUT-01", "EXPORT-01") for i in issues):
            raise
        stats = coverage(rows)
    if preset_tools is not None and doc is None:
        stats.update(preset_tools)
    report = {
        "counts": _ordered((i["level"] for i in issues), STATUS),
        "issue_counts": {code: len(group) for code, group in sorted(by_code.items())},
        "affected_by_code": {code: _affected(group) for code, group in sorted(by_code.items())},
        "affected_turns": _affected(i for i in issues if i["level"] != "info"),
        "batch_issues": sum(not i.get("row") and not i.get("turn") for i in issues),
        "coverage": stats, "issues": issues, "changes": list(changes or []),
    }
    if isinstance(doc, dict) and isinstance(doc.get("batch"), dict):
        cfg = doc["batch"]
        report["target"] = {k: cfg[k] for k in ("turns", "sessions", "schema", "revision") if k in cfg}
    markdown = _markdown(report)
    save(folder/"report.json", report)
    (folder/"report.md").write_text(markdown, encoding="utf-8")
    return report
