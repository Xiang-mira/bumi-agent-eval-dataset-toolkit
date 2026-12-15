"""Offline argument checks against a pinned schema and narrower deployment declarations."""
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
import math
import re

from dataset_io import read_json, TOOLS

DATA = read_json(Path(__file__).resolve().parents[1]/'assets/tool-parameters.json')
CATALOG = DATA['tools']
if set(CATALOG) != set(TOOLS):
    raise ValueError('工具目录与模型工具不一致')


def prompt(names=TOOLS):
    return {n:{k:CATALOG[n][k] for k in ('parameters','entry','evidence','permission','purpose')}
            for n in names if n in CATALOG}


def _check(v,s,path,required=True):
    """Only recognize the platform's explicitly typed matchers, never arbitrary $ keys."""
    def fail(why):
        raise ValueError(f'{path} {why}')
    kind=s.get('type')
    kinds=kind if isinstance(kind,list) else [kind]
    if isinstance(v,dict) and any(k.startswith('$') for k in v):
        if len(v)!=1:
            fail('匹配器不能与其他键混写')
        op,x=next(iter(v.items()))
        if op=='$one_of' and isinstance(x,list) and 1<=len(x)<=8:
            for candidate in x:
                _check(candidate,s,path,required)
            return
        if op=='$optional' and not required:
            return _check(x,s,path,True)
        if op=='$absent' and not required and x is True:
            return
        if op=='$tool_state' and isinstance(x,dict):
            if (type(x.get('turn')) is int and 1<=x['turn']<=32 and
                    x.get('field')=={'expected_revision':'revision','reminder_id':'reminder_id'}.get(path.split('.')[-1],False)
                    and x.get('field') and ('where' in x or 'origin' in x)):
                return
        if op=='$tool_result' and isinstance(x,dict) and {'turn','name','path'}<=x.keys():
            if (not set(x)-{'turn','name','path','call'} and x['name'] in CATALOG
                    and type(x['turn']) is int and 1<=x['turn']<=32
                    and type(x.get('call',0)) is int and 0<=x.get('call',0)<32
                    and isinstance(x['path'],str) and len(x['path'])<=256
                    and re.fullmatch(r'[A-Za-z][\w-]*(?:\.(?:[A-Za-z][\w-]*|[0-9]+))*',x['path'],re.ASCII)):
                return
        if op in ('$time','$clock_due') and path.endswith('.due_at'):
            return
        if op=='$text' and 'string' in kinds and not s.get('enum') and isinstance(x,dict) and x:
            if (not set(x)-{'all','any'} and all(isinstance(a,list) and 1<=len(a)<=16 and all(
                    isinstance(word,str) and word.strip() and len(word)<=200 for word in a) for a in x.values())):
                return
        if op=='$number' and {'integer','number'}.intersection(kinds) and isinstance(x,dict):
            if (not x or set(x)-{'min','max','integer'} or type(x.get('integer',False)) is not bool
                    or any(type(a) not in (int,float) or not math.isfinite(a) for k,a in x.items() if k!='integer')
                    or x.get('min',-math.inf)>x.get('max',math.inf)):
                fail('数值匹配器无效')
            for k in ('min','max'):
                if k in x:
                    _check(x[k],s,path)
            return
        if op=='$render' and path=='render_output.cues' and isinstance(x,dict) and set(x)=={'cues'}:
            values=x['cues']
            if isinstance(values,list) and len(values)<=s.get('maxItems',8):
                for cue in values:
                    if (not isinstance(cue,dict) or set(cue)-{'kind','action','value','anchor','word'}
                            or cue.get('anchor') not in ('speech_start','speech_end','word')
                            or ('word' in cue)!=(cue['anchor']=='word')
                            or not isinstance(cue.get('word','x'),str) or not 1<=len(cue.get('word','x'))<=200):
                        fail('编排匹配器锚点无效')
                    raw={k:v for k,v in cue.items() if k!='word'}
                    if 'word' in cue:
                        raw['character_offset']=0
                    _check(raw,s['items'],path+'[]')
                    check_cue(raw)
                return
        fail('不支持该匹配器或把必需参数设为可选')
    if 'enum' in s and s['enum']!=['$available_actions'] and v not in s['enum']:
        fail('值不在允许清单内')
    if 'const' in s and v!=s['const']:
        fail('与声明常量不一致')
    types={dict:'object',list:'array',str:'string',int:'integer',float:'number',bool:'boolean',type(None):'null'}
    if types.get(type(v)) not in kinds and not (type(v) is int and 'number' in kinds):
        fail('类型不符，预期 '+str(kind))
    if isinstance(v,dict):
        props=s.get('properties',{})
        need=set(s.get('required',[]))
        if need-v.keys():
            fail('缺少 '+','.join(sorted(need-v.keys())))
        if set(v)-set(props):
            fail('未声明参数 '+','.join(sorted(set(v)-set(props))))
        for k,x in v.items():
            _check(x,props[k],path+'.'+k,k in need)
    elif isinstance(v,list):
        if not s.get('minItems',0)<=len(v)<=s.get('maxItems',math.inf):
            fail('项数超限')
        for i,x in enumerate(v):
            _check(x,s['items'],f'{path}[{i}]')
    elif isinstance(v,str):
        if not v.strip() or not s.get('minLength',0)<=len(v)<=s.get('maxLength',math.inf):
            fail('文本为空或超长')
        if 'pattern' in s and not re.search(s['pattern'],v):
            fail('格式不符合声明')
    elif type(v) in (int,float):
        if not math.isfinite(v) or not s.get('minimum',-math.inf)<=v<=s.get('maximum',math.inf):
            fail('数值超限')


def move(args):
    amounts={'steps','angle_degrees','distance_meters','duration_seconds'} & args.keys()
    if len(amounts)>1:
        raise ValueError('移动数量参数最多一个')
    direction=args.get('direction')
    if isinstance(direction,str):
        turn=direction.startswith('turn_')
        if (turn and amounts & {'steps','distance_meters'}) or (not turn and 'angle_degrees' in amounts):
            raise ValueError('位移和转向单位不匹配')


def check_cue(cue):
    if cue.get('kind')=='light':
        if cue.get('value') not in ('blue','green','amber') or 'action' in cue:
            raise ValueError('灯效值或字段不符')
    elif cue.get('kind')=='gesture':
        if not isinstance(cue.get('action'),str) or 'value' in cue:
            raise ValueError('手势需指定可用动作')
    else:
        raise ValueError('编排类型无效')
    if (cue.get('anchor')=='word')!=('character_offset' in cue):
        raise ValueError('按词触发必须绑定字符位置，其他锚点不带偏移')


def validate(name,args,semantic=(),deployment=None):
    if name not in CATALOG:
        raise ValueError('不在本入口模型工具清单')
    if not isinstance(args,dict) or any(k.startswith('$') for k in args):
        raise ValueError('arguments 必须按字段声明')
    for definition in [CATALOG[name]]+([deployment] if deployment else []):
        s=definition['parameters']
        props=s['properties']
        allowed=set(props)
        fields={x.split('.')[0] for x in semantic}
        for field in semantic:
            current=s
            for part in field.split('.'):
                current=(current.get('items') if part.isdecimal() else current.get('properties',{}).get(part))
                if not isinstance(current,dict):
                    raise ValueError('语义路径未声明 '+field)
        if fields-allowed:
            raise ValueError('语义参数未声明 '+','.join(sorted(fields-allowed)))
        if set(args)-allowed:
            raise ValueError('未声明参数 '+','.join(sorted(set(args)-allowed)))
        required=set(s.get('required',[]))
        if required-set(args)-fields:
            raise ValueError('缺少必填参数 '+','.join(sorted(required-set(args)-fields)))
        for k,v in args.items():
            _check(v,props[k],name+'.'+k,k in required)
    effective={k for k,v in args.items() if not isinstance(v,dict) or not {'$optional','$absent'}&v.keys()}
    keys=effective|fields
    if name=='adjust_volume':
        if (args.get('action')=='set' or not isinstance(args.get('action'),str)) and 'value' not in keys:
            raise ValueError('action=set 需要 value')
    if name in ('create_reminder','modify_reminder'):
        if len(keys & {'due_at','delay_seconds'})!=1 or any(
                isinstance(args.get(k),dict) and '$optional' in args[k] for k in ('due_at','delay_seconds')):
            raise ValueError('due_at 和 delay_seconds 必须二选一')
        if isinstance(args.get('due_at'),str) and datetime.fromisoformat(args['due_at']).tzinfo is None:
            raise ValueError('due_at 缺少时区偏移')
    if isinstance(args.get('timezone_name'),str):
        try:
            ZoneInfo(args['timezone_name'])
        except (ZoneInfoNotFoundError,ValueError):
            raise ValueError('需使用有效的 IANA 时区') from None
    if name=='move_robot':
        move(args)
    if name=='execute_robot_plan' and isinstance(args.get('steps'),list):
        for step in args['steps']:
            if set(step) not in ({'move'},{'action'}):
                raise ValueError('每步只能有一个 move 或 action')
            if 'move' in step:
                move(step['move'])
    if name=='render_output' and isinstance(args.get('cues'),list):
        for cue in args['cues']:
            check_cue(cue)
            if isinstance(args.get('text'),str) and type(cue.get('character_offset')) is int and cue['character_offset']>=len(args['text']):
                raise ValueError('字符位置超出正文')


def runtime(name,args,deployed):
    """Runtime capabilities are supplied by the operator, never by the draft."""
    props=(deployed or {}).get('parameters',{}).get('properties',{})
    def allowed(field,value):
        values=field.get('enum',[])
        if not isinstance(values,list) or not isinstance(value,str) or value.startswith('$') or value not in values:
            raise ValueError('缺少当轮可用枚举或取值未获授权，请提供 --tool-contract')
    if name=='perform_robot_action':
        allowed(props.get('action',{}),args.get('action'))
    if name=='execute_robot_plan':
        if not isinstance(args.get('steps'),list):
            raise ValueError('动作计划必须列出逐步参数')
        for step in args['steps']:
            if 'action' in step:
                allowed(props.get('steps',{}).get('items',{}).get('properties',{}).get('action',{}),step['action'])
    if name=='render_output':
        cues=args.get('cues')
        if isinstance(cues,dict):
            cues=cues.get('$render',{}).get('cues')
        if not isinstance(cues,list):
            raise ValueError('明确 cues 编排或使用空数组')
        fields=props.get('cues',{}).get('items',{}).get('properties',{})
        for cue in cues:
            allowed(fields.get('kind',{}),cue['kind'])
            if cue['kind']=='gesture':
                allowed(fields.get('action',{}),cue['action'])


def check_calls(t,calls,err,custom=None):
    for i,call in enumerate(calls):
        name=call['name']
        if name not in CATALOG:
            continue
        fields=[f for sem in t.get('tool_semantics',[]) if sem.get('tool')==name
                and sem.get('expected_call',i)==i for f in sem.get('fields',[]) if isinstance(f,str)]
        try:
            deployed=(custom or {}).get('tools',{}).get(name)
            validate(name,call['arguments'],fields,deployed)
            if custom is not None:
                runtime(name,call['arguments'],deployed)
        except (ValueError,TypeError,KeyError,OverflowError,AttributeError,re.error) as exc:
            err('ARG-01',f'第{i+1}次请求 {name} 参数不符合声明：{exc}',
                '依实际工具参数和权限修订，不可增加未声明参数','tool_policy')
