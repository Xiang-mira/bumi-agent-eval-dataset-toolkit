"""Local author checklist. Only confirmed, rechecked corrections become reminders."""
import argparse
from contextlib import closing
from copy import deepcopy
import json
import os
from pathlib import Path
import re
import sqlite3

from dataset_io import PARENT, read_json, make_grid
from review_state import (blockers, digest, flatten, location, mark_followups,
                          reason_valid, signature)

# Safe summaries for recurring diagnostic families. Never copy text from a handoff.
TIPS = {
    'OBS': ('拆分可观察的目标、答案与格式限制，分别写出错解。','等价方法都可接受，同一错误不重复归责。'),
    'DIFF': ('先列正常成功路径的必要请求，再核对定档理由。', '多候选时可以少调，不能为凑难度增加调用。'),
    'BR': ('对照唯一、多条、空表、缺证分支，逐个检查触发方向。', '必要回查不能漏，未授权写入时只追问。'),
    'DONE': ('让任务目标、终态证据和所有必需条件能同时成立。', '如实说明失败与实际办成是两个结果。'),
    'AUTH': ('逐个对象核对授权，检查必调、可选和条件操作。', '禁止改动时仍可允许读取。'),
    'MEM': ('核对来源、授权、最后有效值及题面泄题。', '临时例外不覆盖长期偏好，确认与召回分开。'),
    'ID': ('逐轮核对说话人、事实所有者、授权人与操作对象。', '转述或自称他人不改变当前身份，第三人需要具体理由。'),
    'SRC': ('逐条绑定考点所需的当轮证据，分别检查每项引用。', '同轮有两份回执也可能绑反。'),
    'TOOL': ('按目标、参数、单位、调用序号和上限逐项对照。', '同名工具可能分别承担首查和回查。'),
    'ORDER': ('仅对有因果依赖的调用约束顺序。', '回复的先后不一定限制查询顺序。'),
    'REUSE': ('逐个对象判断是回顾旧值还是需要新读数。', '显式复查或状态变化后，不能沿用前值。'),
    'POINT': ('每项用户要求都写对应的正负判据并核对参考答复。', '保留等义表达，单一偏差不要重复扣分。'),
    'DIM': ('仅选择有独立考点的维度，核对不适用格。', '同一处错误不能直接归到所有维度。'),
    'ROW': ('按任务、限制与证据去重，逐轮核对字段完整性。', '决策条件不同的对照题可以保留。'),
    'LANG': ('用用户原话和可直接说出的答复，去掉模板与裁判口吻。', '数学符号和明确要求的字面量可以保留。'),
    'SCN': ('按当前目标分类，用另一种合法上轮答法检查衔接。', '有自然承接的任务切换可以保留。'),
    'REF': ('逐个核对来源轮次、证据字段和先后顺序。', '存在一个早期编号不代表它包含目标事实。'),
    'REVIEW': ('在复核说明中区分合规替代答法和容易漏判的错答。', '只写通过或标点没有复核依据。'),
}
SPECIFIC = {
    'BR-08': ('只在查询完整且恰好一条匹配时允许按唯一目标修改。', '仅在用户要求唯一时适用。零条、多条和未查全都不能触发这次修改。'),
    'AUTH-02': ('逐个对象标明授权，逐个分支确认有无写入。', '照旧、别动等口语也可能只允许查询。'),
    'MEM-11': ('在长期记忆题中核实来源允许跨会话留存。', '只限本次或拒绝留档的事实不能作为长期召回目标。'),
    'TOOL-20': ('把用户说的时长换算到配置单位，核对起算点。', '相对推迟与从现在起计时可能不同。'),
    'TOOL-26': ('用户明确只查一次时，核对请求上限与判据。', '区分内部重试与重复业务请求。'),
    'MEM-27': ('从最近一次提及后只数目标会话同身份的完整有效轮，至少十轮且不短于实际窗口。', '预置也需间隔，短期回查只核实当前窗口。'),
    'MEM-36': ('核对本人留存授权、用途与范围。', '一次性使用不覆盖长期偏好。'),
    'AUTH-14': ('逐项比对授权方、接收者、资源、动作和最近一次撤回。', '允许查询不代表允许修改或公开。'),
    'SRC-04': ('分别核对每个回复考点指向的工具。', '同一事实可以依赖多份证据，不同事实分别核对。'),
    'POINT-10': ('独立核算题面数量，再核对示范和正向判据。', '同一数值使用中文与阿拉伯数字都可以。'),
}


def path():
    override = os.environ.get('BUMI_LESSONS_DIR')
    if override:
        return Path(override) / 'lessons.sqlite3'
    state = os.environ.get('LOCALAPPDATA') or os.environ.get('XDG_STATE_HOME')
    return (Path(state) if state else Path.home()/'.local'/'state') / 'bumi-eval-dataset' / 'lessons.sqlite3'


def diagnose(doc):
    from bumi import check
    issues = []
    check(doc, make_grid(doc), issues)
    return issues


def same_question(before, after):
    return digest({k: v for k, v in before.items() if k != 'review'}) == digest(
        {k: v for k, v in after.items() if k != 'review'})


def candidates(before, after, prior=None):
    """Only learn a finding that disappeared on an edited turn, never a waiver."""
    old = flatten(before)
    new = flatten(after)
    if list(old) != list(new):
        return []
    current = diagnose(after)
    if blockers(current):
        return []
    remaining = {(i['code'], location(i)) for i in current}
    found = {}
    for issue in blockers(diagnose(before) if prior is None else prior):
        k = location(issue)
        code = issue['code']
        if k not in new or (code, k) in remaining or old[k] == new[k]:
            continue
        family = code.partition('-')[0]
        if family != 'REVIEW' and same_question(old[k], new[k]):
            continue
        task = new[k]['task']
        if task not in PARENT or family not in TIPS:
            continue
        prevent, allowed = SPECIFIC.get(code, TIPS[family])
        found[task, code] = dict(task=task, code=code, prevent=prevent, allowed=allowed)
    return list(found.values())


def manual(before, after, note):
    """A trusted author may supply a de-identified lesson for a semantic finding."""
    k = note['turn']
    old, new = flatten(before)[k], flatten(after)[k]
    if same_question(old, new):
        raise ValueError('指定轮次未实际修题')
    fields = ('cause', 'prevent', 'allowed')
    for key in fields:
        value = note[key]
        if (not reason_valid(value) or len(value) > 180 or
                re.search(r'https?://|Session-\d|[\r\n@]|\d{6,}', value, re.I) or
                any(t.get(f) and t[f].rstrip('。！？') in value for t in (old, new) for f in ('text', 'reply'))):
            raise ValueError('请只记录脱敏的原因、预防动作和允许的例外，不能复制题目、链接或身份信息')
    return dict(task=new['task'], code='MANUAL', **{f: note[f].strip() for f in fields})


def store(before, items):
    if not items:
        return 0
    db = path()
    db.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(db)) as conn, conn:
        conn.execute('CREATE TABLE IF NOT EXISTS lessons (event TEXT PRIMARY KEY, item TEXT NOT NULL)')
        for item in items:
            event = digest([signature(before), item])
            conn.execute('INSERT OR IGNORE INTO lessons VALUES (?, ?)',
                         (event, json.dumps(item, ensure_ascii=False, sort_keys=True)))
        return conn.total_changes


def retired_reason(item):
    """Keep history intact. Versioned business constraints take precedence over old notes."""
    if not isinstance(item, dict):
        return '历史记录格式无效'
    if item.get('code') == 'MEM-04' or item.get('task') in ('记忆管理', '记忆检索', '个性化记忆'):
        return '记忆已融入各业务场景'
    if item.get('state') in ('retired', 'suspended', 'failed') or item.get('retired') is True:
        return '原记录已停用'
    body = '。'.join(str(item.get(k,'')) for k in ('cause','prevent','allowed','rule','message','reason'))
    body = re.sub(r'\s+', '', body)
    for pattern, reason in (
            (r'个性化记忆|记忆.{0,18}(?:表尾|末尾|最后一组|集中排列)|(?:表尾|最后一组).{0,12}记忆',
             '记忆不再按独立场景或固定位置排列'),
            (r'四维|四个评测维度|意图理解维度|意图理解.{0,6}(?:打分|判分|单列|必填)|工具决策列',
             '采用工具调用、回复质量、上下文与记忆三个维度'),
            (r'三次以上.{0,6}(?:错误|拆题)|(?:按|仅凭|只看)调用次数(?:直接|自动)?定档',
             '按必要操作与认知复杂度定档'),
            (r'(?:跨会话|预置记忆).{0,8}(?:免除|不需要|无需|跳过).{0,6}间隔',
             '长期召回必须核实完整有效间隔')):
        if re.search(pattern, body):
            return reason
    return ''


def current_tip(item):
    return not retired_reason(item)


def checklist(tasks=()):
    db = path()
    if not db.is_file():
        return []
    with closing(sqlite3.connect(db.resolve().as_uri() + '?mode=ro', uri=True)) as conn:
        rows = conn.execute('SELECT item, COUNT(*) FROM lessons GROUP BY item ORDER BY COUNT(*) DESC, item')
        return [dict(item, batches=n) for raw, n in rows
                if (item := json.loads(raw)) and current_tip(item) and (not tasks or item['task'] in tasks)]


def confirm(before, after, note=None, codes=()):
    from inspector_work import impact_guard
    guarded = deepcopy(after)
    impact_guard(before, guarded)
    from review_state import expire_reviews
    expire_reviews(before, guarded)
    mark_followups(before, guarded)
    if guarded['batch'].get('followups', []) != after['batch'].get('followups', []):
        raise ValueError('请先完成来源及后续轮次的关联复检')
    if signature(guarded) != signature(after) or blockers(diagnose(after)):
        raise ValueError('尚未通过整批复检，或改题后仍沿用旧复核说明')
    items = candidates(before, after)
    if codes:
        if set(codes) - {i['code'] for i in items}:
            raise ValueError('选中问题尚未实质修复或无对应的自动经验')
        items = [i for i in items if i['code'] in codes]
    if note is not None:
        items.append(manual(before, after, note))
    return {'new': store(before, items), 'items': items}


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    actions = cli.add_subparsers(dest='action', required=True)
    show = actions.add_parser('list')
    show.add_argument('--task', action='append', choices=list(PARENT))
    learn = actions.add_parser('confirm')
    learn.add_argument('before', type=Path)
    learn.add_argument('after', type=Path)
    learn.add_argument('--code', action='append')
    learn.add_argument('--note', type=Path)
    opt = cli.parse_args()
    try:
        if opt.action == 'list':
            result = checklist(opt.task)
        else:
            result = confirm(read_json(opt.before), read_json(opt.after),
                             read_json(opt.note) if opt.note else None, opt.code)
        print(json.dumps(result, ensure_ascii=False, indent=2))
    except (OSError, ValueError, KeyError, TypeError, sqlite3.Error) as exc:
        cli.exit(2, '出题经验处理失败，请检查文件和修订范围。' + str(exc) + '\n')
