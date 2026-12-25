"""Plan and join whole case groups. Internal probes never contribute to quotas."""
from copy import deepcopy
from collections import Counter
import json
import re
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import coverage_plan

from dataset_io import make_grid, point, CTX, DIM, LEVELS, PARENT, REV, REVISIONS, SCENES, TOOLS
from review_state import digest, flatten
from sample_cases import mapped_case, remap_batch, _REF

_TOOL_LIST = re.compile(
    r'(?<![A-Za-z0-9_.])(?:batch\.)?tools\s*(?:=(?!=)|(?:为|必须同序为|同序为|[:：])(?=\s*\[))\s*')


# Only direct assignments are planning input. Quoted examples and unrelated
# dotted keys must not grant an identity or enable memory for all groups.
_SHARED = re.compile(
    r'(?<![A-Za-z0-9_.])(?:batch\.)?(identity|timezone|memory|schema|revision)\s*=(?!=)\s*')
# Free-form metadata belongs to the commission, never to the first author
# that happens to finish. Require a qualified name for these common words.
_METADATA = re.compile(r'(?<![A-Za-z0-9_.])batch\.(environment|profile|date|initial_state|short_term_window|memory_preload|history_isolation_plan|speaker_c_reason|coverage_targets)\s*=(?!=)\s*')
_LITERAL = re.compile(
    r'(?s:```.*?(?:```|$)|~~~.*?(?:~~~|$)|`[^`]*`)|'
    r'''"(?:[^"\\]|\\.)*"|(?<![A-Za-z0-9])'(?:[^'\\]|\\.)*'|“[^”]*”|‘[^’]*’|「[^」]*」|『[^』]*』''')
_BARE = re.compile(r'[A-Za-z0-9_+./:@-]+')
_SHARED_FIELDS = ('reply_scope','identity','profile','timezone','memory','initial_state','date','environment',
                  'tools','schema','revision','coverage_targets')
ROOT_FIELDS = ('short_term_window','memory_preload','history_isolation_plan','speaker_c_reason','preload_confirmation')


def blind_context(doc):
    """Separate private queues when authors disagree about grants or shared facts."""
    cfg = doc['batch']
    fields = {k:cfg[k] for k in _SHARED_FIELDS if k in cfg}
    fields.update({k:doc[k] for k in ROOT_FIELDS if k in doc})
    for version in REVISIONS:
        if len(version) == 40 and fields.get('revision') == version[:7]:
            fields['revision'] = version
    return digest(fields)


def _assignments(text, pattern):
    """A literal containing a sample assignment is data, not a declaration."""
    literals = iter(_LITERAL.finditer(text))
    literal = next(literals, None)
    for match in pattern.finditer(text):
        while literal and match.start() >= literal.end():
            literal = next(literals, None)
        if not literal or match.start() < literal.start():
            yield match


def _unique_metadata(pairs):
    obj = dict(pairs)
    if len(obj)!=len(pairs):
        raise ValueError('共享条件字段重复')
    return obj


def _declared_value(text, match, label):
    key = match[1]
    start = match.end()
    if text.startswith('"', start) or key=='short_term_window' or (
            key in ('profile','initial_state','memory_preload','coverage_targets') and text.startswith(('{','['),start)):
        try:
            value, end = json.JSONDecoder(object_pairs_hook=_unique_metadata).raw_decode(text,start)
            json.dumps(value,ensure_ascii=False,allow_nan=False).encode('utf8')
        except ValueError as exc:
            raise ValueError(f'{label} batch.{key} 声明不完整') from exc
    else:
        if match.re is _METADATA:
            raise ValueError(f'{label} batch.{key} 须以 JSON 字符串或受支持的结构明确声明')
        token = _BARE.match(text, start)
        if not token:
            raise ValueError(f'{label} batch.{key} 请明确赋值，文本用 JSON 双引号')
        value, end = token[0], token.end()
        if key == 'memory' and value in ('true', 'false'):
            value = value == 'true'
    if (match.re is _METADATA and end<len(text) and
            not re.match(r'[\s,，。;；！、]',text[end])):
        raise ValueError(f'{label} batch.{key} 声明不完整')
    if end < len(text) and re.match(r'[A-Za-z0-9_@=+"%]', text[end]):
        raise ValueError(f'{label} batch.{key} 声明不完整')
    if key=='short_term_window':
        if type(value) is not int or value<1:
            raise ValueError(f'{label} batch.short_term_window 需要实际确认的正整数轮数')
    elif key=='memory_preload':
        if not isinstance(value,list) or not value or any(not isinstance(x,dict) for x in value):
            raise ValueError(f'{label} batch.memory_preload 要求非空的合成身份事实数组')
    elif key=='coverage_targets':
        if (not isinstance(value,dict) or set(value)-{'features','full'}
                or type(value.get('full',False)) is not bool or not isinstance(value.get('features',[]),list)
                or any(not isinstance(x,str) or not x.strip() for x in value.get('features',[]))
                or len(set(value.get('features',[])))!=len(value.get('features',[]))
                or not (value.get('features') or value.get('full'))):
            raise ValueError(f'{label} batch.coverage_targets 需要 features 非重复功能名数组或 full=true')
    elif key == 'memory':
        if type(value) is not bool:
            raise ValueError(f'{label} batch.memory 请使用布尔值 true 或 false')
    elif isinstance(value,(dict,list)):
        if not value:
            raise ValueError(f'{label} batch.{key} 请明确提供内容或省略')
    elif not value.strip() or value.strip() != value:
        raise ValueError(f'{label} batch.{key} 不可为空或带首尾空白')
    elif key == 'timezone':
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise ValueError(f'{label} batch.timezone 需要有效的时区标识') from exc
    return value


def _agrees(field, a, b):
    if field == 'revision' and a in REVISIONS and b in REVISIONS and a[:7]==b[:7]:
        return True
    return digest(a) == digest(b)  # bool and int are distinct in a JSON contract.


# Parse only batch-level restrictions. A quoted utterance, a hypothetical
# or a single case's negative example must never grant or revoke permission.
_CLAUSE = r'(?:^|[。！；，、,;\n])\s*(?:(?:本批(?:次)?|全批|整批|全程|全部题目|所有题目|本次|请)\s*)?'
_DENY = r'(?:不用|不使用|不需要(?:使用|启用|开启)?|禁止(?:使用|启用|开启)?|不允许(?:使用|启用)?|禁用|关闭|不启用|不开启|不要(?:使用|开启|启用)?|无需(?:使用|开启|启用)?|不得(?:使用|启用)?|不涉及|不考(?:查|察)?|不)\s*'
_END = r'(?=\s*(?:[，,。；;、！\n]|$))'
_LONG = r'(?:长期|跨会话|持久化)(?:的)?记忆'
_PRELOAD = r'(?:预置|预设|预加载)记忆'
_READ_ONLY = {'get_robot_status','get_reminder_clock','get_reminders','capture_robot_camera',
              'identify_visible_people','locate_target','web_search'}


def _limits(request):
    text = _LITERAL.sub(' ', request)
    def restrict(pattern):
        return re.search(_CLAUSE + pattern + _END, text)
    def denied(pattern):
        return restrict(_DENY + pattern)
    join = r'\s*(?:和|及|或|、|与|以及)\s*'
    # Match only whole, explicitly negated clauses. A shared suffix such as
    # “预置或长期记忆” applies to both modes, irrespective of their order.
    memory = r'(?:任何|所有|全部)?\s*'
    long_name = r'(?:长期|跨会话|持久化)(?:的)?'
    preset_name = r'(?:预置|预设|预加载)'
    either = denied(memory + r'(?:' + long_name + r'(?:记忆)?' + join + memory + _PRELOAD +
                    r'|' + preset_name + r'(?:记忆)?' + join + memory + _LONG + r')')
    no_long = (either or denied(memory + _LONG)
               or denied(memory + r'记忆') or restrict(r'(?:仅|只)(?:限于?)?(?:测试|使用|允许|用)?'
               r'(?:合成身份\s*[ABC]\s*[、，,]\s*)?(?:(?:本次|同一|当前)会话(?:内)?的?(?:短期)?|短期)记忆')
               or restrict(r'记忆只在(?:本次|同一|当前)会话有效'))
    speaker = {m[1] for m in re.finditer(_CLAUSE+r'(?:仅|只|限定|统一)(?:测试|使用|采用|用)?'
               r'(?:合成|测试)?说话人\s*([ABC])(?=\s*(?:[，,。；;！\n]|$))(?!\s*[,，]\s*[ABC]\b)', text)}
    if len(speaker)>1:
        raise ValueError('整批限定了不同的唯一说话人')
    blocked = set()
    if denied(r'(?:调用|使用)?(?:任何|全部|所有)?工具'):
        blocked.update(TOOLS)
    if restrict(r'(?:仅|只)(?:限|可|能)?(?:允许|使用|调用|用|评测)?(?:[^，,。；;、？！\n]{1,15}(?:与|和|及))?(?:准许的|已授权的|可用的)?只读工具'):
        blocked.update(set(TOOLS)-_READ_ONLY)
    # Do not require the separate words “只读工具” for an explicit prohibition.
    # Only a list of recognised operations inherits the leading negation.
    write = r'(?:写入|修改|变更)(?:提醒|数据)?'
    control = r'(?:(?:实际|直接)?(?:控制|操作)(?:真实|实际)?设备|设备控制|操控设备)'
    network = r'(?:联网(?:检索|搜索)?|上网|web_search)'
    op = '(?:' + '|'.join((write,control,network)) + ')'
    for match in re.finditer(_CLAUSE + _DENY + '(' + op + '(?:' + join + op + ')*)' + _END, text):
        for item in re.split(join, match[1]):
            if re.fullmatch(write, item):
                blocked.update({'create_reminder','modify_reminder','cancel_reminder'})
            elif re.fullmatch(control, item):
                blocked.update(set(TOOLS)-_READ_ONLY-{'create_reminder','modify_reminder','cancel_reminder'})
            else:
                blocked.add('web_search')
    return bool(no_long), bool(either or denied(memory + _PRELOAD)), next(iter(speaker), None), blocked


def _boundaries(doc, request):
    if not request:
        return []
    _, _, speaker, blocked = _limits(request)
    problems = []
    inventory = doc['batch'].get('tools')
    if isinstance(inventory,list) and any(isinstance(t,str) and t in blocked for t in inventory):
        problems.append('batch.tools 含整批委托禁止的工具，请核对只读、联网和调用范围')
    if speaker and isinstance(doc.get('cases'),list):
        for case in doc['cases']:
            if not isinstance(case,dict) or not isinstance(case.get('turns'),list):
                continue
            for n,t in enumerate(case.get('turns') or [],1):
                if isinstance(t,dict) and t.get('speaker','A') != speaker:
                    problems.append(f"{case.get('sample_id','?')}/T{n:02} 说话人须为委托限定的 {speaker}")
    return problems


def shared_context(parts, request, tool_scope):
    """Freeze explicit batch conditions before dispatch. Never guess a grant."""
    context = dict(schema='v3')
    parts = parts or []
    declarations = [('整批', request)] + [
        (f'第{i}组', part.get('request', '')) for i, part in enumerate(parts, 1)]
    for label, text in declarations:
        for match in (*_assignments(text, _SHARED), *_assignments(text, _METADATA)):
            key = match[1]
            value = _declared_value(text, match, label)
            if key=='revision' and value not in REVISIONS:
                raise ValueError(f'{label} batch.revision 不在已核验版本中')
            if key in context and not _agrees(key, context[key], value):
                raise ValueError(f'{label} batch.{key} 与整批声明或平台版本不一致')
            if key != 'revision' or key not in context or len(value)>7:
                context[key] = value
    # A user may specify one synthetic speaker and explicitly confine memory to this session.
    # Bind those restrictions before dispatch. Never infer permission to persist a fact.
    plain_request=_LITERAL.sub('',request)
    identities=set(re.findall(r'(?:仅|只|限定|统一)(?:测试|使用|采用)?(?:合成|测试)身份\s*([ABC])(?=\s*[、，。；,;]|$)',plain_request))
    if len(identities)==1:
        identity=identities.pop()
        if 'identity' in context and context['identity']!=identity:
            raise ValueError('合成测试身份与 batch.identity 声明冲突')
        context['identity']=identity
    no_long,no_preload,_,blocked=_limits(request)
    if no_long:
        if context.get('memory') is True:
            raise ValueError('禁止长期记忆的要求与 batch.memory=true 冲突')
        context['memory']=False
    if no_preload and context.get('memory_preload'):
        raise ValueError('禁止预置记忆的要求与 batch.memory_preload 冲突')
    context.setdefault('revision',REV[:7])
    if context.get('memory_preload'):
        if context.get('memory') is False:
            raise ValueError('已关闭长期记忆，不能同时设置预置记忆')
        from identity_memory import memory_report
        for issue in memory_report(context)['issues']:
            if issue['code']!='MEM-44':  # There are no associated turns until authoring.
                raise ValueError('预置声明不合法 '+issue['code']+' '+issue['reason'])
    scope = declared_tools(parts, request)
    if tool_scope is not None:
        frozen = declared_tools([dict(tools=tool_scope)])
        if scope is not None and frozen != scope:
            raise ValueError('整批 batch.tools 与冻结工具清单不一致')
        scope = frozen
    unavailable = next((part['unavailable'] for part in parts if part.get('unavailable')),[])
    if unavailable:
        if not context.get('coverage_targets',{}).get('full'):
            raise ValueError('仅按已确认部署声明收窄全量覆盖')
        context['coverage_targets']['unavailable']=sorted(unavailable)
    if scope is not None:
        denied=blocked.intersection(scope)
        if denied:
            raise ValueError('batch.tools 与整批委托的权限冲突 '+'、'.join(sorted(denied)))
        context['tools'] = scope
    elif context.get('coverage_targets',{}).get('full'):
        # Freeze targets even without grants. An author must not narrow the
        # evaluation scope by omitting capabilities from their batch.tools.
        from dataset_insights import full_features
        goals = context['coverage_targets']
        goals['features'] = sorted(set(goals.get('features',[])).union(full_features(TOOLS,unavailable)))
    assigned = [k for part in parts for k in part.get('features',[]) if isinstance(k,str)]
    if assigned:
        goals=context.setdefault('coverage_targets',{})
        already=set(goals.get('features',[]))
        for k in assigned:
            if k not in already:
                goals.setdefault('features',[]).append(k)
                already.add(k)
    return context


def include_actions(parts,request,contract,*,explicit_parts=None):
    """Intersect inferred targets with deployed enums. Explicit tasks cannot silently disappear."""
    from dataset_insights import unavailable_features,declared_actions
    env=shared_context(parts,request,None)
    target=env.get('coverage_targets',{})
    scope=env.get('tools',TOOLS)
    unavailable=unavailable_features(scope,contract)
    if target.get('unavailable') and set(target['unavailable'])!=unavailable:
        raise ValueError('分组计划中的不可用项与本次部署声明不一致')
    explicit={name for p in (explicit_parts or []) for name in p.get('features',[])}
    for text in [request]+[p.get('request','') for p in parts]:
        for match in _assignments(text,_METADATA):
            if match[1]=='coverage_targets':
                explicit.update(_declared_value(text,match,'整批').get('features',[]))
    if not target.get('full'):
        explicit.update(target.get('features',[]))
    conflict=explicit & unavailable
    if conflict:
        raise ValueError('指定功能与部署声明冲突 '+'、'.join(sorted(conflict)))
    if not target.get('full'):
        return parts
    if unavailable:
        parts[0]['unavailable']=target['unavailable']=sorted(unavailable)
        for item in [target,*parts]:
            if 'features' in item:
                item['features']=[v for v in item['features'] if v not in unavailable]
    actions=declared_actions(scope,contract)
    if actions:
        target['features']=list(dict.fromkeys(target.get('features',[])+actions))
        _features(parts,env)
    return parts


def require_authorization(context):
    targets = context.get('coverage_targets',{}).get('features',[])
    if 'web_search' in targets and 'web_search' not in context.get('tools',[]):
        raise ValueError('覆盖计划含 web_search。请先确认联网权限并在 batch.tools 明确声明可用工具，或限于已开启的范围')


def context_failures(doc, context, *, planned=False, request=''):
    """Apply only uncontroversial defaults on a private draft; reject edits atomically."""
    batch = doc.get('batch') if isinstance(doc, dict) else None
    if not isinstance(batch, dict):
        return ['需要完整的 batch、cases 底稿']
    problems = []
    try:
        require_authorization(context)
    except ValueError as exc:
        problems.append(str(exc))
    if 'preload_confirmation' in doc:
        problems.append('出题稿不得自行确认预置导入，须由目标环境提供真实回执')
    problems.extend(_boundaries(doc, request))
    for field in ('short_term_window','history_isolation_plan','memory_preload'):
        if field in batch and (field not in context or not _agrees(field,batch[field],context[field])):
            problems.append(f'batch.{field} 位置或内容不符，须遵守委托并写在底稿根级')
        if field in doc and field not in context:
            problems.append(f'{field} 需在委托中声明，不能从示例猜测本次运行条件')
    if planned:
        for field in ('environment','date','profile','initial_state','identity','memory','timezone'):
            if field in batch and field not in context:
                problems.append(f'batch.{field} 未由整批声明。不得自设共享条件，将本会话的执行步骤放到 execution')
    for key, value in context.items():
        target = doc if key in ROOT_FIELDS else batch
        if key in target and not _agrees(key, target[key], value):
            prefix = 'MAP-01 ' if key in ('schema','revision') else ''
            problems.append(f'{prefix}batch.{key} 与冻结声明不符，须保持 ' +
                            json.dumps(value, ensure_ascii=False))
    if not problems:
        for field in ('short_term_window','history_isolation_plan','memory_preload'):
            batch.pop(field,None)  # Exact duplicate of a frozen root value only.
        for key, value in context.items():
            target = doc if key in ROOT_FIELDS else batch
            if key not in target:
                target[key] = deepcopy(value)
    return problems


def declared_tools(parts, request=''):
    """Resolve explicit list declarations only. Quotas and examples cannot grant capabilities."""
    scope=None
    def bind(names,label):
        nonlocal scope
        if not isinstance(names,list) or any(not isinstance(t,str) or t not in TOOLS for t in names):
            raise ValueError(f'{label} batch.tools 应为不含未知工具的数组')
        if len(names)!=len(set(names)):
            raise ValueError(f'{label} batch.tools 有重复工具')
        if scope is not None and scope!=names:
            raise ValueError(f'{label} batch.tools 与其他声明不一致，请统一整批工具清单与顺序')
        scope=list(names)
    def parse(text,label):
        for match in _assignments(text, _TOOL_LIST):
            try:
                names,end=json.JSONDecoder().raw_decode(text,match.end())
            except ValueError as exc:
                raise ValueError(f'{label} batch.tools 必须是合法的 JSON 数组') from exc
            if re.match(r'[A-Za-z0-9_@=+"%]|\s*\+\s*\[',text[end:]):
                raise ValueError(f'{label} batch.tools 必须是单个完整 JSON 数组')
            bind(names,label)
    parse(request,'整批')
    for i,part in enumerate(parts or [],1):
        label=f'第{i}组'
        if 'tools' in part:
            bind(part['tools'],label)
        parse(part.get('request',''),label)
    return scope


def tool_failures(doc,scope):
    """Exact frozen inventory is checked even if no tool happens to be called."""
    if scope is None:
        return []
    batch=doc.get('batch') if isinstance(doc,dict) else None
    if not isinstance(batch,dict) or batch.get('tools')!=scope:
        return ['batch.tools 与冻结声明不符，必须同序为 '+json.dumps(scope,ensure_ascii=False)]
    return []


def volumes(total, maximum, *, workers=1):
    """Balance independent requests without fragmenting a small batch."""
    if type(total) is not int or total<1 or type(maximum) is not int or maximum<1:
        raise ValueError('轮数应为正整数')
    if type(workers) is not int or not 1 <= workers <= 8:
        raise ValueError('出题并发数应在 1 到 8 之间')
    groups = (total + maximum - 1) // maximum
    if groups > 1:
        groups = max(groups, min(workers, total // 5))
    size, remainder = divmod(total, groups)
    for i in range(groups):
        yield size + (i < remainder)


def _exact(quotas, axis, allowed):
    """Leave ranges and malformed input to the common feasibility check."""
    values = quotas.get(axis, {})
    if not isinstance(values, dict) or not set(values) <= set(allowed):
        return None
    targets = {}
    for key, value in values.items():
        if (isinstance(value, list) and len(value) == 2 and all(type(x) is int for x in value)
                and 0 <= value[0] <= value[1]):
            if value[0] != value[1]:
                continue  # A range must not suppress an exact quota on a different label.
            value = value[0]
        if type(value) is not int or value < 0:
            return None
        targets[key] = value
    return targets


def _take(slots, count, *, tail=False, spread=False):
    """Partition an exact count once. A slot cannot serve two exclusive labels."""
    capacity = sum(slots)
    if not 0 <= count <= capacity:
        raise ValueError('自动分组无法同时满足整批配额，请核对数量或明确指定 --plan')
    result = [0] * len(slots)
    indices = reversed(range(len(slots))) if tail else range(len(slots))
    for i in indices:
        available = slots[i]
        amount = (count * available + capacity // 2) // capacity if spread and capacity else count
        result[i] = min(available, amount)
        slots[i] -= result[i]
        count -= result[i]
        capacity -= available
    return result


def _auto_parts(total, maximum, workers, quotas, environment):
    """Partition independently constrained axes while retaining complete memory chains."""
    import session_plan
    sizes = list(volumes(total, maximum, workers=workers))
    if not isinstance(quotas,dict) or not quotas:
        return [dict(turns=n,request='') for n in sizes]
    scenes = _exact(quotas, 'scenes', SCENES)
    tasks = _exact(quotas, 'tasks', PARENT)
    context = _exact(quotas, 'context', CTX)
    dimensions = _exact(quotas, 'dimensions', DIM.values())
    difficulty = _exact(quotas, 'difficulty', LEVELS)
    linked = None not in (scenes, tasks, context, dimensions)
    chains = []
    if linked:
        same,cross = session_plan.memory_targets(quotas,total)
        chains = session_plan.memory_groups(total,cross,min(maximum,32),environment)
        if chains:
            remaining = total-sum(sum(lengths) for lengths,_ in chains)
            sizes = [sum(lengths) for lengths,_ in chains]
            if remaining:
                sizes.extend(volumes(remaining,maximum,workers=workers))
    if len(sizes)==1 and not chains:
        return [dict(turns=total,request='')]
    assigned = [{} for _ in sizes]

    def set_counts(axis, label, values):
        for q, value in zip(assigned, values, strict=True):
            q.setdefault(axis, {})[label] = value

    if linked:
        available = list(sizes)
        for scene in SCENES:
            children = [t for t in SCENES[scene] if t in tasks]
            slots = _take(available,scenes.get(scene,sum(tasks[t] for t in children)))
            if scene in scenes:
                set_counts('scenes', scene, slots)
            for task in children:
                set_counts('tasks', task, _take(slots,tasks[task]))
        reserved = [c for _,c in chains]+[0]*(len(sizes)-len(chains))
        short = _take([n-k for n,k in zip(sizes,reserved)],same,spread=True)
        if CTX[0] in context:
            set_counts('context',CTX[0],short)
        if CTX[1] in context or cross:
            set_counts('context',CTX[1],reserved)
        memory = [a+b for a,b in zip(short,reserved)]
        free = [n-m for n,m in zip(sizes,memory)]
        for label in DIM.values():
            if label not in dimensions:
                continue
            count = dimensions[label]
            if label == DIM['context_memory']:
                values = memory
            elif set(DIM.values()) - set(quotas.get('dimensions',{})) <= {DIM['context_memory']}:
                first = _take(free, min(count,sum(free)),spread=True)
                extra = _take([n-a for n,a in zip(sizes,first)],count-sum(first),spread=True)
                values = [a+b for a,b in zip(first,extra)]
            else:
                values = _take(list(sizes),count,spread=True)
            set_counts('dimensions',label,values)
    if difficulty:
        free = list(sizes)
        for label in LEVELS:
            if label in difficulty:
                set_counts('difficulty',label,_take(free,difficulty[label],spread=True))
    parts = [dict(turns=n, request='', **({'quotas': q} if q else {}))
             for n,q in zip(sizes,assigned,strict=True)]
    for p,(lengths,_) in zip(parts,chains):
        p['session_lengths']=lengths
    return parts


def _features(parts, environment):
    """Route commissioned capabilities to relevant groups, without granting tool access."""
    targets = environment.get('coverage_targets',{})
    if not targets and not any(p.get('features') for p in parts):
        return
    from dataset_insights import ACTIONS, feature_catalog
    catalog = feature_catalog()
    requested = list(targets.get('features',[]))
    scope = environment.get('tools')
    if targets.get('full'):
        from dataset_insights import full_features
        requested.extend(sorted(set(full_features(scope if scope is not None else TOOLS,targets.get('unavailable',())))-set(requested)))
    assigned = {name for p in parts for name in p.get('features',[])}
    for name in sorted(assigned) + [k for k in requested if k not in assigned]:
        if name not in catalog:
            raise ValueError('未知功能标识 '+name)
        base = name.split('.')[0]
        if base in TOOLS and scope is not None and base not in scope:
            raise ValueError('指定功能缺少可用工具 '+name)
        if base=='action':
            action = ACTIONS[name[7:]]
            if not action['active'] or action.get('ambiguous'):
                raise ValueError('动作未开启或含义待核对，不能设为正向覆盖目标 '+name)
            if scope is not None and not set(scope).intersection({'perform_robot_action','execute_robot_plan','render_output'}):
                raise ValueError('指定动作缺少已声明的动作入口 '+name)
        if name in assigned:
            continue
        # A theme (especially home automation) is not a fixed business scene.
        # Prefer relevant groups without creating a score item, task or grant.
        def priority(p):
            tasks = {r.get('task') for r in p.get('outline',[]) if r.get('task')}
            relevant = set()
            if base in ('get_reminder_clock','web_search'):
                relevant = {'实时查询','提醒管理','知识问答'}
            elif 'reminder' in base:
                relevant = {'提醒管理'}
            elif base in ('capture_robot_camera','locate_target','identify_visible_people'):
                relevant = {'看图识物'}
            elif base in ('get_robot_status','adjust_volume','set_tts_voice'):
                relevant = {'设备管理'}
            elif base=='sleep_conversation':
                relevant = {'交互控制'}
            elif base!='home':
                relevant = {'设备管理','表演互动'}
            return (bool(relevant and tasks and not tasks.intersection(relevant)),
                    len(p.get('features',[]))/p['turns'])
        target = min(parts,key=priority)
        target.setdefault('features',[]).append(name)


def plan(total, maximum, parts, *, workers=1, quotas=None, offset=0, request=''):
    if type(total)!=int or total<1 or type(maximum)!=int or maximum<1:
        raise ValueError('轮数和分组大小应为正整数')
    if type(workers)!=int or not 1<=workers<=8:
        raise ValueError('出题并发数应在 1 到 8 之间')
    if parts is None:
        import session_plan
        environment = shared_context([],request,None)
        parts = session_plan.compose(total, maximum, quotas, offset, environment=environment)
        if parts is None:
            # No complete scene inventory. Preserve specialist and flexible briefs.
            parts = _auto_parts(total, maximum, workers, quotas, environment)
    if (not isinstance(parts,list) or not parts or
        any(not isinstance(p,dict) or set(p)-{'request','turns','quotas','tools','session_lengths','coverage','quality','mix','outline','features','challenge_hint','unavailable'} or
            type(p.get('turns'))!=int or not 1<=p['turns']<=32 or
            not isinstance(p.get('request',''),str) for p in parts)
        or sum(p['turns'] for p in parts)!=total):
        raise ValueError('计划的各组需要完整依赖且轮数之和须等于目标')
    coverage_plan.validate_parts(parts)
    environment = shared_context(parts,request,None)
    if environment.get('coverage_targets') or any(p.get('features') for p in parts):
        parts = deepcopy(parts)
        _features(parts,environment)
    if not environment.get('speaker_c_reason') and any(
            r.get('speaker')=='C' for p in parts for r in p.get('outline',[])):
        raise ValueError('第三位说话人须在委托中给出 batch.speaker_c_reason')
    return parts


def merge(parts,quotas=None):
    if not parts:
        raise ValueError('没有完整会话')
    batch={}
    cases=[]
    reference=None
    extras={}
    rows=0
    for doc in parts:
        config=doc['batch']
        if reference is not None and set(extras)!=(set(doc)&set(ROOT_FIELDS)):
            raise ValueError('合并不能替其他分组增加记忆或身份条件')
        for key in ROOT_FIELDS:
            if key in doc:
                if key in extras and not _agrees(key, extras[key], doc[key]):
                    raise ValueError('分组间记忆、身份环境或预置版本不一致 '+key)
                extras[key]=deepcopy(doc[key])
        # Never merge unrelated identities, tool grants, clocks or execution contexts.
        for k,v in config.items():
            if k in ('sessions','turns','execution','quotas','purpose','notes'):
                continue
            if k in ('resolutions','followups','protect','mode','sample_note'):
                raise ValueError('新建分组不得自带豁免、保护、复核或抽样记录')
            if k in batch and not _agrees(k, batch[k], v):
                raise ValueError('分组间批次前提不一致 '+k)
            batch[k]=deepcopy(v)
        if reference is not None:
            for k in _SHARED_FIELDS:
                if (k in reference) != (k in config) or not _agrees(k, reference.get(k), config.get(k)):
                    raise ValueError('合并不能替其他分组增加授权或更改前提 '+k)
        reference=config
        renumber={c['sample_id']:f'Session-{len(cases)+i:03d}' for i,c in enumerate(doc['cases'],1)}
        if len(renumber)!=len(doc['cases']):
            raise ValueError('分组内出现重复题号')
        for case in doc['cases']:
            cases.append(mapped_case(case,renumber,rows+2))
            rows+=len(case['turns'])
        if config.get('execution'):
            local={'execution':config['execution']}
            remap_batch(local,renumber,group=True)
            batch.setdefault('execution',[]).extend(local['execution'])
    batch.update(sessions=len(cases),turns=rows)
    if quotas:
        batch['quotas']=quotas
    return dict(batch=batch,cases=cases,**extras)


def _verified_turn(before, after, mapping):
    """Compare dialogue and score text against original tokens, independent of mapped_case."""
    def matches(original, current, dialogue):
        if not isinstance(original,str) or not isinstance(current,str):
            return False
        start=0
        chunks=[]
        for token in _REF.finditer(original):
            if dialogue and not re.match(r'\s*/?\s*T\d{2,}(?!\d)',original[token.end():],re.I):
                continue  # Bare IDs in speech may be product or parcel numbers.
            target=mapping.get('Session-'+token[2])
            if not target:
                return False
            chunks.extend((original[start:token.start(2)],target.removeprefix('Session-')))
            start=token.end(2)
        chunks.append(original[start:])
        return ''.join(chunks)==current
    if before.get('speaker','A')!=after.get('speaker','A'):
        return False
    if not matches(before.get('special_rules',''),after.get('special_rules',''),False):
        return False
    events,new_events=before.get('memory',[]),after.get('memory',[])
    if len(events)!=len(new_events):
        return False
    for a,b in zip(events,new_events):
        if any(a.get(k)!=b.get(k) for k in ('owner','kind','fact','version','authorized')):
            return False
        if any(not matches(a.get(k,''),b.get(k,''),False) for k in ('source','last_mention','scope')):
            return False
    grants,new_grants=before.get('security',[]),after.get('security',[])
    if len(grants)!=len(new_grants):
        return False
    for a,b in zip(grants,new_grants):
        if not matches(a.get('source',''),b.get('source',''),False):
            return False
    if any(not matches(before.get(k,''),after.get(k,''),True) for k in ('text','reply')):
        return False
    left,right=before.get('points',{}),after.get('points',{})
    if left.keys()!=right.keys():
        return False
    for dim, pairs in left.items():
        if len(pairs)!=len(right[dim]):
            return False
        for old,new in zip(pairs,right[dim]):
            a,b=point(old),point(new)
            if any(not matches(a.get(k),b.get(k),False) for k in ('yes','no')):
                return False
    return True


def numbering(parts, merged):
    """Verify the actual rewrite, including the target of each backward reference."""
    offset = 0
    result = {}
    for index, part in enumerate(parts, 1):
        mapping = {}
        seen = {}
        for n, case in enumerate(part['cases'], 1):
            local = f'Session-{n:03d}'
            if case['sample_id'] != local:
                raise ValueError('分组会话编号须从 Session-001 连续递增')
            mapping[local] = f'Session-{offset+n:03d}'
        for case in part['cases']:
            sid = case['sample_id']
            current = merged['cases'][offset]
            if current['sample_id'] != mapping[sid] or len(current['turns']) != len(case['turns']):
                raise ValueError('合并会话编号或轮次不匹配')
            for n, (before, after) in enumerate(zip(case['turns'], current['turns'], strict=True), 1):
                local = f'{sid}/T{n:02d}'
                key = f'{mapping[sid]}/T{n:02d}'
                refs = before.get('sources', [])
                if (any(r not in seen for r in refs) or [seen[r] for r in refs] != after.get('sources', [])
                        or not _verified_turn(before,after,mapping)):
                    raise ValueError('合并前后的题面、判据或来源引用不一致 '+key)
                result[key] = dict(group=index, local=local, global_key=key,
                                   local_sources=list(refs), sources=list(after.get('sources', [])))
                seen[local] = key
            offset += 1
    if offset != len(merged['cases']):
        raise ValueError('合并会话数量不匹配')
    return result


def group_failures(doc, parts, tool_scope=None, *, first_group=1, designs=None, request="", frozen_context=None):
    """Recheck the original per-group limits after joining or revising complete cases."""
    failures=tool_failures(doc,tool_scope if tool_scope is not None else declared_tools(parts))
    if failures:
        return failures
    if not parts:
        return []
    if frozen_context is not None or request or any(p.get('request') for p in parts):
        shared=frozen_context if frozen_context is not None else shared_context(parts,request,tool_scope)
        failures.extend(_boundaries(doc,request))
        for field,value in shared.items():
            target=doc if field in ROOT_FIELDS else doc['batch']
            if not _agrees(field,value,target.get(field)):
                failures.append(f'{field} 与冻结的整批委托不一致')
        for field in ('short_term_window','history_isolation_plan','memory_preload'):
            if field in doc['batch'] or (field in doc and field not in shared):
                failures.append(f'{field} 必须在委托中声明且只放在底稿根级')
        if failures:
            return failures
    from bumi import check_targets
    rows = make_grid(doc)
    if designs is not None and len(designs)!=len(rows):
        return ['逐轮考点数量与当前题稿不一致']
    cases = iter(doc['cases'])
    offset = 0
    for index, part in enumerate(parts, first_group):
        group, count = [], 0
        while count < part['turns']:
            case = next(cases, None)
            if case is None or not case['turns']:
                return [f'第{index}组缺少完整会话']
            group.append(case)
            count += len(case['turns'])
        if count != part['turns']:
            return [f'第{index}组与已冻结的会话边界不一致']
        failures.extend(coverage_plan.issues(part, group, index))
        if designs is not None and part.get('quality')=='integrated':
            # A locked witness must remain valid after local resubmission,
            # renumbering, approved edits and at release, not only on first draft.
            import language_checks
            try:
                language_checks.verify(group,designs[offset:offset+count],request+' '+part.get('request',''))
            except ValueError as exc:
                failures.append(str(exc))
        if part.get('quotas'):
            findings = []
            local = dict(batch=dict(doc['batch'], quotas=part['quotas']), cases=group)
            check_targets(local, rows[offset:offset+count], findings)
            failures.extend(f"第{index}组 {issue['code']} {issue['reason']}" for issue in findings)
        offset += count
    if next(cases, None) is not None or offset != len(rows):
        return ['合并后的题稿与已冻结的分组数量不匹配']
    return failures


def classify(old,updated,problems,approved=False):
    """Prohibit weakening an objective as a way of 'fixing' a rubric."""
    if approved:
        return
    if old.get('speaker','A')!=updated.get('speaker','A'):
        raise ValueError('不得在修订时更换原说话人身份')
    if old.get('text')!=updated.get('text') or old.get('task')!=updated.get('task'):
        raise ValueError('改动用户原话或考查任务需要明确授权')
    if set(old.get('points',{}))-set(updated.get('points',{})):
        raise ValueError('不得删除原有考查维度')
    if old.get('difficulty')!=updated.get('difficulty') and not any(
            p['code'].startswith('DIFF-') or p['field'] in ('difficulty','D') or p['code']=='DIFF-01' for p in problems):
        raise ValueError('未经定档纠错授权，不得改变难度')
    for dimension,ps in old.get('points',{}).items():
        if len(updated.get('points',{}).get(dimension,[]))<len(ps) and not any(
            p['code'] in ('POINT-05','TOOL-23') for p in problems):
            raise ValueError('不能通过删除条款消除告警')


def summary(doc,issues,changed):
    rows=make_grid(doc)
    keys=set(flatten(doc))
    by_key={p['key'] for p in issues if p.get('key')}
    if any(not p.get('key') for p in issues):
        by_key=keys
    return dict(sessions=len(doc['cases']),turns=len(rows),affected=len(keys&by_key),
                changed=len(set(changed)&keys),difficulty=dict(Counter(r[3] for _,r in rows)),
                scenes=dict(Counter(r[1] for _,r in rows)),
                tasks=dict(Counter(r[2] for _,r in rows)),
                speakers=dict(Counter(t.get('speaker','A') for t in flatten(doc).values())),
                quotas=doc['batch'].get('quotas',{}))
