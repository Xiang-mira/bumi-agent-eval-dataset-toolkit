"""Small, receipt-bound corrections to rejected first drafts, before independent QA."""
from copy import deepcopy
import re

from check_dependencies import TURN_FIELDS
from dataset_io import CTX, point
import contracts
from review_state import digest, flatten, reason_valid


PROMPT = """你是同一批出题角色 A，正在修正首次交稿。仅提交 targets 指定轮次的必要改动，原始委托、考点、其他题和权限不变。按全部 targets 返回 {"patches":[{"key":"原题号","ref":"原标识","stamp":"原摘要","changes":{"待改字段":"改后值"}}]}。逐字回传 key、ref 和 stamp。changes 只能用对应 fields 中的键，未改字段省略，值为完整替换值。字段名含点号和方括号时将其作为一个完整 JSON 键。仅有 case_fields 的目标才允许另给 case_changes，且只能填指定会话字段。相同会话的共享改动须一致。不要改写原话或考点来迁就错误，禁止删题、放宽权限或删除失败分支。不能返回 draft、blueprint 或其他字段。仅缺多分支说明时只给 case_changes.completion_review，说明哪些真实结果可同时成立。completion_options 列出会话内可引用的检查与分支。若修正完整 completion，只能有 required_checks、required_branches、verification_turns 三个数组，核对整段所有必需检查，禁止 required_turns。无特殊核实轮则 verification_turns=[]。不得删除原本必需的分支。points.tools 必须是 [[正项文本,负项文本]]，不要加 id 或 tool/rules 包装，正项只写绑定的工具名，禁止的其他操作放负项。rules 必须是对象。缺动态创建请求号时用 request_id={"$dynamic":true}，正项只核本次 request_id 是 1 至 128 字符的非空文本。只凭单次记录不能判断历史复用，不指定示范编号。权限和条件不明确时不得自行补猜。"""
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


def point_shape(points):
    """Diagnose a malformed pair before rendering it can lose the turn ID."""
    if not isinstance(points,dict):
        return 'points 必须是按维度组织的对象'
    for dim,items in points.items():
        if not isinstance(items,list):
            return f'points.{dim} 须为判据数组'
        for pos,item in enumerate(items,1):
            try:
                pair=point(item)
            except ValueError:
                pair={}
            if not all(isinstance(pair.get(k),str) and pair[k].strip() for k in ('yes','no')):
                return f'points.{dim} 第{pos}项缺少正负文本。用 [正项,负项]，不要用 tool 或 rules 包装'
    return ''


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
    paths = [_CONDITION.match(e.partition(' ')[2]) if e.startswith(('TOOL-15 ','BR-04 ')) else None
             for e in errors]
    if all(paths):
        return sorted({p[0] for p in paths}), []
    if all('需明确对应工具名' in e for e in errors):
        return ['points'], []
    if all('REVIEW-' in e or '需补充本轮合法解和反例' in e for e in errors):
        return ['review'], []
    codes = {e.partition(' ')[0] for e in errors}
    if codes == {'MEM-07'}:
        return ['evidence'], []
    if codes == {'DONE-07'}:
        return ['branches'], ['completion.required_branches']
    if codes == {'POINT-04'}:
        return ['points'], []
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
    if codes <= {'GROUP-01','GROUP-02','GROUP-03','GROUP-04','GROUP-05',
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
            fields, shared = _fields(turns[key],errors[key])
            if len(plan)==1 and fields not in ([], ['tool_score_groups'], ['branches']):
                return None
            rows.append(dict(key=key,turn=turns[key],design=bykey[key],errors=errors[key],
                             fields=fields,case_fields=shared))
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
        if (set(patch)-{'key','ref','stamp','changes','case_changes'} or patch.get('key')!=key or
                not isinstance(changes,dict) or not isinstance(shared,dict) or not (changes or shared) or
                set(changes)-set(row['fields']) or set(shared)-set(row['case_fields'])):
            raise ValueError(key+' 局部重交缺少有效改动或修改了范围外的题号、字段')
        if 'points' in changes:
            problem=point_shape(changes['points'])
            if problem:
                raise ValueError(key+' POINT-04 '+problem)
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
        sid = key.split('/')[0]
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
    return result
