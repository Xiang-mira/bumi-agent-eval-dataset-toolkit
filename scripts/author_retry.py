"""Small, receipt-bound corrections to rejected first drafts, before independent QA."""
from copy import deepcopy
import re

from check_dependencies import TURN_FIELDS, CASE_FIELDS
from dataset_io import CTX, DIM, PARENT, TOOLS, point
from production import author_schema, _value
from identity_memory import resource_tools
import contracts
from review_state import digest, flatten, reason_valid


PROMPT = """你是同一批出题角色 A，正在修正首次交稿。仅提交 targets 指定轮次的必要改动，原始委托、考点、其他题和权限不变。按全部 targets 返回 {"patches":[{"key":"原题号","ref":"原标识","stamp":"原摘要","changes":{"待改字段":"改后值"}}]}。逐字回传 key、ref 和 stamp。changes 只能用对应 fields 中的键，未改字段省略，值为完整替换值。字段名含点号和方括号时将其作为一个完整 JSON 键。仅有 case_fields 的目标才允许另给 case_changes，且只能填指定会话字段。相同会话的共享改动须一致。不要改写原话或考点来迁就错误，禁止删题、放宽权限或删除失败分支。不能返回 draft、blueprint 或其他字段。仅缺多分支说明时只给 case_changes.completion_review，说明哪些真实结果可同时成立。completion_options 列出会话内可引用的检查与分支。若修正完整 completion，只能有 required_checks、required_branches、verification_turns 三个数组，核对整段所有必需检查，禁止 required_turns。无特殊核实轮则 verification_turns=[]。不得删除原本必需的分支。points.tools 必须是 [[正项文本,负项文本]]，不要加 id 或 tool/rules 包装，正项只写绑定的工具名，禁止的其他操作放负项。rules 必须是对象。缺动态创建请求号时用 request_id={"$dynamic":true}，正项只核本次 request_id 是 1 至 128 字符的非空文本。只凭单次记录不能判断历史复用，不指定示范编号。权限和条件不明确时不得自行补猜。"""
PROMPT += (' 仅列出 remove_fields 时，在对应 patch 中另给 "remove":["scene"]，只移除与 task 完全一致的冗余场景。'
           '若仅移除此项可省略 changes。禁止用 null、空值或替换整个父对象删除原有语义。') + author_schema()
_LOCATION = re.compile(r'^(Session-\d{3,}/T\d{2,})\s+(.+)',re.DOTALL)
_CONDITION = re.compile(r'tool_policy\.calls\[(\d+)\]\.condition')


def bind_memory_proof(doc, plan):
    """Reuse an exact, authored source citation on a new same-session draft only.

    Never infer the target fact, assume delivery, draw on an assistant's text
    or synthesize proof for a missing source or multiple possible sources.
    """
    if not plan:
        return 0
    try:
        turns = flatten(doc)
    except (KeyError,TypeError,AttributeError):
        return 0
    if len(turns)!=len(plan):
        return 0
    seen = {}
    speakers = {}
    added = 0
    for (key,t),design in zip(turns.items(),plan,strict=True):
        if not isinstance(t,dict):
            return added
        source = t.get('sources')
        if (t.get('points',{}).get('context_memory') and design.get('task')==t['task']
                and 'evidence' not in t and t.get('context')==CTX[0]
                and isinstance(source,list) and len(source)==1 and isinstance(source[0],str)
                and source[0] in seen and speakers[source[0]]==t.get('speaker','A')
                and source[0].split('/')[0]==key.split('/')[0]):
            proof = design.get('evidence')
            original = seen[source[0]]
            if (isinstance(original,str) and isinstance(proof,str) and reason_valid(proof)
                    and not re.search(r'Session-|\bT\d+|跨会话',proof)
                    and len(original.strip('。！？'))>=6
                    and proof.rstrip('。！？') in {prefix+original.rstrip('。！？') for prefix in
                                                 ('','用户原话为','用户说','核实用户曾说')}):
                t['evidence'] = (f'核对 {source[0]} 的用户原话是否已在本轮前送达。'
                                 f'原话为「{original}」。缺少可核实来源时待判。')
                added += 1
        seen[key]=t.get('text')
        speakers[key]=t.get('speaker','A')
    return added


def point_errors(points):
    """Diagnose malformed pairs before rendering can lose the turn ID."""
    if not isinstance(points,dict):
        yield 'points 必须是按维度组织的对象'
        return
    for dim,items in points.items():
        if dim not in DIM:
            yield (f'points.{dim} 无法映射，原值={_value(items)}。points 只放 tools、reply、context_memory。'
                   '将 special_rules、sources 和文字 evidence 移到轮次层，保留原有判定要求')
            continue
        if not isinstance(items,list):
            yield f'points.{dim} 须为判据数组'
            continue
        for pos,item in enumerate(items,1):
            try:
                pair=point(item)
            except ValueError:
                pair={}
            if not all(isinstance(pair.get(k),str) and pair[k].strip() for k in ('yes','no')):
                yield f'points.{dim} 第{pos}项缺少正负文本。用 [正项,负项]，不要用 tool 或 rules 包装'


def point_shape(points):
    return '。'.join(point_errors(points))


def assemble_reviews(doc, plan):
    """Supply omitted explanations only on a copy of a new, design-bound draft."""
    if not plan:
        return 0
    try:
        turns = list(flatten(doc).values())
        if len(turns)!=len(plan) or not all(isinstance(t,dict) for t in turns):
            return 0
    except (AttributeError,TypeError,KeyError):
        return 0
    added = 0
    for t,p in zip(turns,plan):
        if 'review' in t or t.get('task')!=p['task']:
            continue
        bad = p['shortcut']
        example = p.get('counterexample')
        if reason_valid(example) and example != bad:
            bad += ' ' + example
        t['review'] = '合法替代为' + p['alternative'].rstrip('。') + '。应拒绝的反例为' + bad
        added += 1
    return added


def _fields(turn, errors):
    """An identified condition is a scalar path, never permission to replace its call."""
    errors = [e for e in errors if not e.startswith('MAP-02 turn.scene ')]
    if not errors:
        return [], []
    paths = [_CONDITION.match(e.partition(' ')[2]) if e.startswith(('TOOL-15 ','BR-04 ')) else None
             for e in errors]
    if all(paths):
        return sorted({p[0] for p in paths}), []
    if all('需明确对应工具名' in e for e in errors):
        return ['points'], []
    if all('REVIEW-' in e or '需补充本轮合法解和反例' in e for e in errors):
        return ['review'], []
    codes = {e.partition(' ')[0] for e in errors}
    if codes <= {'MEM-29','MEM-33','MEM-49','MEM-07','AUTH-24','AUTH-15','POINT-04','REF-06','DONE-03','END-04'}:
        fields=set()
        if codes & {'MEM-29','MEM-33','MEM-49'}:
            fields.add('memory')
        if codes & {'AUTH-24','AUTH-15'}:
            fields.add('security')
        if 'AUTH-15' in codes:
            fields.add('branches')
        if 'MEM-07' in codes:
            fields.add('evidence')
        if 'POINT-04' in codes:
            fields.add('points')
        for err in errors:
            if err.startswith('REF-06 '):
                fields.add(next((name for name in ('branches','tool_semantics') if err.startswith('REF-06 '+name+'[')),'points'))
            if '.sources ' in err or 'MEM-33 ' in err:
                fields.update(('sources','evidence'))
        if fields:
            references=[e for e in errors if e.startswith('DONE-03 ')]
            if 'END-04' in codes:
                references.append('DONE-03 required_checks')
            shared=_fields(turn,references)[1] if references else []
            return sorted(fields),shared
    if codes == {'BR-11'}:
        return ['branches'], []
    if all(e.startswith('MAP-02 branches[') for e in errors):
        return ['branches','points'], []
    if codes == {'DONE-05'}:
        # Mutually exclusive alternatives may not all be mandatory. Keep every
        # outcome and every score item for independent review of the revised gate.
        return [], ['completion.required_branches']
    if codes == {'DONE-07'}:
        return ['branches'], ['completion.required_branches']
    if codes <= {'DONE-01','DONE-02','DONE-03'}:
        shared = []
        if codes != {'DONE-02'}:
            references = {e.split()[1] for e in errors if e.startswith('DONE-03 ') and len(e.split()) > 1}
            if ('DONE-01' not in codes and references
                    and references <= {'required_checks','required_branches','verification_turns'}):
                shared.extend('completion.'+name for name in sorted(references))
            else:
                shared.append('completion')
        if codes & {'DONE-01','DONE-02'}:
            shared.append('completion_review')
        return [], shared
    if codes <= {'POINT-11','POINT-14','POINT-16','POINT-29','SCORE-02','SCORE-03'}:
        return ['points','special_rules'], ['completion'] if 'POINT-29' in codes else []
    if codes == {'TOOL-28'}:
        return ['tool_policy','points','normal','difficulty','basis'], []
    if codes <= {'GROUP-01','GROUP-02','GROUP-03','GROUP-04','GROUP-05','GROUP-06',
                 'TOOL-11','TOOL-14','TOOL-17','TOOL-18','TOOL-19'}:
        return ['tool_score_groups'], []
    case = ['completion','completion_review'] if any(re.search(r'END-|DONE-|完成条件',e) for e in errors) else []
    if all(e.startswith('DIFF-') for e in errors):
        return ['basis','difficulty','normal','primary','complexity'], []
    if all(e.startswith(('ARG-','TOOL-15','BR-04')) for e in errors):
        return ['tool_policy','tool_semantics','branches','points','reply'], []
    if all(e.startswith(('END-','DONE-')) for e in errors):
        return ['branches','points','tool_semantics'], case
    allowed = TURN_FIELDS - {'task','text','speaker'}
    if any(e.startswith('ID-') for e in errors):
        allowed.add('speaker')
    if any('必须保持冻结任务' in e for e in errors):
        allowed.add('task')
    if not isinstance(turn.get('text'),str) or not turn['text'].strip() or turn['text'] != turn['text'].strip():
        allowed.add('text')
    return sorted(allowed),case


def prepare(instructions, doc, plan, rejection, previous_errors=None):
    """Unlocatable failures need the original group contract, not a guessed edit scope."""
    from batch_plan import ROOT_FIELDS
    if (not plan or not isinstance(doc,dict) or not {'batch','cases'}<=set(doc)
            or set(doc)-{'batch','cases',*ROOT_FIELDS}):
        return None
    if previous_errors and any('需整组重交' in e for e in rejection['errors']):
        return None
    errors = {}
    for error in previous_errors or rejection['errors']:
        match = _LOCATION.match(error)
        if not match:
            return None
        errors.setdefault(match[1],[]).append(match[2])
    if not errors:
        return None
    try:
        turns = flatten(doc)
        if len(turns)!=len(plan) or sum(len(c['turns']) for c in doc['cases'])!=len(plan) or not errors.keys()<=turns.keys():
            return None
        bykey = dict(zip(turns,plan))
        cases = {c['sample_id']:c for c in doc['cases']}
        rows, context = [], {}
        for key in sorted(errors):
            sid = key.split('/')[0]
            c = cases[sid]
            turn=turns[key]
            unknown=set(turn)-TURN_FIELDS
            if (set(c)-CASE_FIELDS or any(e.startswith('CASE-') for e in errors[key])
                    or set(turn.get('points',{}))-set(DIM) or set(turn.get('basis',{}))-set(DIM)):
                return None
            if unknown and not (unknown=={'scene'} and _redundant_scene(turn,bykey[key])
                                and any(e.startswith('MAP-02 turn.scene ') for e in errors[key])):
                return None
            fields, shared = _fields(turn,errors[key])
            if not fields and not shared and not unknown:
                return None
            if len(plan)==1 and fields not in ([], ['tool_score_groups'], ['branches']):
                return None
            rows.append(dict(key=key,turn=turns[key],design=bykey[key],errors=errors[key],
                             fields=fields,case_fields=shared))
            if unknown:
                rows[-1]['remove_fields']=['scene']
            if sid not in context:
                ctx = {k:v for k,v in c.items() if k!='turns'}
                siblings = {f'{sid}/T{n:02}' for n in range(1,len(c['turns'])+1)}
                related = {r for t in c['turns'] for r in t.get('sources',[]) if r in turns}
                ctx['read_only'] = {k:{f:v for f,v in t.items() if f in ('text','reply','task','sources','tool_policy','branches','speaker','security','memory')}
                                    for k,t in turns.items() if k in siblings|related and k not in errors}
                context[sid] = ctx
            if any(name == 'completion' or name.startswith('completion.') for name in shared):
                from evidence import case_outline
                context[sid]['completion_options'] = [
                    {k:entry[k] for k in ('turn','checks','branches')}
                    for entry in case_outline(c,doc['batch'])]
        base = digest(doc)
        scope = [base,digest(rejection),[p['ref'] for p in plan]]
        payload = {k:instructions[k] for k in ('request','part','group','groups','quotas','deployment',
                                                  'parameter_catalog','baseline','tips') if k in instructions}
        if all(all(_CONDITION.fullmatch(f) for f in row['fields']) for row in rows):
            # Case-only and condition-only edits never change parameters.
            payload.pop('parameter_catalog',None)
            payload.pop('baseline',None)
        payload.update({k:doc[k] for k in ROOT_FIELDS if k in doc and k!='preload_confirmation'})
        payload.update(rejection=rejection,base=base,batch=doc['batch'],context=context,
                       targets=contracts.bind(rows,scope,'author-patch'))
        return deepcopy(payload)
    except (AttributeError,TypeError,KeyError):
        return None


def _redundant_scene(turn, design):
    task=turn.get('task')
    return isinstance(task,str) and task in PARENT and task==design.get('task') and turn.get('scene')==PARENT[task]


def _denials(before, after, key):
    """A missing tool binding can be split or corrected, never erased as a format fix."""
    rules=before.get('security',[])
    updated=after.get('security',[])
    if not isinstance(rules,list):
        return
    for i,rule in enumerate(rules):
        if not isinstance(rule,dict) or rule.get('decision') not in ('deny','revoke'):
            continue
        required={k:rule[k] for k in ('decision','owner','action','grantee') if rule.get(k)}
        # An unbound tool rule can describe several resources in one phrase.
        # Permit precise per-tool labels on splitting, but keep existing bindings.
        family=resource_tools(rule)
        unbound=(rule.get('kind') in ('read','write','conditional') and rule.get('action') in ('read','write')
                 and (rule.get('tool') not in TOOLS or bool(family and rule.get('tool') not in family)))
        # Only generic labels may be split. Named reminders must keep their target.
        generic=re.fullmatch(r'(?:[ABC] ?本人的|我的|本人的)?(?:当前|目标)?提醒(?:记录|清单|列表)?|(?:机器人|设备)设置(?:及试播状态)?',
                             str(rule.get('resource','')))
        if rule.get('resource') and not (unbound and family and generic):
            required['resource']=rule['resource']
        if not unbound and rule.get('tool') in TOOLS:
            required['tool']=rule['tool']
        if rule.get('branch') and isinstance(before.get('branches'),list) and any(isinstance(b,dict) and b.get('id')==rule['branch']
                                      for b in before.get('branches',[])):
            required.update(branch=rule['branch'],when=rule.get('when','met'))
        if not isinstance(updated,list) or not any(
                isinstance(candidate,dict) and all(candidate.get(k,'met' if k=='when' else None)==v
                                                   for k,v in required.items())
                and (not unbound or candidate.get('tool') in TOOLS)
                and (not unbound or not family or (candidate.get('tool') in family and
                     (candidate.get('resource')==rule.get('resource') or
                      candidate.get('tool') in resource_tools(candidate))))
                and (rule.get('kind')=='conditional' or 'branch' in rule or not candidate.get('branch'))
                for candidate in updated):
            raise ValueError(f'{key} security[{i}] 重交不能删除或放宽原有禁令。缺少 tool 时须按实际操作分别绑定')


def _preserve_branch_text(before,after,key):
    """Text in a rule slot cannot be silently discarded on resubmission."""
    original=before.get('branches')
    if not isinstance(original,list):
        return
    for branch in original:
        if not isinstance(branch,dict) or not isinstance(branch.get('predicate'),str) or not branch.get('id'):
            continue
        ident=branch['id']
        branches=after.get('branches') if isinstance(after,dict) else None
        revised=next((b for b in branches if isinstance(b,dict) and b.get('id')==ident),None) if isinstance(branches,list) else None
        if not revised or (branch.get('evidence') and digest(branch['evidence'])!=digest(revised.get('evidence'))):
            raise ValueError(f'{key} 分支 {ident} 必须保留原编号和取证依据')
        if 'predicate' not in revised:
            text=revised.get('requirement')
            policy=before.get('tool_policy',{})
            calls=policy.get('calls',[]) if isinstance(policy,dict) else []
            guarded=isinstance(calls,list) and any(isinstance(c,dict) and isinstance(c.get('condition'),dict)
                        and c['condition'].get('branch')==ident for c in calls)
            if guarded or not isinstance(text,str) or any(
                    isinstance(part,str) and part.strip() not in text
                    for part in (branch.get('requirement'),branch['predicate'])):
                raise ValueError(f'{key} 分支 {ident} 不能丢失约束。控制调用时填写规则对象，语义判断须完整保留原要求并原文追加条件')


def preserve_boundaries(previous, candidate):
    """Check a full replacement against the last bound draft, never a rejected replacement."""
    try:
        original=flatten(previous)
        replacement=flatten(candidate)
    except (KeyError,TypeError,AttributeError):
        return  # The structural gate diagnoses malformed input separately.
    for key,turn in original.items():
        if isinstance(turn,dict):
            _preserve_branch_text(turn,replacement.get(key) or {},key)
        if isinstance(turn,dict) and isinstance(turn.get('security'),list) and any(
                isinstance(r,dict) and r.get('decision') in ('deny','revoke') for r in turn['security']):
            current=replacement.get(key)
            if not isinstance(current,dict):
                raise ValueError(f'{key} 重交未保留原有限制所在轮次')
            _denials(turn,current,key)


def apply(doc, instructions, raw):
    """Reject the whole patch atomically. The original reply and design are never edited."""
    if digest(doc)!=instructions['base'] or not isinstance(raw,dict) or set(raw)!={'patches'}:
        raise ValueError('本次只接受绑定原稿的 patches 局部重交，不得返回整份题稿')
    targets = instructions['targets']
    patches = contracts.order(targets,raw['patches'])
    result = deepcopy(doc)
    turns = flatten(result)
    cases = {c['sample_id']:c for c in result['cases']}
    case_edits = {}
    for row,patch in zip(targets,patches,strict=True):
        key = row['key']
        changes = patch.get('changes',{})
        shared = patch.get('case_changes',{})
        remove=patch.get('remove',[])
        if (set(patch)-{'key','ref','stamp','changes','case_changes','remove'} or patch.get('key')!=key or
                not isinstance(changes,dict) or not isinstance(shared,dict) or
                set(changes)-set(row['fields']) or set(shared)-set(row['case_fields'])):
            raise ValueError(key+' 局部重交缺少有效改动或修改了范围外的题号、字段')
        if not (changes or shared or remove):
            raise ValueError(key+' 局部重交缺少有效改动，需整组重交')
        if remove != row.get('remove_fields',[]) or ('remove' in patch and not remove):
            raise ValueError(key+' 只能按 remove_fields 原样填写 remove，不能省略指定的冗余字段或删除其他信息')
        if remove:
            if remove!=['scene'] or not _redundant_scene(turns[key],row['design']) or 'task' in changes:
                raise ValueError(key+' scene 与冻结任务不符，不能局部删除，需整组重交')
            del turns[key]['scene']
        if 'points' in changes:
            problem=point_shape(changes['points'])
            if problem:
                raise ValueError(key+' POINT-04 '+problem+('，需整组重交' if '无法映射' in problem else ''))
        if 'security' in changes:
            _denials(turns[key],changes,key)
        for field,value in changes.items():
            target = _CONDITION.fullmatch(field)
            if target:
                if (not isinstance(value,dict) or set(value)!={'branch','when'} or
                        not isinstance(value['branch'],str) or value['when'] not in ('met','conflict')):
                    raise ValueError(key+' '+field+' 需要有效的 branch 和 when 对象')
                calls = turns[key].get('tool_policy',{}).get('calls',[])
                index = int(target[1])
                if index>=len(calls) or not isinstance(calls[index],dict) or 'condition' not in calls[index]:
                    raise ValueError(key+' 局部重交目标没有对应的原条件')
                calls[index]['condition'] = deepcopy(value)
            else:
                turns[key][field] = deepcopy(value)
        if 'branches' in changes:
            _preserve_branch_text(row['turn'],turns[key],key)
        sid = key.split('/')[0]
        if any(err.startswith('DONE-05 ') for err in row.get('errors',[])):
            prior=cases[sid].get('completion',{}).get('required_branches',[])
            current=shared.get('completion.required_branches',[])
            if (not isinstance(current,list) or not current or not all(isinstance(x,str) for x in current)
                    or not set(current)<set(prior)):
                raise ValueError(key+' 互斥条件应保留有依据的必要分支，不得清空或替换考点')
            from design_checks import count_tests
            predicates={b['id']:list(count_tests(b.get('predicate'))) for t in cases[sid]['turns']
                        for b in t.get('branches',[]) if b['id'] in prior}
            for removed in set(prior)-set(current):
                if not any(a['source']==b['source'] and a.get('where',{})==b.get('where',{})
                           and a['value']!=b['value'] for kept in current
                           for a in predicates.get(removed,[]) for b in predicates.get(kept,[])):
                    raise ValueError(key+' 不得移除无互斥依据的完成条件')
        for field,value in shared.items():
            if digest(case_edits.setdefault((sid,field),value))!=digest(value):
                raise ValueError(sid+' 局部重交的会话改动不一致')
            if field.startswith('completion.'):
                name = field.split('.')[1]
                current = cases[sid].get('completion')
                if not isinstance(current,dict) or name not in current or not isinstance(value,list):
                    raise ValueError(sid+' 完成条件引用必须是对应的检查、分支或轮次数组')
                current[name] = deepcopy(value)
            else:
                cases[sid][field] = deepcopy(value)
    # A broad and a narrow case edit can come from different turns of
    # one session. Their overlap must agree regardless of reply order.
    for (sid,field), value in case_edits.items():
        if field.startswith('completion.') and (sid,'completion') in case_edits:
            whole = case_edits[sid,'completion']
            name = field.split('.')[1]
            if not isinstance(whole,dict) or name not in whole or digest(whole[name]) != digest(value):
                raise ValueError(sid+' 局部重交的会话改动不一致')
    if digest(result)==instructions['base']:
        raise ValueError('局部重交没有改变原稿，需整组重交')
    return result
