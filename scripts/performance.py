"""Measure only observed events. This sidecar never participates in receipt or export validation."""
import json
import os
from contextlib import contextmanager
from contextvars import ContextVar
import threading
import time
from uuid import uuid4

from native_session import Native, Unavailable, observe_events

# The scheduler records the time at which a group became runnable, including
# time spent waiting for an executor thread. Later retries get their own clock.
_runnable = ContextVar('runnable', default=None)


def scheduled(at, group, fn, *args):
    token = _runnable.set((at, group))
    try:
        return fn(*args)
    finally:
        _runnable.reset(token)


def settings(provider):
    import native_transport
    native = type(provider) is Native
    def workers(key, default):
        value = os.environ.get(key, str(default))
        if not native:
            return 1
        if value not in tuple(map(str, range(1, 9))):
            raise ValueError(key + ' 应为 1 到 8')
        return int(value)
    total = workers('BUMI_WORKERS', 8)
    return dict(workers=total,transport=native_transport.mode() if native else 'custom',
                author_workers=min(total, workers('BUMI_AUTHOR_WORKERS', total)),
                review_workers=min(total, workers('BUMI_REVIEW_WORKERS', total)),
                adaptive=native and os.environ.get('BUMI_ADAPTIVE') == '1',
                incremental=os.environ.get('BUMI_INCREMENTAL','1')=='1',
                compact_input=native and os.environ.get('BUMI_COMPACT_INPUT','1') == '1',
                compact_output=native and os.environ.get('BUMI_COMPACT_OUTPUT','1') == '1',
                timeout=getattr(provider, 'timeout', None))


def _write(store, job, kind, data):
    with store.connect() as db:
        db.execute('INSERT INTO perf(job,kind,at,data) VALUES(?,?,?,?)',
                   (job,kind,time.time(),json.dumps(data,ensure_ascii=False,allow_nan=False)))


def records(store, job):
    with store.connect() as db:
        rows = db.execute('SELECT kind,at,data FROM perf WHERE job=? ORDER BY rowid',(job,)).fetchall()
    return [dict(kind=kind,at=at,**json.loads(data)) for kind,at,data in rows]


def _duration(start, end):
    return round(max(0,end-start),4) if start is not None and end is not None else None


class Window:
    """One admission controller for actual calls only. Coordinators never take slots."""
    def __init__(self, store, state):
        self.store, self.job = store, state['id']
        f = state['frozen']
        self.limit = f.get('workers',1)
        self.adaptive = f.get('adaptive',False)
        self.effective = min(3,self.limit) if self.adaptive else self.limit
        self.roles = {'A':f['author_workers'],'B':f.get('review_workers',1)}
        self.active = {'A':0,'B':0}
        self.waiting = []
        self.failed = None
        self.successes = 0
        self.limited = False
        self.cv = threading.Condition()
        # Process termination may leave a job pending or in repair, not paused.
        # The admission cap is retained even between a notice and a checkpoint.
        with store.connect() as db:
            prior=db.execute("SELECT data FROM perf WHERE job=? AND kind IN ('run','capacity') "
                             "ORDER BY rowid DESC LIMIT 1",(self.job,)).fetchone()
        if prior:
            previous=json.loads(prior[0])
            self.effective=max(1,min(self.limit,previous['effective']))
            self.limited=bool(previous.get('limited')) or bool(summary(store,self.job)['limited'])
        _write(store,self.job,'run',dict(effective=self.effective,cycle=state['cycle'],limited=self.limited))

    def stop(self, exc):
        with self.cv:
            if self.failed is None:
                self.failed=exc
            self.cv.notify_all()

    def check(self):
        if self.failed is not None:
            raise Unavailable(str(self.failed)) from self.failed

    def _adjust(self,n,reason):
        self.effective=max(1,min(n,self.limit))
        self.successes=0
        _write(self.store,self.job,'capacity',dict(effective=self.effective,reason=reason,limited=self.limited))
        self.cv.notify_all()

    def _can_run(self,ticket):
        if self.failed or sum(self.active.values())>=self.effective:
            return bool(self.failed)
        return next((t for t in self.waiting if self.active[t[1]]<self.roles[t[1]]),None)==ticket

    @contextmanager
    def request(self,state,role,key,request,cached,*,recoverable=()):
        track = uuid4().hex
        queued,group = _runnable.get() or (time.monotonic(),None)
        _runnable.set(None)
        if isinstance(request['data'],dict):
            group=request['data'].get('group',group)
        times={}
        retries=[]
        code=None
        limited=0
        info=dict(id=track,role=role,key=key,group=group,cycle=state['cycle'],
                  probe=False,group_blind=role=='blind' and '_pipeline_group' in state,cached=cached,
                  input_chars=len(json.dumps(request,ensure_ascii=False,separators=(',',':'))))
        if info['group_blind']:
            info.update(group_ids=list(state['_pipeline_group']), batch_turns=len(request['data']))
        if role=='author' and isinstance(request['data'],dict) and 'group' in request['data']:
            info['attempt']=request['data'].get('rejection',{}).get('attempt',0)+1
            info['group_revision']=state.get('group_revisions',{}).get(str(group),0)
        side='A' if role in ('author','repair') else 'B'
        ticket=(track,side)
        admitted=False
        ok=False
        def observe(event,**fields):
            nonlocal code,limited
            now=time.monotonic()
            times.setdefault(event,now)
            if event not in ('native_error','native_retry'):
                return
            code=fields.get('code','unknown')
            if event=='native_retry':
                retries.append(dict(code=code,after_s=_duration(times.get('request_sent'),now)))
            if fields.get('limited'):
                with self.cv:
                    limited+=1
                    self.limited=True
                    self._adjust(self.effective-1,'原生服务明确限流')
            _write(self.store,self.job,'notice',dict(id=track,retry=event=='native_retry',
                   limited=bool(fields.get('limited')),code=code))

        _write(self.store,self.job,'queue',info)
        try:
            if not cached:
                with self.cv:
                    self.waiting.append(ticket)
                    self.cv.wait_for(lambda:self._can_run(ticket))
                    self.waiting.remove(ticket)
                    self.check()
                    self.active[side]+=1
                    admitted=True
                    times['start']=time.monotonic()
                    _write(self.store,self.job,'start',dict(id=track,active=sum(self.active.values())))
            with observe_events(observe):
                yield times
            ok=True
        except BaseException as exc:
            code=code or type(exc).__name__
            # The group coordinator drains independent work before pausing a
            # recoverable request. A global failure still closes the whole window.
            if (not isinstance(exc,recoverable) and
                    ('_pipeline_group' not in state or not isinstance(exc,(Unavailable,ValueError,OSError)))):
                self.stop(exc)
            raise
        finally:
            now=time.monotonic()
            if admitted:
                with self.cv:
                    self.active[side]-=1
                    if self.adaptive and not self.limited and ok and self.effective<self.limit:
                        self.successes+=1
                        if self.successes>=self.effective:
                            self._adjust(self.effective+1,'本档请求完成，逐级增加并发')
                    self.cv.notify_all()
            sent,first,end=map(times.get,('request_sent','first_text','response_end'))
            # The server announces retries but may not publish the actual backoff.
            # Preserve observable notice intervals separately from true retry cost.
            notice=times.get('native_retry')
            resumed=next((t for t in (first,end,now) if t and notice and t>=notice),None)
            _write(self.store,self.job,'request',dict(**info,ok=ok,code=code,limited=limited,
                   issued=admitted,queue_s=_duration(queued,times.get('start')),
                   init_s=_duration(times.get('process_start'),sent),
                   first_text_s=_duration(sent,first),generation_s=_duration(first,end),
                   response_s=_duration(sent,end),validation_s=_duration(times.get('received'),now),
                   total_s=_duration(queued,now),retries=retries,
                   retry_window_s=_duration(notice,resumed),
                   transport_fallback='transport_fallback' in times,
                   fallback_s=_duration(sent,times.get('transport_fallback')),
                   retry_s=None if retries else 0,output_chars=times.get('output_chars')))


def milestone(store,state,stage):
    if state.get('sample_probe') or state['cycle'] or state['mode']!='create':
        return
    _write(store,state['id'],'milestone',dict(stage=stage))


def first_result(state):
    from review_state import flatten
    keys=set(flatten(state['doc'])) if state.get('doc') else set()
    required=set(state.get('eligible',[]))
    changed=set(state.get('candidates',{}))
    reviewed=keys==set(state.get('seals',{}))==set(state.get('review',{})) and len(keys)==state['target']
    human={i['key'] for i in state.get('issues',[]) if i.get('decision')=='human' and i.get('key')}
    if state.get('frozen',{}).get('report_first'):
        from review_state import digest
        marker=state.get('initial_report') or {}
        ready=bool(reviewed and state['status'] in ('passed','reviewed') and not state.get('error')
                   and marker.get('turns')==marker.get('checked')==len(keys)
                   and marker.get('status')==state['status'] and marker.get('sha256')
                   and marker.get('source')==digest(state['source']))
        return dict(ready=ready,report_ready=ready,eligible=len(required),previewed=0,
                    human=marker.get('human',len(human)),checked=len(state.get('review',{})),
                    issues=len(state.get('issues',[])),status=state['status'])
    ready=reviewed and (state['status']=='passed' or
          (state['status']=='preview' and bool(required) and required<=changed) or
          (state['status']=='waiting' and not required and bool(human) and not state.get('error')))
    return dict(ready=ready,eligible=len(required),previewed=len(required & changed),
                human=len(human),original_human=len(human-required),
                missing_previews=len(required-changed),
                checked=len(state.get('review',{})),status=state['status'])


def finish(store,state):
    if state.get('failed_groups'):
        return  # Retriable group rejections are recorded by Store.save.
    if state['mode']!='create':
        _write(store,state['id'],'outcome',dict(status=state['status'],ready=False))
        return
    if state['mode']=='create' and not state['cycle'] and state['status'] in (
            'reviewed','preview','passed','waiting','author_rejected'):
        with store.connect() as db:
            if db.execute("SELECT 1 FROM perf WHERE job=? AND kind='outcome'", (state['id'],)).fetchone():
                return
        result=first_result(state)
        if result['ready']:
            store.audit_calls(state['id'],state.get('receipt_hashes',{}))
        _write(store,state['id'],'outcome',result)


def summary(store,k):
    state=store.get(k)
    f=state['frozen']
    limit=f.get('workers',f.get('author_workers',1))
    with store.connect() as db:
        origin=db.execute('SELECT MIN(at) FROM events WHERE job=?',(k,)).fetchone()[0]
    stats=dict(limit=limit,effective=limit,peak=0,retries=0,limited=0,reason='',elapsed_s=None,
               eligible=0,previewed=0,human=0,ready=False,checked=0,milestones={},calls=0,cache_hits=0)
    active=set()
    queued=set()
    end=None
    # Measure from the previous completed author response to the first
    # admission of the next business attempt. A cache replay is not a retry.
    author_queue={}
    completed={}
    resubmissions={}
    events=records(store,k)
    for e in events:
        kind=e['kind']
        if kind=='run':
            active.clear()
            queued.clear()
            stats['effective']=e['effective']
        elif kind=='queue' and not e['cached']:
            queued.add(e['id'])
            if e.get('role')=='author' and e.get('attempt'):
                author_queue[e['id']]=(e['group'],e.get('group_revision',0),e['attempt'])
        elif kind=='start':
            active.add(e['id'])
            queued.discard(e['id'])
            stats['peak']=max(stats['peak'],e['active'])
            stats['calls']+=1
            if e['id'] in author_queue:
                group,revision,attempt=author_queue[e['id']]
                if attempt>1:
                    resubmissions.setdefault((group,revision,attempt),dict(group=group,revision=revision,attempt=attempt,
                        gap_s=_duration(completed.get((group,revision,attempt-1)),e['at'])))
        elif kind=='capacity':
            stats.update(effective=e['effective'],reason=e['reason'])
        elif kind=='notice':
            stats['retries']+=e['retry']
            stats['limited']+=e['limited']
        elif kind=='request':
            active.discard(e['id'])
            queued.discard(e['id'])
            stats['cache_hits']+=e['cached']
            attempt=author_queue.pop(e['id'],None)
            if attempt and e.get('ok') and e.get('issued'):
                completed[attempt]=e['at']
        elif kind=='milestone':
            stats['milestones'].setdefault(e['stage'],_duration(origin,e['at']))
        elif kind=='group_rejected' and state.get('failed_groups') and state['status']=='author_rejected':
            end=e['at']
            stats.update({a:v for a,v in e.items() if a not in ('kind','at')})
        elif kind=='outcome' and end is None:
            end=e['at']
            # Retain a first-pass counter alongside the live lifetime counters.
            stats['first_pass']={a:stats[a] for a in ('calls','cache_hits','peak','retries','limited')}
            stats['first_pass']['elapsed_s']=_duration(origin,end)
            stats.update({a:v for a,v in e.items() if a not in ('kind','at')})
    if events:
        stats['elapsed_s']=_duration(origin,end if end is not None else time.time())
    stats.update(active=len(active),queued=len(queued),resubmissions=list(resubmissions.values()))
    if f.get('report_first'):
        stats.update(deadline_s=600,within_10m=bool(stats['ready'] and end is not None and 0<=end-origin<=600))
        if stats.get('report_ready'):
            stats['milestones']['report']=stats['elapsed_s']
    else:
        stats.update(deadline_s=1200,within_20m=bool(stats['ready'] and 0<=end-origin<=1200))
    return stats
