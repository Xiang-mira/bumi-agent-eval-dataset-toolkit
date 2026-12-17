"""Bind the dynamic request identifier to observed arguments, never invent a value."""
import re

from check_dependencies import policy, tool_names
from dataset_io import point


_TOOL = 'create_reminder'
_DYNAMIC = re.compile(r'(?:request_id|请求(?:标识|编号|号)|防重标识|幂等键)'
                      r'[^。；\n]{0,40}(?:非空|唯一|动态|防重|幂等|新生成|本次生成|不得复用|不重复)'
                      r'|(?:非空|唯一|动态|防重|幂等|新生成|本次生成)[的有效]{0,3}request_id', re.I)
_CONFLICT = re.compile(r'(?:request_id|请求(?:标识|编号|号)|幂等键)(?:[，、：:\s]|为|是|应|可以|必须|须|需)*'
                       r'(?:固定|指定|可选|可省|省略|无须|不传|为空|沿用|复用|缺省|["“‘「]|[A-Za-z0-9_-]{2,})'
                       r'|(?:可省略|不传|无需|省略|固定|复用|不要求)[的\s]*request_id', re.I)


def _available(case, name):
    """Avoid legitimizing an existing dangling reference as a side effect."""
    checks = case.get('completion', {})
    if isinstance(checks, dict) and name in checks.get('required_checks', []):
        return False
    for turn in case['turns']:
        for field in ('tool_score_groups', 'tool_semantics', 'branches'):
            for entry in turn.get(field, []):
                if entry.get('id') == name or name in entry.get('semantic_ids', []):
                    return False
        for entries in turn.get('points', {}).values():
            if any(isinstance(q, dict) and q.get('id') == name for q in entries):
                return False
    return True


def assemble(case, counts):
    """Only for a fresh private draft, after group and standard-check expansion."""
    matches = [(n,t,i,c) for n,t in enumerate(case['turns'],1)
               for i,c in enumerate(policy(t).get('calls', [])) if c.get('name') == _TOOL]
    if len(matches) != 1:
        return
    n, turn, index, call = matches[0]
    args = call.get('arguments')
    if (policy(turn).get('mode') != 'required' or not isinstance(args,dict) or
            call.get('optional') is not None and call.get('optional') is not False or
            'condition' in call or call.get('max_calls',1) != 1 or
            turn.get('tool_semantics',[]) != []):
        return
    marker = args.get('request_id')
    explicit = isinstance(marker,dict) and set(marker)=={'$dynamic'} and marker['$dynamic'] is True
    if 'request_id' in args and not explicit:
        return
    clauses = turn.get('points',{}).get('tools',[])
    groups = turn.get('tool_score_groups')
    if 'tool_score_groups' not in turn and len(clauses)==len(policy(turn)['calls'])==1:
        group_id = f'create_group_{n}'
        if not _available(case, group_id):
            return
        groups = [dict(id=group_id, calls=[0], source=dict(number=1),
                       requirement=point(clauses[0])['yes'], semantic_ids=[])]
    if not isinstance(groups,list):
        return
    targets = [g for g in groups if not g.get('reference_only') and index in g.get('calls',[])]
    if len(targets) != 1:
        return
    group = targets[0]
    number = group.get('source',{}).get('number')
    if (type(number) is not int or not 1 <= number <= len(clauses) or group.get('calls') != [index]
            or group.get('semantic_ids') != []):
        return
    clause = point(clauses[number-1])
    yes = clause.get('yes')
    if (not isinstance(yes,str) or tool_names(yes) != {_TOOL} or 'condition' in clause or
            _CONFLICT.search(yes) or not (explicit or _DYNAMIC.search(yes))):
        return
    ident = f'create_identity_{n}'
    if not _available(case, ident):
        return
    requirement = ('只核对此次创建参数 request_id 为 1 至 128 字符的非空文本，作为本次逻辑请求的防重标识。'
                   '不限定具体值，不凭未提供的历史推断复用。')
    args.pop('request_id',None)
    turn['tool_semantics'] = [dict(id=ident, tool=_TOOL, fields=['request_id'], expected_call=index,
                                   requirement=requirement, evidence=[])]
    group['semantic_ids'] = [ident]
    turn['tool_score_groups'] = groups
    completion = case.get('completion')
    checks = completion.get('required_checks') if isinstance(completion,dict) else None
    if isinstance(checks,list) and (f'auto_tools_{n}' in checks or f'auto_args_{n}' in checks):
        checks.append(ident)
    counts['reminder_identity'] += 1
