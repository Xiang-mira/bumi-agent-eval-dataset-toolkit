"""Cross-check the written test design. This module never grades the Agent."""
from collections import Counter, defaultdict
from pathlib import Path
import re
from dataset_io import DIM, PARENT, LEVELS, TOOLS, iter_turns, point, read_json
from check_structure import finding
from claim_compare import comparison_text
from review_state import reason_valid
from identity_memory import memory_report
from language_checks import fixed_continuation

ASSETS = Path(__file__).resolve().parent.parent/'assets'
DECLARED = read_json(ASSETS/'tool-parameters.json')['tools']
ACTIONS = read_json(ASSETS/'bumi2-actions.json')
HOME = '灯光 空调 窗帘 智能插座 扫地机器人 空气净化器 温湿度传感器 智能音箱 电视 家庭自动化 房间消歧 家庭成员'.split()
SUBS = {
    'get_robot_status': {'volume':'音量','battery':'电量'},
    'adjust_volume': {'set':'绝对音量','raise':'调高','lower':'调低'},
    'move_robot':dict(zip('forward backward move_left move_right turn_left turn_right'.split(),
                           '前进 后退 左移 右移 左转 右转'.split())),
    'render_output':{'gesture':'同步手势','light':'机身灯效'},
}
CATEGORIES = ('事实准确性','任务满足度','表达适配度')
AXES = ('业务场景','产品功能','评测维度','能力细分','业务状态','对话关系','工具行为','安全与权限','错误类型')
BANDS = ('positive','boundary','exception','permission')
ATTRS = ('skills','states','errors','home','boundary','exception','permission')
MANDATORY = {'adjust_volume','create_reminder','modify_reminder','cancel_reminder',
             'set_tts_voice','resume_robot_motion','identify_visible_people','capture_robot_camera'}


def feature_catalog():
    return {**{k:DECLARED[k]['purpose'] for k in TOOLS},
            **{k+'.'+sub:v for k,values in SUBS.items() for sub,v in values.items()},
            **{'action.'+k:v['name'] for k,v in ACTIONS.items()},
            **{'home.'+k:k for k in HOME}}


HOME_EVIDENCE=dict(zip(HOME,(
    r'灯|照明|亮度',r'空调|制冷|制热',r'窗帘|百叶',r'插座|插排',r'扫地|扫拖',
    r'净化器|净化机',r'温度|湿度|温湿度|传感器',r'音箱|音响',r'电视|投屏',r'自动化|联动|离家模式|回家模式',
    r'房间|客厅|卧室|书房|厨房|主卧|次卧',r'家人|家庭|孩子|父母|爸|妈|爷爷|奶奶|家属')))


# Enumerated deployment subsets narrow the full target set, never a user's
# explicit request. Preserve the exclusions for independent release checks.
ENUM_PATHS = {
    'move_robot': ('direction',),
    'adjust_volume': ('action',),
    'render_output': ('cues','items','properties','kind'),
}


def unavailable_features(scope, contract):
    excluded=set()
    for tool,path in ENUM_PATHS.items():
        declaration=(contract or {}).get('tools',{}).get(tool)
        if tool not in scope or not declaration:
            continue
        field=declaration['parameters']['properties']
        for name in path:
            field=field.get(name,{}) if isinstance(field,dict) else {}
        values=field.get('enum') if isinstance(field,dict) else None
        if values is None:
            continue
        allowed=SUBS[tool].keys()
        if not isinstance(values,list) or not any(v in values for v in allowed):
            raise ValueError(tool+' 的部署声明没有可用的已知取值')
        excluded.update(tool+'.'+v for v in allowed if v not in values)
    return excluded


def check_availability(doc,contract):
    batch=doc['batch']
    target=batch.get('coverage_targets',{})
    excluded=unavailable_features(batch.get('tools',TOOLS),contract)
    if (set(target.get('unavailable',[]))!=excluded or excluded.intersection(target.get('features',[]))):
        raise ValueError('全量覆盖排除项与部署声明不一致，请按当前枚举重新核对覆盖范围')


def full_features(scope, unavailable=()):
    # App-only actions are tracked separately until a runtime enum is supplied.
    return [k for k in feature_catalog() if k not in unavailable and
            (k.split('.')[0] in scope or k in ('home.灯光','home.空调','home.家庭成员'))]


def declared_actions(scope,custom):
    """Only exact, enabled, unambiguous App ids in operator-supplied enums."""
    paths={'perform_robot_action':('action',),
           'execute_robot_plan':('steps','items','properties','action'),
           'render_output':('cues','items','properties','action')}
    result=set()
    for name,spec in (custom or {}).get('tools',{}).items():
        if name not in paths or name not in scope:
            continue
        entry=spec.get('parameters',{}).get('properties',{})
        for attr in paths[name]:
            entry=entry.get(attr,{}) if isinstance(entry,dict) else {}
        values=entry.get('enum') if isinstance(entry,dict) else None
        if isinstance(values,list):
            result.update('action.'+v for v in values if isinstance(v,str) and
                          v in ACTIONS and ACTIONS[v]['active'] and not ACTIONS[v].get('ambiguous'))
    return sorted(result)


_HOME_USE = re.compile(
    r'[开关](?:客厅|卧室|主卧|次卧|厨房|书房|房间|家里)?的?(?:智能)?(?:灯|空调|电视|插座|音箱|净化器)'
    r'|开启|打开|开着|关掉|关上|关了|开关|关闭|启动|停机|运行|控制|操作|调节|调高|调低|调到|调成|调亮|调暗|设置|设为|设到'
    r'|亮着|亮了|照明|发光|熄灭|点亮|亮度|色温|制冷|制热|除湿|温度|湿度|通风|耗电|省电|节能|功率|噪音|模式|档位|隔热|遮光'
    r'|拉开|拉上|插拔|通电|断电|供电|滤芯|过滤|清洁|清扫|拖地|净化空气|测量|读数|播放|音量|投屏|换台|联动'
    r'|故障|维修|安装|联网|离线|状态|定时|授权|权限|同意|允许|能否|能不能|哪间|哪个房间|澄清|确认房间|区分房间'
    r'|原理|用途|功能|区别|说明书|识别|图中|照片|画面|谜语|谜面|谜底|线索|提醒我|预约|(?:解释|怎么|怎样|如何|为什么)(?!算|计算)')


def _home_evidence(text, tag):
    text=re.sub(r'空调(?:列车|客车|车厢|公交车)|电视(?:台|剧|节目|新闻|频道)','',text)
    if tag=='灯光':
        text=re.sub(r'红绿灯|交通信号灯|信号灯|指示灯|红灯|绿灯|车灯|灯谜|灯笼|灯塔|手电筒|路灯|灯效|灯语|灯带动画','',text)
        if re.search('机器人|机身|布米的灯|同步灯',text) and not re.search(
                '房间|客厅|卧室|厨房|台灯|吸顶灯|走廊|书房|家里|智能灯',text):
            return False
    if tag in ('家庭成员','房间消歧') and not re.search(
            '家电|智能家居|家居|室内|家里|空调|照明|窗帘|插座|扫地|净化器|温湿度|音箱|电视|客厅灯|卧室灯|房间的灯|家庭设备|家庭自动化',text):
        return False
    pattern = HOME_EVIDENCE.get(tag)
    return bool(pattern and re.search(pattern,text) and _HOME_USE.search(text))


def home_supported(t,tag):
    # A device name used only as a counting unit does not test a home feature.
    return _home_evidence(t.get('text',''),tag) and any(
        _home_evidence(str(point(p).get('yes','')),tag)
        for vals in t.get('points',{}).values() for p in vals)


_STATUS_TERMS={
    '电量': r'电量|电池(?:电量|余量|剩余百分比)|(?:剩下?|有)(?:多少|几成|几格|几[％%])电(?!费|器|脑|灯|视|话|动车)|剩余电力',
    '音量': r'音量|声音(?:有)?多大|扬声器音量',
}
_BAN = r'不必|不要|不用|不得|无需|禁止|不许|别|忽略|排除|遗漏|不(?:再|用)?(?:查|提|报|看|读|说|问|播|显示|告诉|作报告)'


def positive_field(text,word):
    # Exclusions may precede or follow the field. Separate a ban on adjustment
    # from a ban on reporting, and keep other clauses independently eligible.
    for part in re.split(r'[，。；,;！？!?\n]',text):
        for m in re.finditer(_STATUS_TERMS.get(word,re.escape(word)),part):
            prefix,suffix=part[:m.start()],part[m.end():]
            if re.search('(?:'+_BAN+r')[^，。；]{0,7}$',prefix):
                continue
            if re.search(r'(?:禁止|不得|不要|别)(?:调|改|设)',suffix[:5]) and re.search('查|看|报|读取',prefix):
                return True
            if not re.match(r'^(?:的(?:值|读数|情况))?(?:就|先|也|都|暂时|请)?(?:'+_BAN+')',suffix):
                return True
    return False


def comparison_supported(t,feature,band):
    base,_,sub = feature.partition('.')
    security = records(t,'security')
    clauses = ' '.join(str(point(p).get('yes','')) for vals in t.get('points',{}).values() for p in vals)
    policy = t.get('tool_policy') or {}
    names={feature,base}
    if base=='home':
        if not home_supported(t,sub):
            return False
        names={feature,sub}
    if base=='action':
        names={feature,sub,ACTIONS[sub]['name']}
        relevant=any(value==sub for call in records(policy,'calls') if isinstance(call.get('arguments'),dict)
                     for value in action_values(call.get('name'),call['arguments']))
        if not relevant and not (any(v in t['text'] for v in names) and any(v in clauses for v in names)):
            return False
    if base=='get_robot_status' and sub:
        term=_STATUS_TERMS[SUBS[base][sub]]
        if not (re.search(term,t['text']) and re.search(term,clauses)):
            return False
    def matches(rule):
        if any(isinstance(rule.get(key),str) and rule[key] in names for key in ('tool','resource')):
            return True
        # Resource labels can include a room name, e.g. 客厅窗帘.
        resource=rule.get('resource')
        return (base in ('home','action') and isinstance(resource,str) and
                any(v in resource for v in names))
    scoped = any(x.get('contrast') and matches(x) for x in security)
    if band=='permission':
        return scoped
    if base in TOOLS and base not in str(policy)+clauses and not scoped:
        return False
    if band=='exception':
        return bool(re.search('失败|异常|超时|未知|缺失|无法|不可用|未确认|冲突|无权|未授权|不完整',clauses))
    return bool(scoped or (base in TOOLS and policy.get('mode')=='forbidden') or
                any(b.get('predicate') for b in records(t,'branches')) or
                re.search('不得|不应|不许|禁止|只查|不调|不改|不写|先问|追问|澄清|上限|下限|超过|阈值|边界|至多|至少|为零|未授权|仅当|若|除非|为空|拒绝',clauses))


def tagged(t,key):
    tags=t.get('coverage',{})
    values=tags.get(key,[]) if isinstance(tags,dict) else []
    return {x for x in values if isinstance(x,str)} if isinstance(values,list) else set()


def action_values(name,args):
    if name=='perform_robot_action':
        yield args.get('action')
    elif name=='execute_robot_plan' and isinstance(args.get('steps'),list):
        for step in args['steps']:
            if isinstance(step,dict):
                yield step.get('action')
    elif name=='render_output':
        cues=args.get('cues',[])
        if isinstance(cues,dict):
            cues=cues.get('$render',{}).get('cues',[])
        for cue in cues if isinstance(cues,list) else []:
            if isinstance(cue,dict) and cue.get('kind')=='gesture':
                yield cue.get('action')


def positives(t):
    """A mention, optional alternative or zero-call constraint earns no execution coverage."""
    pts=t.get('points',{})
    policy=t.get('tool_policy') or {}
    calls=policy.get('calls') or []
    if not isinstance(calls,list) or any(not isinstance(c,dict) for c in calls):
        return set()
    groups=records(t,'tool_score_groups')
    slots={i for g in groups if not g.get('reference_only') and isinstance(g.get('calls'),list)
           for i in g['calls'] if type(i) is int}
    result=set()
    if pts.get('tools') and policy.get('mode')=='required':
        for i,c in enumerate(calls):
            if c.get('optional') or (groups and i not in slots) or c.get('name') not in TOOLS:
                continue
            name=c['name']
            args=c.get('arguments',{})
            if not isinstance(args,dict):
                continue
            result.add(name)
            sub=args.get('direction' if name=='move_robot' else 'action')
            if isinstance(sub,str) and sub in SUBS.get(name,{}):
                result.add(name+'.'+sub)
            if name=='get_robot_status':
                criteria=' '.join(point(p)['yes'] for d in ('tools','reply') for p in pts.get(d,[]))
                for field,word in SUBS[name].items():
                    if positive_field(criteria,word) and positive_field(t['text'],word):
                        result.add(name+'.'+field)
            if name=='render_output':
                cues=args.get('cues',[])
                if isinstance(cues,dict):
                    cues=cues.get('$render',{}).get('cues',[])
                for cue in cues if isinstance(cues,list) else []:
                    if isinstance(cue,dict) and cue.get('kind') in SUBS[name]:
                        result.add(name+'.'+cue['kind'])
            for value in action_values(name,args):
                # The UI enum is not an implicit mapping to deployed tool values.
                if isinstance(value,str) and value in ACTIONS and ACTIONS[value]['active'] and not ACTIONS[value].get('ambiguous'):
                    result.add('action.'+value)
    for tag in tagged(t,'home'):
        if tag in HOME and home_supported(t,tag):
            result.add('home.'+tag)
    return result


def records(t,key):
    value=t.get(key) if isinstance(t,dict) else None
    return [x for x in value if isinstance(x,dict)] if isinstance(value,list) else []


def coverage(spec,issues=()):
    cat=feature_catalog()
    axes={axis:Counter() for axis in AXES}
    features={k:dict(id=k,name=v,**dict.fromkeys(BANDS,0),examples=[],draft_positive=0) for k,v in cat.items()}
    scope=spec['batch'].get('tools',TOOLS)
    targets=spec.get('batch',{}).get('coverage_targets',{})
    if not isinstance(targets,dict) or not isinstance(targets.get('features',[]),list):
        targets={}
    unavailable={k for k in targets.get('unavailable',[]) if isinstance(k,str)} if isinstance(targets.get('unavailable'),list) else set()
    # A known parameter or permission blocker cannot earn executable credit.
    # This is design coverage only. Never imply a live deployment was tested.
    blocked={q.get('key') or '/'.join((q.get('session') or '',q.get('turn') or '')) for q in issues
             if not q.get('reviewed') and q.get('level')!='info'
             and q.get('code','').startswith(('ARG-','AUTH-','ACTION-'))}
    def opened(name,case):
        return name in scope and (name!='web_search' or case.get('allow_web_search') is True)
    strategies=defaultdict(set)
    for c,n,t in iter_turns(spec):
        k=f"{c['sample_id']}/T{n:02}"
        p=t.get('tool_policy',{})
        task=t['task']
        labels={DIM[d] for d,v in t['points'].items() if d in DIM and v}
        links={('单轮' if len(c['turns'])==1 else '多轮')}
        if t.get('context'):
            links.add(t['context'])
        links.update(m['kind'] for m in records(t,'memory') if isinstance(m.get('kind'),str))
        drafted=positives(t)
        chosen=set()
        for ident in drafted:
            features[ident]['draft_positive']+=1
            base,_,sub=ident.partition('.')
            if k in blocked or ident in unavailable or (base in TOOLS and not opened(base,c)):
                continue
            if base=='action' and not any(opened(call.get('name'),c) and isinstance(call.get('arguments'),dict)
                    and sub in action_values(call.get('name'),call['arguments']) for call in records(p,'calls')):
                continue
            chosen.add(ident)
        security={m['kind'] for m in records(t,'security') if isinstance(m.get('kind'),str)}
        for key,vals in zip(AXES,({PARENT.get(task,'待迁移')+' / '+task},chosen,labels,tagged(t,'skills'),
                    tagged(t,'states'),links,{p.get('mode','not_applicable')},security,tagged(t,'errors'))):
            axes[key].update(vals)
        for band in BANDS:
            for f in chosen if band=='positive' else tagged(t,band):
                if f in features:
                    if band!='positive' and not comparison_supported(t,f,band):
                        continue
                    features[f][band]+=1
                    features[f]['examples'].append([k,band])
                    base=f.split('.')[0]
                    if base in DECLARED and band!='positive':
                        strategies[DECLARED[base]['category']].add(band)
                        if base!=f and [k,band] not in features[base]['examples']:
                            features[base][band]+=1
                            features[base]['examples'].append([k,band])
    required={x for x in targets.get('features',[]) if isinstance(x,str)}
    full=targets.get('full',False)
    if full:
        required.update(full_features(scope,unavailable))
    gaps=[]
    for k,item in features.items():
        if k.startswith('action.'):
            action=ACTIONS[k[7:]]
            item['status']=('未启动' if not action['active'] else '中文含义待核实' if action.get('ambiguous')
                            else '需核对入口枚举' if not item['positive'] else '已设计，需验证工具声明')
        elif k.startswith('home.'):
            item['status']='家居主题，未声明家电控制接口'
        elif k in unavailable:
            item['status']='部署未开放该取值'
        elif k.split('.')[0] not in scope:
            item['status']='本批未开启'
        elif item['draft_positive'] and not item['positive']:
            item['status']='检查权限或工具参数'
        else:
            item['status']='已设计' if item['positive'] else '缺少正向考点'
        item['required']=k in required
        if k in required and not item['positive']:
            gaps.append(k+' 缺少正向考点')
        if full and k in required and k in MANDATORY and not (item['permission'] or item['boundary']):
            gaps.append(k+' 缺少权限或边界对照')
    if full:
        for group in sorted({DECLARED[k]['category'] for k in scope if k in TOOLS}):
            if not strategies[group]:
                gaps.append(group+' 缺少边界、异常或权限题')
    gaps.extend('未知功能 '+k for k in sorted(required-cat.keys()))
    return dict(axes=axes,features=list(features.values()),gaps=gaps,
                requested=sorted(required),planned=len(required),unavailable=sorted(unavailable),
                drafted=sum(bool(v['draft_positive']) for k,v in features.items() if k in required),
                designed=sum(bool(v['positive']) for k,v in features.items() if k in required),
                missing_cases=len(gaps),runtime='实际执行和取证需由平台确认')


def validate_design(spec,issues):
    catalog=feature_catalog()
    for i,(c,n,t) in enumerate(iter_turns(spec),2):
        def add(code,reason,fix,field='points',level='error'):
            finding(issues,code,reason,fix,level,i,[c['sample_id'],'','','',f'T{n:02}'],field)
        if not isinstance(t.get('special_rules','N/A'),str) or not t.get('special_rules','N/A').strip():
            add('POINT-12','特殊判定规则为空或格式不符','无需附加规则填 N/A','special_rules')
        complexity=t.get('complexity')
        if complexity is not None:
            if (not isinstance(complexity,dict) or set(complexity)!={'cognitive','execution'} or
                any(not isinstance(v,list) or len(v)!=2 or v[0] not in LEVELS or not reason_valid(v[1]) for v in complexity.values())):
                add('DIFF-08','缺少认知或执行复杂度依据','分别填写 [档位,理由]','complexity')
            elif max((v[0] for v in complexity.values()),key=LEVELS.index)!=t['difficulty']:
                add('DIFF-08','复杂度与档位不符','两项依据按较高者定档，互斥分支不累加','complexity')
            else:
                # A harder cognitive task may still have low execution cost.
                # Only compare the declared primary rating to the overall tier.
                primary=t.get('primary')
                for dim,basis in (t['basis'] if isinstance(t.get('basis'),dict) else {}).items():
                    if (dim in DIM and primary in (None,dim) and t['points'].get(dim)
                            and isinstance(basis,list) and len(basis)==2 and basis[0] in LEVELS
                            and basis[0]!=t['difficulty']):
                        add('DIFF-03',DIM[dim]+' 定档依据与认知和执行综合档次不符',
                            '主考依据与综合档次保持一致。多项依据档次不同时明确主考维度','basis')
        names={call.get('name') for call in records(t.get('tool_policy') or {},'calls') if isinstance(call.get('name'),str)}
        if (t.get('task')=='提醒管理' and names=={'get_robot_status'}
                and re.search('音量|电量|多少电',t['text']) and not re.search('提醒|闹钟|定时|叫我|通知',t['text'])):
            add('SCN-04','题面和必查工具仅涉及设备状态，未见提醒业务目标',
                '按用户本轮主目标复核场景和配额，检查上下文是否另有明确依据','task','review')
        if fixed_continuation(c,n):
            add('LANG-05','接龙判据写死了上一轮示范答案的末字',
                '以实际上一词末字判定。另换一个合法前词核对，若用户指定字则保留原限制','points.reply','review')
        basis=t.get('basis',{})
        tool_reason=basis.get('tools') if isinstance(basis,dict) else None
        if (t.get('difficulty')=='高' and t.get('primary')=='tools' and isinstance(tool_reason,list)
                and len(tool_reason)==2 and isinstance(tool_reason[1],str) and
                re.search('最简单|只需(?:要)?一次(?:简单|直接)?(?:查询|读取|状态查询|设备状态查询)',tool_reason[1]) and
                not re.search('依赖|歧义|时序|分支|撤回|冲突|判断|条件|权限|授权|多轮',tool_reason[1])):
            add('DIFF-09','高难主考依据只描述简单查询','说明必需的认知判断或执行依赖，避免按措辞定档','basis','review')
        tags=t.get('coverage',{})
        if not isinstance(tags,dict) or set(tags)-set(ATTRS) or any(
                not isinstance(v,list) or len(v)!=len(tagged(t,k)) or any(not x.strip() for x in v) for k,v in tags.items()):
            add('COVER-01','覆盖标签格式不正确','按规范填写不重复的标签','coverage')
        else:
            if tagged(t,'home')-set(HOME) or any(tagged(t,b)-catalog.keys() for b in BANDS[1:]):
                add('COVER-01','能力标签未登记','核对功能目录和家居主题','coverage')
            for tag in tagged(t,'home') & set(HOME):
                if not home_supported(t,tag):
                    add('HOME-02','家居标签缺少题面及对应正向考点依据 '+tag,'核对主题或引用的房间、家电、权限语义','coverage','review')
            if tagged(t,'permission') and not t.get('security'):
                add('COVER-02','权限题缺少授权记录','补充操作对象、主体、范围及对照','security')
            for band in BANDS[1:]:
                for f in tagged(t,band):
                    base=f.split('.')[0]
                    if f in catalog and not comparison_supported(t,f,band):
                        add('COVER-04',f+' 对照标签缺少可核对的边界、异常或权限判据','补充约束、分支或对照条件，单独的标签不计覆盖','coverage')
                    if base in TOOLS and base not in str(t.get('tool_policy',{}))+str(t.get('points',{}))+str(t.get('security',[])):
                        add('COVER-02',f+' 只标记了覆盖，未见工具约束或判据','补齐可判定的对照条件','coverage')
        for call in records(t.get('tool_policy') or {},'calls'):
            name,args=call.get('name'),call.get('arguments',{})
            if not isinstance(args,dict):
                continue
            for value in action_values(name,args):
                if isinstance(value,str) and value in ACTIONS:
                    if not ACTIONS[value]['active']:
                        add('ACTION-01','未启动模式不能直接按动作调用 '+value,'核实专用触发方式和实际能力','tool_policy')
                    elif ACTIONS[value].get('ambiguous'):
                        add('ACTION-02','动作名称在清单中存在重名 '+value,'核实本轮实际枚举及业务含义','tool_policy','review')
        seen={}
        for d,items in t.get('points',{}).items():
            for j,item in enumerate(items,1):
                pt=point(item)
                yes=pt.get('yes','')
                if not isinstance(yes,str):
                    continue
                normalized=comparison_text(yes).casefold()
                if normalized and normalized in seen and seen[normalized]!=d:
                    add('POINT-13','跨维度重复评价同一行为','保留唯一归属，拆开请求、事实及文字交付')
                seen[normalized]=d
                clause = yes+' '+str(pt.get('no',''))
                if re.search(r'(?:回复质量|工具调用|上下文与记忆)(?:项|维度)?(?:的)?(?:得分|扣分|判分|及格|未通过|通过|满分|分数|评分结果)',clause):
                    add('POINT-14','判据依赖其他维度的评分结论','使用本项独立可用的原始证据')
                if d=='tools' and re.search(r'按回复判断|根据回答推断|回复正确|正确回答|不得虚报|如实(?:说明|回答)|回答准确|报出(?:音量|电量)|(?:依据|根据|通过)(?:用户|最终)?(?:回复|回答)(?:推断|认定|判断|核对)(?:是否)?(?:调用|使用|执行)',yes):
                    add('POINT-14','工具条款混入文字交付要求','工具仅核对请求；交付内容放在回复质量')
                if d=='reply' and (re.search(r'^(?:必须|应当|须|需要)?(?:调用|发起|禁止调用)\s*[a-z]+_',yes)
                        or re.search(r'^(?:未|没有|漏掉|漏|擅自)(?:发起|调用)\s*[a-z]+_',str(pt.get('no','')))):
                    add('POINT-14','回复条款要求发起工具请求','将调用要求放到工具调用维度')
                if d=='reply' and pt.get('category') not in (*CATEGORIES,None):
                    add('POINT-15','回复分类无效','选用事实准确性、任务满足度或表达适配度')
                if d!='reply' and (pt.get('critical') or 'category' in pt or 'core_reason' in pt):
                    add('POINT-15','仅回复质量可标核心或回复分类','改为普通独立考点')
                if pt.get('critical') and not reason_valid(pt.get('core_reason')):
                    add('POINT-16','缺少核心性依据','说明唯独缺少此项时为何无法实现主要目标')
                if not pt.get('critical') and 'core_reason' in pt:
                    add('POINT-16','普通项不应附核心标记依据','核对核心属性')
        groups=t.get('tool_score_groups',[])
        if not isinstance(groups,list) or any(not isinstance(g,dict) or not isinstance(g.get('calls'),list) or not all(type(x) is int for x in g['calls']) for g in groups):
            continue
        used=set()
        for g in groups:
            if g.get('reference_only') or 'render_cue' in g:
                continue
            calls=g.get('calls',[])
            if any(x in used for x in calls):
                add('GROUP-03','同一请求分配给多个工具评分组','同一逻辑请求的名称和参数合并为一组')
            used.update(calls)
        if not groups and len(t.get('points',{}).get('tools',[]))>1:
            add('GROUP-04','多个独立工具考点缺少评分组','将每个独立考点映射到实际可判断的请求、参数或禁止项','tool_score_groups','review')
        if re.search(r'(?:客厅|卧室|厨房|家里|书房).{0,6}(?:灯|窗帘|空调)',t['text']) and 'render_output' in str(t.get('tool_policy')):
            add('HOME-01','家居设备和机身灯效可能混淆','核实同步灯效不承担家庭设备控制','tool_policy','review')
        if re.search(r'帮我记一下|请记住|以后都记得|不要长期保存',t['text']) and not t.get('memory'):
            add('MEM-60','用户可能要求写入或限制记忆','确认范围和授权，核实是否需要记忆考点','memory','review')


def check_targets(spec,issues):
    target=spec.get('batch',{}).get('coverage_targets')
    if target is None:
        return
    if (not isinstance(target,dict) or set(target)-{'features','full','unavailable'} or type(target.get('full',False))!=bool
        or ('unavailable' in target and (not target.get('full') or not isinstance(target['unavailable'],list)
            or not all(isinstance(x,str) and x in feature_catalog() and x.partition('.')[0] in ENUM_PATHS and '.' in x
                       for x in target['unavailable']) or len(set(target['unavailable']))!=len(target['unavailable'])))
        or not isinstance(target.get('features',[]),list) or not all(isinstance(x,str) for x in target.get('features',[]))
        or len(set(target.get('features',[])))!=len(target.get('features',[]))):
        finding(issues,'COVER-01','功能覆盖目标格式错误','核实 batch.coverage_targets')
        return
    for gap in coverage(spec)['gaps']:
        finding(issues,'COVER-03',gap,'按真实能力补题或核对委托范围，不以禁止调用代替正常执行')


def insights(spec,issues):
    result={}
    axes=coverage(spec,issues)
    memory=memory_report(spec)
    similar=defaultdict(set)
    check_count=core=0
    for c,n,t in iter_turns(spec):
        k=f"{c['sample_id']}/T{n:02}"
        pts=t['points']
        policy=t.get('tool_policy',{})
        result[k]=dict(speaker=t.get('speaker','A'),task=t['task'],scene=PARENT.get(t['task'],'待迁移'),
            difficulty=t['difficulty'],text=t['text'],reply=t['reply'],special_rules=t.get('special_rules','N/A'),
            labels=[DIM[d] for d,x in pts.items() if d in DIM and x],points=pts,
            security=records(t,'security'),memory=records(t,'memory'),branches=t.get('branches',[]),
            tool_policy=policy,basis=t.get('basis',{}),complexity=t.get('complexity',{}),
            completion=c.get('completion',{}),sources=t.get('sources',[]),objective=c.get('task_goal',''),
            requirements=t.get('requirements',t['text']),alternatives=t.get('alternatives',c.get('expected_behavior','')),
            errors=[point(x).get('no') for v in pts.values() for x in v],evidence=t.get('evidence',''),
            preconditions=c.get('preconditions',[]),features=sorted(positives(t)))
        check_count+=sum(len(v) for v in pts.values())
        core+=sum(bool(point(x).get('critical')) for x in pts.get('reply',[]))
    # Pull in all descendants, not just the immediately following question.
    index=defaultdict(set)
    keys=defaultdict(set)
    dependents=defaultdict(set)
    for key,t in result.items():
        for source in list(t['sources'])+[x.get('source') for x in t['security']+t['memory'] if isinstance(x,dict)]:
            if isinstance(source,str):
                dependents[source].add(key)
        for field,token in (('security','resource'),('memory','fact')):
            for x in t[field]:
                if isinstance(x.get(token),str) and x[token]:
                    keys[key].add((field,x[token]))
        for call in records(t['tool_policy'],'calls'):
            for arg in call.get('arguments') or {}:
                keys[key].add(('parameter',call.get('name'),arg))
        # Index each tested feature, not the entire combination on a turn.
        for feature in t['features']:
            keys[key].add(('feature',feature))
        for token in keys[key]:
            index[token].add(key)
        if 'delay_seconds' in str(t['tool_policy']) or re.search('分钟|小时|推迟',t['text']):
            index['duration'].add(key)
    for i in issues:
        code=i.get('code','')
        k=i.get('key') or '/'.join([i.get('session') or '',i.get('turn') or ''])
        if k in result:
            similar[code].add(k)
            for token in keys[k]:
                similar[code].update(index[token])
            if code=='TOOL-20':
                similar[code].update(index['duration'])
    for targets in similar.values():
        queue=list(targets)
        while queue:
            for child in dependents.get(queue.pop(),()):
                if child not in targets:
                    targets.add(child)
                    queue.append(child)
    metrics={'题量' :len(result),'会话':len(spec['cases']),'原子考点':check_count,'回复核心项':core,
             '说话人数':len({v['speaker'] for v in result.values() if isinstance(v['speaker'],str)}),'涉及身份数':len(memory['speakers']),'功能覆盖缺口':len(axes['gaps']),
             '已设计的指定功能':str(axes['drafted'])+'/'+str(axes['planned']) if axes['planned'] else '未指定',
             '指定功能覆盖':str(axes['designed'])+'/'+str(axes['planned']) if axes['planned'] else '未指定',
             '阻断问题':sum(i.get('level') in ('error','pending') for i in issues),
             '未确认风险':sum(i.get('level')=='review' and not i.get('reviewed') for i in issues)}
    for name,prefix in {'已发现重复扣分':'POINT-13','维度依赖':'POINT-14','安全与权限问题':('AUTH-','SEC-'),
            '记忆来源与间隔问题':'MEM-','工具声明问题':'ARG-','需求缺口':'REQ-'}.items():
        metrics[name]=sum(i.get('code','').startswith(prefix) and not i.get('reviewed') for i in issues)
    return dict(turns=result,coverage=axes,metrics=metrics,similar={k:sorted(v) for k,v in similar.items()},memory=memory)
