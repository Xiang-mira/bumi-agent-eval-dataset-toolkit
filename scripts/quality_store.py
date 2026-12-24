"""Project-scoped durable tasks and append-only audit trail for the local inspector."""
import json
import os
import sqlite3
import time
from contextlib import closing, contextmanager
from pathlib import Path

from review_state import digest,signature


def dump(x):
    return json.dumps(x,ensure_ascii=False,separators=(',',':'),allow_nan=False)


def project_root(folder,project):
    if not isinstance(project,str) or not project.strip():
        raise ValueError('需要明确项目名称')
    return Path(folder)/digest(project.strip())[:24]


class Store:
    def __init__(self,root,project):
        self.path=project_root(root,project)
        self.path.mkdir(exist_ok=True,parents=True)
        self.db=self.path/'quality.sqlite3'
        with self.connect() as db:
            db.executescript("""
              CREATE TABLE IF NOT EXISTS perf(job TEXT,kind TEXT,at REAL,data TEXT);
              CREATE INDEX IF NOT EXISTS perf_job ON perf(job);
              CREATE TABLE IF NOT EXISTS progress(job TEXT PRIMARY KEY,stage TEXT,done INTEGER,total INTEGER);
              CREATE TABLE IF NOT EXISTS jobs(id TEXT PRIMARY KEY,version INTEGER,state TEXT);
              CREATE TABLE IF NOT EXISTS samples(id INTEGER PRIMARY KEY,job TEXT,revision INTEGER,
                       seq INTEGER,request TEXT,report TEXT,draft TEXT,count INTEGER);
              CREATE INDEX IF NOT EXISTS sample_jobs ON samples(job,revision,id);
              CREATE TABLE IF NOT EXISTS events(job TEXT,version INTEGER,kind TEXT,at REAL,data TEXT,
                       previous TEXT,hash TEXT,PRIMARY KEY(job,version));
              CREATE TABLE IF NOT EXISTS calls(job TEXT,key TEXT,receipt TEXT,result TEXT,PRIMARY KEY(job,key));
              CREATE TABLE IF NOT EXISTS rules(id TEXT,version INTEGER,state TEXT,rule TEXT,PRIMARY KEY(id,version));
              CREATE TABLE IF NOT EXISTS tips(event TEXT PRIMARY KEY,item TEXT);
              CREATE TABLE IF NOT EXISTS tip_refs(event TEXT,job TEXT,revision INTEGER,
                       PRIMARY KEY(event,job),FOREIGN KEY(event) REFERENCES tips(event));
              CREATE INDEX IF NOT EXISTS tip_jobs ON tip_refs(job);
              CREATE TABLE IF NOT EXISTS metadata(name TEXT PRIMARY KEY,value TEXT);
            """)

        # Upgrade old project files without discarding existing lesson IDs or histories.
        with self.connect() as db:
            if not db.execute("SELECT 1 FROM metadata WHERE name='tip_refs'").fetchone():
                for k,v,raw in db.execute("SELECT id,version,state FROM jobs WHERE json_extract(state,'$.learned') IS NOT NULL"):
                    s=json.loads(raw)
                    if s.get('status')=='passed' and s.get('purpose')=='production' and s.get('learned'):
                        self._reference(db,signature(s['source']),s['learned']['tips'],k,v)
                db.execute("INSERT INTO metadata VALUES('tip_refs','1')")

    @contextmanager
    def connect(self):
        with closing(sqlite3.connect(self.db,timeout=15)) as db,db:
            db.execute('BEGIN IMMEDIATE')
            yield db

    @contextmanager
    def executing(self,k):
        # The OS releases this advisory lock when a runner exits unexpectedly.
        with (self.path/(digest(k)+'.lock')).open('a+b') as f:
            if not f.tell():
                f.write(b'1')
                f.flush()
            f.seek(0)
            try:
                if os.name=='nt':
                    import msvcrt
                    msvcrt.locking(f.fileno(),msvcrt.LK_NBLCK,1)
                else:
                    import fcntl
                    fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB)
            except OSError:
                raise ValueError('本批次已有任务在执行') from None
            yield

    def audit_calls(self,k,expected=None,*,recovering=False):
        with self.connect() as db:
            return self._audit_calls(db,k,expected,recovering=recovering)

    @staticmethod
    def _audit_calls(db,k,expected=None,*,recovering=False):
        sessions=set()
        recorded={}
        for call,raw,result in db.execute('SELECT key,receipt,result FROM calls WHERE job=?',(k,)):
            r=json.loads(raw)
            if (not isinstance(r,dict) or r.get('output')!=digest(json.loads(result)) or
                not isinstance(r.get('thread'),str) or not r['thread'] or
                r['thread'] in sessions or r.get('status')!='completed'):
                raise ValueError('任务收据损坏或会话重复')
            sessions.add(r['thread'])
            recorded[call]=digest(r)
        # A crash can leave verified calls ahead of the last job checkpoint.
        # Recovery tolerates extras only. Publication always requires exact equality.
        if expected is not None and (not expected or not expected.items() <= recorded.items()
                                     or (not recovering and len(recorded)!=len(expected))):
            raise ValueError('模型回执与本次作业的完整记录不符，暂停处理')
        return len(sessions)

    def progress(self,k,stage,done,total):
        # Progress is transient. Only completed, versioned records can authorize delivery.
        with self.connect() as db:
            db.execute('INSERT OR REPLACE INTO progress VALUES(?,?,?,?)',(k,stage,done,total))

    def poll(self,k):
        with self.connect() as db:
            result=db.execute("""SELECT j.version,json_extract(j.state,'$.status'),p.stage,p.done,p.total
                              FROM jobs j LEFT JOIN progress p ON j.id=p.job WHERE j.id=?""",(k,)).fetchone()
        if not result:
            raise ValueError('未找到本项目的任务')
        version,status,stage,done,total=result
        return dict(version=version,status=status,progress=dict(stage=stage,done=done,total=total) if stage else None)

    # Sampling has its own revision. A draft must never change the task, trigger
    # a model call, or invalidate a previously verified delivery.
    @staticmethod
    def _sample_head(db,k,v):
        return db.execute('SELECT id,seq,request FROM samples WHERE job=? AND revision=? ORDER BY id DESC LIMIT 1',
                          (k,v)).fetchone()

    def samples(self,k,v):
        with self.connect() as db:
            head=self._sample_head(db,k,v)
            current=None
            if head:
                report,draft=db.execute('SELECT report,draft FROM samples WHERE id=?',(head[0],)).fetchone()
                report=json.loads(report)
                current=dict(token=list(head[:2]),draft=json.loads(draft),settings=report['settings'],
                             distribution=report['distribution'],inclusionCounts=report['inclusionCounts'])
            history=[dict(id=i,version=r,count=n) for i,r,n in db.execute(
                'SELECT id,revision,count FROM samples WHERE job=? AND revision<=? ORDER BY id DESC',(k,v))
                if not head or i!=head[0]]
            return dict(current=current,history=history)

    def sample_report(self,k,i):
        with self.connect() as db:
            row=db.execute('SELECT report,draft FROM samples WHERE job=? AND id=?',(k,i)).fetchone()
            if not row:
                raise ValueError('找不到本批次的抽检记录')
            return dict(report=json.loads(row[0]),draft=json.loads(row[1]))

    def save_sample(self,k,v,token,request,draft,report=None):
        if not isinstance(request,str) or not 1<=len(request)<=64 or not isinstance(draft,dict):
            raise ValueError('缺少抽检草稿或保存编号')
        rows=draft.get('rows')
        if (not isinstance(rows,list) or not rows or any(
                not isinstance(x,list) or len(x)!=4 or not all(isinstance(t,str) for t in x) or
                x[1] not in ('target','session','source') or x[2] not in ('todo','ok','issue') or
                len(x[3])>1500 or x[2]=='issue' and not x[3].strip() for x in rows)):
            raise ValueError('抽检记录格式错误')
        keys=[x[0] for x in rows]
        if (len(set(keys))!=len(keys) or draft.get('selected') not in [*keys,None] or
                draft.get('filter') not in ('all','hints','todo','ok','issue')):
            raise ValueError('抽检题号或筛选项错误')
        request=digest([request,token,draft,report])
        with self.executing(k), self.connect() as db:
            if not db.execute('SELECT 1 FROM jobs WHERE id=? AND version=?',(k,v)).fetchone():
                raise ValueError('批次已换版，无法覆盖新版本')
            head=self._sample_head(db,k,v)
            if head and head[2]==request:  # retry after a lost acknowledgement
                return dict(token=list(head[:2]))
            if token!=(list(head[:2]) if head else None):
                raise ValueError('其他窗口已更新抽检记录，请下载本页副本并重新载入')
            if report is not None:
                from review_state import flatten
                doc=json.loads(db.execute('SELECT state FROM jobs WHERE id=?',(k,)).fetchone()[0])['doc']
                if (not isinstance(report,dict) or report.get('job')!=k or report.get('version')!=v or
                        not isinstance(report.get('settings'),dict) or not isinstance(report.get('distribution'),list) or
                        not isinstance(report.get('inclusionCounts'),dict) or
                        keys!=[r['key'] for r in report['rows']] or not set(keys)<=flatten(doc).keys()):
                    raise ValueError('抽检报告与本批题号不匹配')
                i=db.execute('INSERT INTO samples(job,revision,seq,request,report,draft,count) VALUES(?,?,1,?,?,?,?)',
                             (k,v,request,dump(report),dump(draft),len(rows))).lastrowid
                return dict(token=[i,1])
            if not head:
                raise ValueError('先抽取样本后再保存进度')
            i,seq,_=head
            old=json.loads(db.execute('SELECT draft FROM samples WHERE id=?',(i,)).fetchone()[0])
            if [x[:2] for x in old['rows']]!=[x[:2] for x in rows]:
                raise ValueError('抽检题号、顺序或来源已变化，请重新抽取')
            db.execute('UPDATE samples SET seq=?,request=?,draft=? WHERE id=?',(seq+1,request,dump(draft),i))
            return dict(token=[i,seq+1])

    def check_sample(self,k,v,token,key):
        # Caller holds executing(k) through the feedback transaction.
        with self.connect() as db:
            head=self._sample_head(db,k,v)
            if not head or list(head[:2])!=token:
                raise ValueError('其他窗口已更新抽检记录，已阻止提交旧反馈')
            draft=json.loads(db.execute('SELECT draft FROM samples WHERE id=?',(head[0],)).fetchone()[0])
            if not any(x[0]==key and x[2]=='issue' for x in draft['rows']):
                raise ValueError('请先保存这道题的抽检问题')

    def list_jobs(self):
        with self.connect() as db:
            return [dict(id=k,version=v,status=s,title=name) for k,v,s,name in db.execute(
                "SELECT id,version,json_extract(state,'$.status'),json_extract(state,'$.name') FROM jobs ORDER BY rowid DESC")]

    def get(self,k):
        with self.connect() as db:
            row=db.execute('SELECT state FROM jobs WHERE id=?',(k,)).fetchone()
        if not row:
            raise ValueError('未找到本项目的任务')
        return json.loads(row[0])

    def save(self,state,kind,detail=None,*,record_tips=False,retract=False):
        k=state['id']
        v=state.get('version',0)
        with self.connect() as db:
            row=db.execute('SELECT version,hash FROM events WHERE job=? ORDER BY version DESC LIMIT 1',(k,)).fetchone()
            current,prev=row or (0,'')
            if current!=v:
                raise ValueError('任务已更新，请刷新后重新确认')
            if record_tips:
                if state['purpose']!='production' or state['status']!='passed' or not state['changed']:
                    raise ValueError('仅通过复核的实际改稿可写入经验')
                learned=state['learned']
                self._reference(db,signature(state['source']),learned['tips'],k,v+1)
                learned['rules']=self._propose(db,learned['tips'])
            if retract:
                detail=dict(detail or {},removed=self._withdraw(db,k))
            if state['status'] not in ('pending','repair','paused'):
                db.execute('DELETE FROM progress WHERE job=?',(k,))
            # A process can exit after committing the preview, before returning
            # to the runner. Commit the first outcome with the very same version.
            result=None
            if (state.get('mode')=='create' and state.get('cycle')==0
                    and state['status'] in ('reviewed','passed','waiting','preview','author_rejected')
                    and 'workers' in state.get('frozen',{})
                    and not db.execute("SELECT 1 FROM perf WHERE job=? AND kind='outcome'",(k,)).fetchone()):
                from performance import first_result
                result=first_result(state)
                if result['ready']:
                    self._audit_calls(db,k,state.get('receipt_hashes',{}))
            now=time.time()
            if (kind=='对抗质检' and state.get('mode')=='create' and state.get('cycle')==0
                    and not state.get('frozen',{}).get('report_first')):
                db.execute("INSERT INTO perf VALUES(?,'milestone',?,?)",(k,now,dump({'stage':'qa'})))
            body=dict(state,version=v+1)
            record={'state':digest(body),'change':detail or {},'status':state['status']}
            h=digest([k,v+1,kind,now,record,prev])
            db.execute('INSERT INTO events VALUES(?,?,?,?,?,?,?)',(k,v+1,kind,now,dump(record),prev,h))
            db.execute('INSERT OR REPLACE INTO jobs VALUES(?,?,?)',(k,v+1,dump(body)))
            if result is not None:
                # A rejected group can be re-authored without replacing the first complete review.
                event='group_rejected' if state.get('failed_groups') else 'outcome'
                db.execute("INSERT INTO perf VALUES(?,?,?,?)",(k,event,time.time(),dump(result)))
        state['version']=v+1
        return state

    def history(self,k):
        prev=''
        events=[]
        with self.connect() as db:
            for v,kind,at,raw,parent,h in db.execute(
                    'SELECT version,kind,at,data,previous,hash FROM events WHERE job=? ORDER BY version',(k,)):
                data=json.loads(raw)
                if parent!=prev or digest([k,v,kind,at,data,prev])!=h:
                    raise ValueError('修订记录断链，暂停任务')
                prev=h
                events.append(dict(version=v,action=kind,time=at,hash=h,**data))
            row=db.execute('SELECT state FROM jobs WHERE id=?',(k,)).fetchone()
            if not events or not row or digest(json.loads(row[0]))!=events[-1]['state']:
                raise ValueError('任务内容与最新记录不一致')
        return events

    def recall(self,k,key):
        with self.connect() as db:
            row=db.execute('SELECT result,receipt FROM calls WHERE job=? AND key=?',(k,key)).fetchone()
            if row:
                result,receipt=map(json.loads,row)
                if receipt['output']!=digest(result):
                    raise ValueError('回执与输出不一致')
                return result,receipt

    def remember(self,k,key,result,receipt):
        with self.connect() as db:
            db.execute('INSERT OR IGNORE INTO calls VALUES(?,?,?,?)',(k,key,dump(receipt),dump(result)))

    def receipts(self,k):
        with self.connect() as db:
            return [json.loads(r[0]) for r in db.execute('SELECT receipt FROM calls WHERE job=? ORDER BY rowid',(k,))]

    def all_versions(self):
        with self.connect() as db:
            return [dict(id=k,version=v,state=st,**json.loads(raw)) for k,v,st,raw in db.execute(
                'SELECT id,version,state,rule FROM rules ORDER BY rowid DESC')]

    @staticmethod
    def _reference(db,original,items,owner,revision):
        for tip in items:
            event=digest([original,tip])
            db.execute('INSERT OR IGNORE INTO tips VALUES(?,?)',(event,dump(tip)))
            db.execute('INSERT OR REPLACE INTO tip_refs VALUES(?,?,?)',(event,owner,revision))

    @staticmethod
    def _propose(db,items):
        from rulebook import CATALOG,transition
        from lessons import current_tip
        created=[]
        for tip in items:
            if not current_tip(tip):
                continue
            code=tip['code']
            spec=CATALOG.get(code)
            if not spec or tip['task']!=spec['task']:
                continue
            latest=db.execute('SELECT version,rule FROM rules WHERE id=? ORDER BY version DESC LIMIT 1',(code,)).fetchone()
            if latest and json.loads(latest[1]).get('spec')==spec:
                continue
            version=latest[0]+1 if latest else 1
            candidate=transition(dict(id=code,spec=spec),'propose','已确认的问题，经复检消除。',[])
            state=candidate.pop('state')
            db.execute('INSERT INTO rules VALUES(?,?,?,?)',(code,version,state,dump(candidate)))
            created.append(dict(id=code,version=version,state=state,**candidate))
        return created

    @staticmethod
    def _withdraw(db,owner):
        from rulebook import CATALOG
        prior=db.execute('SELECT event,item FROM tips JOIN tip_refs USING(event) WHERE job=?',(owner,)).fetchall()
        db.execute('DELETE FROM tip_refs WHERE job=?',(owner,))
        removed=[]
        for event,raw in prior:
            if db.execute('SELECT 1 FROM tip_refs WHERE event=?',(event,)).fetchone():
                continue
            db.execute('DELETE FROM tips WHERE event=?',(event,))
            tip=json.loads(raw)
            code=tip['code']
            removed.append(code)
            if code not in CATALOG or CATALOG[code]['task']!=tip['task']:
                continue
            from lessons import current_tip
            if any(current_tip(json.loads(r[0])) for r in db.execute(
                    "SELECT item FROM tips WHERE json_extract(item,'$.code')=? AND json_extract(item,'$.task')=?",
                    (code,tip['task']))):
                continue
            latest=db.execute('SELECT version,state,rule FROM rules WHERE id=? ORDER BY version DESC LIMIT 1',(code,)).fetchone()
            if latest and latest[1] in ('active','observing'):
                prior_rule=json.loads(latest[2])
                prior_rule['reason']='最后一份有效来源已撤销，等待重新验证。'
                db.execute('INSERT INTO rules VALUES(?,?,?,?)',(code,latest[0]+1,'suspended',dump(prior_rule)))
        return removed

    def tips(self):
        from lessons import current_tip
        with self.connect() as db:
            return [dict(json.loads(raw),batches=n) for raw,n in db.execute(
                'SELECT item,COUNT(*) FROM tips GROUP BY item ORDER BY COUNT(*) DESC') if current_tip(json.loads(raw))]

    def rules(self,active_only=True):
        from rulebook import CATALOG
        with self.connect() as db:
            rows=db.execute('SELECT r.id,r.version,r.state,r.rule FROM rules r JOIN '
                     '(SELECT id,MAX(version) AS v FROM rules GROUP BY id) m ON r.id=m.id AND r.version=m.v ORDER BY r.id')
            result=[]
            for key,version,status,raw in rows:
                entry=dict(json.loads(raw), id=key, version=version, state=status)
                if key not in CATALOG or entry.get('spec')!=CATALOG[key]:
                    entry.update(state='retired', reason='原适用范围或检测定义已停用，保留历史记录。')
                if not active_only or entry['state']=='active':
                    result.append(entry)
            return result

    def knowledge(self):
        """Read-only layered inventory. Only active rules can block a production batch."""
        from lessons import retired_reason
        from production import guide
        tips=self.tips()
        rules=self.rules(False)
        retired=[dict(code=r['id'],version=r['version'],reason=r['reason']) for r in rules if r['state']=='retired']
        with self.connect() as db:
            for (raw,) in db.execute('SELECT DISTINCT item FROM tips ORDER BY item'):
                item=json.loads(raw)
                if reason:=retired_reason(item):
                    retired.append(dict(code=item.get('code','') if isinstance(item,dict) else '',reason=reason))
        layers={
            '业务规则':dict(guide(),permissions='依据本人有效授权区分读取、写入、留存与披露，撤回后停止。'),
            '历史经验':[{k:v for k,v in t.items() if k!='allowed'} for t in tips],
            '例外条件':[dict(code=t['code'],task=t['task'],allowed=t['allowed']) for t in tips if t.get('allowed')],
            '候选规则':[r for r in rules if r['state']=='observing'],
            '正式规则':[r for r in rules if r['state']=='active'],
        }
        return dict(tips=tips,rules=rules,layers=layers,retired=retired)

    def rule_save(self,rule,action,reason,expected):
        from rulebook import transition,CATALOG
        key=rule['id']
        with self.connect() as db:
            rows=db.execute('SELECT version,state,rule FROM rules WHERE id=? ORDER BY version DESC',(key,)).fetchall()
            if (rows[0][0] if rows else 0)!=expected:
                raise ValueError('规则版本已变化')
            if rows and (key not in CATALOG or json.loads(rows[0][2]).get('spec')!=CATALOG[key]):
                raise ValueError('规则已经退役，请按最新业务定义重新验证')
            if action=='rollback' and len(rows)>1 and json.loads(rows[1][2]).get('spec')!=CATALOG.get(key):
                raise ValueError('不能回滚到已退役规则')
            new=transition(rule,action,reason,rows)
            db.execute('INSERT INTO rules VALUES(?,?,?,?)',(key,expected+1,new.pop('state'),dump(new)))
        return next(r for r in self.rules(False) if r['id']==key)
