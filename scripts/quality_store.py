"""Project-scoped durable tasks and append-only audit trail for the local inspector."""
import json
import os
import sqlite3
import time
from contextlib import closing, contextmanager
from pathlib import Path

from review_state import digest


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
              CREATE TABLE IF NOT EXISTS jobs(id TEXT PRIMARY KEY,version INTEGER,state TEXT);
              CREATE TABLE IF NOT EXISTS events(job TEXT,version INTEGER,kind TEXT,at REAL,data TEXT,
                       previous TEXT,hash TEXT,PRIMARY KEY(job,version));
              CREATE TABLE IF NOT EXISTS calls(job TEXT,key TEXT,receipt TEXT,result TEXT,PRIMARY KEY(job,key));
              CREATE TABLE IF NOT EXISTS rules(id TEXT,version INTEGER,state TEXT,rule TEXT,PRIMARY KEY(id,version));
              CREATE TABLE IF NOT EXISTS tips(event TEXT PRIMARY KEY,item TEXT);
            """)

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

    def audit_calls(self,k):
        with self.connect() as db:
            sessions=set()
            for raw,result in db.execute('SELECT receipt,result FROM calls WHERE job=?',(k,)):
                r=json.loads(raw)
                if (r.get('output')!=digest(json.loads(result)) or not r.get('thread') or
                    r['thread'] in sessions or r.get('status')!='completed'):
                    raise ValueError('任务收据损坏或会话重复')
                sessions.add(r['thread'])
            return len(sessions)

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

    def save(self,state,kind,detail=None):
        k=state['id']
        v=state.get('version',0)
        now=time.time()
        with self.connect() as db:
            row=db.execute('SELECT version,hash FROM events WHERE job=? ORDER BY version DESC LIMIT 1',(k,)).fetchone()
            current,prev=row or (0,'')
            if current!=v:
                raise ValueError('任务已更新，请刷新后重新确认')
            body=dict(state,version=v+1)
            record={'state':digest(body),'change':detail or {},'status':state['status']}
            h=digest([k,v+1,kind,now,record,prev])
            db.execute('INSERT INTO events VALUES(?,?,?,?,?,?,?)',(k,v+1,kind,now,dump(record),prev,h))
            db.execute('INSERT OR REPLACE INTO jobs VALUES(?,?,?)',(k,v+1,dump(body)))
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

    def learn(self,original,items):
        with self.connect() as db:
            for item in items:
                db.execute('INSERT OR IGNORE INTO tips VALUES(?,?)',(digest([original,item]),dump(item)))
            return db.total_changes

    def tips(self):
        with self.connect() as db:
            return [dict(json.loads(raw),batches=n) for raw,n in db.execute(
                'SELECT item,COUNT(*) FROM tips GROUP BY item ORDER BY COUNT(*) DESC')]

    def rules(self,active_only=True):
        with self.connect() as db:
            rows=db.execute('SELECT r.id,r.version,r.state,r.rule FROM rules r JOIN '
                     '(SELECT id,MAX(version) AS v FROM rules GROUP BY id) m ON r.id=m.id AND r.version=m.v ORDER BY r.id')
            return [dict(id=k,version=v,state=s,**json.loads(raw)) for k,v,s,raw in rows if not active_only or s=='active']

    def rule_save(self,rule,action,reason,expected):
        from rulebook import transition
        key=rule['id']
        with self.connect() as db:
            rows=db.execute('SELECT version,state,rule FROM rules WHERE id=? ORDER BY version DESC',(key,)).fetchall()
            if (rows[0][0] if rows else 0)!=expected:
                raise ValueError('规则版本已变化')
            new=transition(rule,action,reason,rows)
            db.execute('INSERT INTO rules VALUES(?,?,?,?)',(key,expected+1,new.pop('state'),dump(new)))
        return next(r for r in self.rules(False) if r['id']==key)
