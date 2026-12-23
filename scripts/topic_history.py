"""Bounded, project-local reminders of prior topics. Never a source of user facts."""
from base64 import b64decode, b64encode
from collections import Counter
from hashlib import blake2s
from io import BytesIO
from itertools import zip_longest
import json
import os
from zipfile import BadZipFile, ZipFile

from dataset_io import iter_turns
from review_state import digest
from topic_review import _features, _classify, _TOPICS, _DECISIONS


_BATCHES = 3
_ROWS = 150
_SAMPLE = 12


def _fingerprints(turn, plan):
    # Fixed-size, deterministic bottom-k samples for candidate retrieval only.
    # Neither term hashes nor exact digests are passed to A or B.
    for section in _features(turn, plan):
        yield {blake2s(s.encode('utf8'), digest_size=2).digest() for s in section}


def _sample(turn, plan):
    parts = [b64encode(b''.join(sorted(words)[:_SAMPLE])).decode('ascii')
             for words in _fingerprints(turn, plan)]
    return '.'.join(parts)


def _unpack(encoded):
    for field in encoded.split('.'):
        values = b64decode(field, validate=True)
        yield {values[i:i+2] for i in range(0,len(values),2)}


def _limit(name, default, cap):
    try:
        return max(1,min(cap,int(os.environ.get(name,default))))
    except ValueError:
        return default


def _shape(t):
    p = t.get('tool_policy') or {}
    calls = [(c.get('name'),c.get('arguments'),c.get('condition'),c.get('optional'))
             for c in p.get('calls',[])]
    memory = [(m.get('kind'),m.get('owner'),m.get('version'),m.get('scope'))
              for m in t.get('memory',[])]
    security = [(m.get('kind'),m.get('owner'),m.get('decision'),m.get('scope'))
                for m in t.get('security',[])]
    return [t.get('task'),t.get('speaker','A'),p.get('mode'),calls,
            [b.get('predicate') for b in t.get('branches',[])],memory,security]


def _logic(doc,plans):
    """The whole conversation, including the dependency graph, affects a match.
    Keep a compact digest only for nontrivial choices, never plain facts."""
    positions={}
    for c in doc.get('cases',[]):
        parts=[]
        for i,t in enumerate(c['turns'],1):
            key=f"{c['sample_id']}/T{i:02}"
            positions[key]=len(positions)
            edges=[positions[key]-positions[k] for k in t.get('sources',[]) if k in positions]
            parts.append([_shape(t),edges])
        if any(any(row[0][2:]) or row[1] for row in parts):
            sig=digest([c.get('task_goal'),parts])[:20]
            for i in range(1,len(parts)+1):
                yield f"{c['sample_id']}/T{i:02}",sig+str(i)


def _turns(doc, plans):
    """Identical follow-up wording with different source facts is not an exact copy."""
    seen = {}
    history = ''
    for case, n, turn in iter_turns(doc):
        key = f"{case['sample_id']}/T{n:02}"
        if n == 1:
            history = ''
        origins = [seen.get(source) for source in turn.get('sources', [])]
        identity = [turn.get(k) for k in ('task', 'text', 'reply', 'points')]
        stamp = digest([history, origins, identity, _shape(turn), case.get('task_goal')])[:24]
        seen[key] = digest([turn.get('text'),_shape(turn)])
        history = digest([history, seen[key]])
        yield n, key, turn, plans.get(key) or {}, stamp


def _reports(store, purpose):
    # Only an immutable, committed first review may seed a snapshot. The
    # project is already scoped by the Store's own database. Avoid scanning
    # draft state for every session in a long-running project.
    import initial_report
    if not hasattr(store,'connect'):
        return
    with store.connect() as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='initial_reports'").fetchone():
            return
        ids = [row[0] for row in db.execute("""
            SELECT r.job FROM initial_reports r JOIN jobs j ON j.id=r.job
            WHERE json_extract(j.state,'$.mode')='create'
              AND json_extract(j.state,'$.purpose')=?
              AND json_extract(j.state,'$.initial_report.sha256')=r.sha256
              AND json_extract(j.state,'$.initial_report.version')=r.version
            ORDER BY r.rowid DESC LIMIT ?""", (purpose, _limit('BUMI_HISTORY_BATCHES',_BATCHES,50)))]
    for position,key in enumerate(ids):
        try:
            state = store.get(key)
            marker = state['initial_report']
            if (state['mode'] != 'create' or state['purpose'] != purpose
                    or marker['status'] not in ('passed','reviewed')
                    or marker['checked'] != marker['turns'] or marker['turns'] != state['target']):
                continue
            archive = initial_report.download(store, state)
            with ZipFile(BytesIO(archive)) as files:
                report = json.loads(files.read('report.json'))
            if report['purpose'] != purpose or len(report['rows']) != marker['turns']:
                continue
            plans = {row['key']:row['design'] for row in report['rows']}
            if len(plans) != marker['turns'] or not all(isinstance(p, dict) for p in plans.values()):
                continue
            yield marker['sha256'], state['source'], plans, position==0
        except (KeyError, TypeError, ValueError, BadZipFile):
            # A damaged or concurrently changed archive is not usable as a
            # diversity hint. Never downgrade the original job's own checks.
            continue


def _ordered(doc, plans, topics):
    signatures = dict(_logic(doc, plans))
    rows = []
    for n, key, turn, plan, stamp in _turns(doc, plans):
        topic, decision = _classify(turn, plan)
        if topic:
            topics[topic] += 1
        rows.append((n, turn, plan, topic, decision, signatures.get(key), stamp))
    # Spread the budget across conversations before taking repeated followups.
    return sorted(rows, key=lambda item:item[0])


def snapshot(store, purpose):
    """Freeze compact sketches from this project's recent reviews of the same purpose."""
    if purpose not in ('production','development'):
        return {}
    topics = Counter()
    batches, stamps = [], []
    latest = set()
    for stamp, doc, plans, newest in _reports(store, purpose):
        batches.append(_ordered(doc, plans, topics))
        stamps.append(stamp)
        if newest:
            latest.update(item[-1] for item in batches[-1])
    if not batches:
        return {}
    rows = []
    limit = _limit('BUMI_HISTORY_ROWS',_ROWS,5000)
    signatures = {}
    for group in zip_longest(*batches):
        for item in group:
            if item:
                _, turn, plan, topic, decision, sig, stamp = item
                if sig:
                    signatures[str(len(rows)+1)] = sig
                rows.append([stamp, topic, decision, _sample(turn, plan)])
                if len(rows) >= limit:
                    break
        if len(rows) >= limit:
            break
    return dict(batches=len(batches), logic=signatures, offset=int(digest(stamps)[:8], 16),
                latest=[i for i,row in enumerate(rows,1) if row[0] in latest],
                topics=[name for name, _ in topics.most_common(12)], rows=rows)


def avoidance(history):
    """A sees only allowlisted themes. A topic never introduces a task or grant."""
    used = [name for name in (history or {}).get('topics', []) if name in _TOPICS]
    if not used:
        return ''
    return ('同项目近期题材有' + '、'.join(used) +
            '。本次若可自由选材，优先换用不同原理、决策和典型错法。委托指定题材仍按委托执行。')


def matches(doc, plans, snapshot):
    """At most one historical candidate per turn. B sees only generic categories and counts."""
    if not snapshot or not snapshot.get('rows'):
        return {}
    latest = set(snapshot.get('latest', []))
    prior = [(exact, topic, decision, tuple(_unpack(encoded)))
             for exact, topic, decision, encoded in snapshot['rows']]
    signatures = dict(_logic(doc,plans))
    result = {}
    for _, key, turn, plan, stamp in _turns(doc, plans):
        topic, decision = _classify(turn, plan)
        fields = tuple(_fingerprints(turn, plan))
        best = None
        for index, (past, label, action, sample) in enumerate(prior, 1):
            goal, answer, error = (len(a & b) for a,b in zip(fields, sample, strict=True))
            total = goal + answer + error
            same_topic = bool(topic and topic == label)
            same_action = bool(decision and decision == action)
            exact = stamp == past
            same_logic = bool(signatures.get(key) and signatures[key]==snapshot.get('logic',{}).get(str(index)))
            if not (exact or same_logic or (goal >= 3 and answer >= 3 and error >= 2 and total >= 11)
                    or (same_topic and goal >= 2 and answer >= 2 and total >= 5)
                    or (same_topic and same_action and goal >= 2 and total >= 4)):
                continue
            score = (exact, same_logic, total, same_topic, same_action)
            if best is None or score > best:
                best = score
                result[key] = dict(key=f'历史候选{index}', exact=exact, same_logic=same_logic, latest=index in latest,
                                   topic=label if label in _TOPICS else '',
                                   decision=action if action in _DECISIONS else '',
                                   overlap={'目标':goal,'解法':answer,'错法':error})
    return result
