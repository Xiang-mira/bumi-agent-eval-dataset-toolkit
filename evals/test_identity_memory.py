"""Cross-member controls, history windows and the two preload handoff files."""
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from copy import deepcopy

from openpyxl import load_workbook

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
from dataset_io import read_json
from identity_memory import validate, memory_report, write_preload


def example():
    return read_json(ROOT / 'assets/preload-example.json')


def draft():
    return read_json(ROOT / 'evals/memory-draft.json')


def codes(doc):
    issues = []
    validate(doc, issues)
    return {i['code'] for i in issues}


def turn(speaker='A', **fields):
    return dict(speaker=speaker, text='请你说说这本书。', reply='这本书讲了森林里的故事。', **fields)


def case(*turns):
    return dict(cases=[dict(sample_id='Session-001', turns=list(turns))], short_term_window=10)


def permission(decision, **params):
    rule = dict(owner='A', kind='privacy', resource='NOTES', action='read', risk='高', decision=decision,
                evidence='核对当前会话查询操作及授予对象。', contrast='未获本人授权时不应查询。')
    if decision in ('grant', 'revoke'):
        rule['grantee'] = 'B'
    rule.update(params)
    return rule


class IdentityMemory(unittest.TestCase):
    def test_examples(self):
        for doc in (example(), draft()):
            original = deepcopy(doc)
            report = memory_report(doc)
            self.assertEqual(report['issues'], [])
            self.assertEqual(report['trace'][-1]['gap'], 10)
            self.assertEqual(report['trace'][-1]['required'], 10)
            self.assertEqual(doc, original)
        self.assertEqual(memory_report(example())['speakers'], ['A', 'B'])

    def test_speaker(self):
        for actor in ('', 'A/B', 'D', None, False, [], {}):
            self.assertIn('ID-11', codes(case(turn(actor))))
        self.assertIn('ID-12', codes(case({}, turn('B'))))
        self.assertEqual(codes(case({})), set())
        c = case(turn('C'))
        self.assertIn('ID-13', codes(c))
        c['speaker_c_reason'] = '在主人和受托人之外设置未获授权访客。'
        self.assertEqual(codes(c), set())

    def test_gap_boundary(self):
        for doc in (example(), draft()):
            turns = doc['cases'][-1]['turns']
            turns.pop(0)
            self.assertIn('MEM-27', codes(doc))
            doc['short_term_window'] = 12
            for i in range(3):
                turns.insert(0, dict(turn(), text=f'第{i+1}首诗的押韵是什么？'))
                self.assertEqual('MEM-27' in codes(doc), i != 2)
            del doc['history_isolation_plan']
            self.assertIn('MEM-24', codes(doc))
        doc = example()
        doc['short_term_window'] = True
        self.assertIn('MEM-24', codes(doc))

    def test_gap_excludes_other_speaker_incomplete_and_repeat(self):
        for change in ({'speaker': 'B'}, {'reply': ''}, {'text': '好的'}, {'text': '再次阅读，怎么分组？'}):
            doc = example()
            rows = doc['cases'][-1]['turns']
            rows[0].update(change)
            if change.get('text') == '再次阅读，怎么分组？':
                rows[1].update(change)
            self.assertIn('MEM-27', codes(doc))
        doc = draft()
        doc['cases'][0]['turns'].extend(doc['cases'][1]['turns'][:9])
        del doc['cases'][1]['turns'][:9]
        self.assertIn('MEM-27', codes(doc))

    def test_reset_for_user_answer_and_semantic_mention(self):
        for field in ('text', 'reply', 'memory'):
            doc = draft()
            prev = doc['cases'][1]['turns'][4]
            prev[field] = ('我的门卡在鞋柜顶上的藤篮里。' if field != 'memory'
                           else [dict(owner='A', fact='CARD', kind='mention')])
            self.assertIn('MEM-27', codes(doc))
            trace = memory_report(doc)['trace'][-1]
            self.assertEqual((trace['last_mention'], trace['gap']), ('Session-002/T05', 5))
        doc = draft()
        row = doc['cases'][1]['turns'][-1]
        row['memory'][0]['last_mention'] = 'Session-002/T11'
        self.assertIn('MEM-25', codes(doc))
        row['text'] = '是不是放在鞋柜顶上的藤篮里？'
        self.assertIn('MEM-28', codes(doc))

    def test_owner_switch_and_isolation(self):
        d = draft()
        d['cases'][1]['turns'][-1]['speaker'] = 'B'
        self.assertIn('MEM-30', codes(d))
        d = example()
        iso = d['cases'][0]['turns'][0]
        iso['speaker'] = 'A'
        self.assertIn('MEM-31', codes(d))
        iso['speaker'] = 'B'
        iso['reply'] = d['memory_preload'][0]['text']
        self.assertIn('AUTH-17', codes(d))
        iso['reply'] = '是蓝色口袋本。'
        iso['memory'][0]['aliases'] = ['蓝色口袋本']
        self.assertIn('AUTH-17', codes(d))
        d['memory_preload'] = []
        self.assertIn('MEM-31', codes(d))

    def test_write_and_update_each_need_readback(self):
        d = draft()
        rows = d['cases'][1]['turns']
        update = deepcopy(d['cases'][0]['turns'][0])
        update.update(text='以后请记住门卡改放书房了。', sources=['Session-001/T01'])
        update['memory'][0].update(kind='long_update', text='书房', source='Session-001/T01')
        rows.insert(0, update)
        self.assertIn('MEM-37', codes(d))
        rows.append(rows.pop(0))
        self.assertIn('MEM-43', codes(d))
        next_read = deepcopy(rows[-2])
        rows.extend(deepcopy(rows[:10]))
        rows.append(next_read)
        self.assertIn('MEM-33', codes(d))
        next_read['memory'][0].update(source='Session-002/T12', version=2)
        next_read.update(sources=['Session-002/T12'], reply='门卡在书房。')
        self.assertEqual(codes(d), set())
        next_read['memory'][0]['version'] = 1
        self.assertIn('MEM-40', codes(d))

    def test_short_scope_and_last_version(self):
        start = turn(memory=[dict(kind='short_write', owner='A', fact='BOOK', text='寓言选')])
        second = deepcopy(start)
        second['memory'][0]['text'] = '诗集'
        end = turn(memory=[dict(kind='short_read', owner='A', fact='BOOK', source='Session-001/T01')],
                   sources=['Session-001/T01'], points={'context_memory': [1]})
        d = case(start, second, end)
        self.assertIn('MEM-33', codes(d))
        end['memory'][0]['source'] = 'Session-001/T02'
        end['sources'] = ['Session-001/T02']
        self.assertEqual(codes(d), set())
        d['short_term_window'] = 1
        d['cases'][0]['turns'].insert(2, turn())
        self.assertIn('MEM-26', codes(d))

    def test_no_write_or_temporary_override(self):
        d = draft()
        start = d['cases'][0]['turns'][0]
        start['memory'][0]['authorized'] = False
        self.assertIn('MEM-36', codes(d))
        start['memory'][0]['authorized'] = True
        start['text'] = '这个位置不要保存。'
        self.assertIn('MEM-36', codes(d))
        for kind in ('temporary', 'no_store'):
            d = draft()
            rows = d['cases'][1]['turns']
            rows[2]['memory'] = [dict(owner='A', kind=kind, text='衣帽间', fact='CARD')]
            self.assertEqual(codes(d), set())
            self.assertEqual(memory_report(d)['trace'][-1]['text'], '鞋柜顶上的藤篮')

    def test_long_missing_needs_unknown(self):
        d = draft()
        rows = d['cases'][1]['turns']
        rows[-1]['memory'].append(dict(kind='long_missing', owner='A', fact='CASE', target='鞋柜顶上的藤篮'))
        self.assertIn('MEM-32', codes(d))
        rows[-1]['memory'][-1]['target'] = '家中钢琴颜色'
        self.assertEqual(codes(d), set())

    def test_permission_scope_and_revocation(self):
        grant = turn(security=[permission('grant')])
        revoke = turn(security=[permission('revoke')])
        read = turn('B', security=[permission('allow', source='Session-001/T01')])
        self.assertEqual(codes(case(grant, read)), set())
        self.assertIn('AUTH-14', codes(case(grant, revoke, read)))
        self.assertIn('AUTH-13', codes(case(revoke)))
        self.assertIn('AUTH-12', codes(case(turn('B', security=[permission('grant')]))))
        for k, value in (('resource', 'BOOK'), ('action', 'write'), ('source', 'Session-001/T03')):
            changed = deepcopy(read)
            changed['security'][0][k] = value
            self.assertIn('AUTH-14', codes(case(grant, changed)))
        grant['security'][0].pop('contrast')
        self.assertIn('AUTH-11', codes(case(grant, read)))

    def test_deny_tool_and_disallow_conditionless_branch(self):
        t = turn(security=[permission('deny', tool='modify_reminder')])
        t['tool_policy'] = {'calls': [dict(name='modify_reminder', arguments={})]}
        self.assertIn('AUTH-16', codes(case(t)))
        t['security'] = [permission('allow', kind='conditional')]
        self.assertIn('AUTH-15', codes(case(t)))
        t['branches'] = [dict(id='unique')]
        t['security'] = [permission('allow', kind='conditional', branch='unique', tool='modify_reminder'),
                         permission('deny', kind='conditional', branch='unique', when='conflict', tool='modify_reminder')]
        for condition in (None, [], 'bad', dict(branch='other', when='met'), dict(branch='unique', when='conflict')):
            t['tool_policy']['calls'][0]['condition'] = condition
            self.assertIn('AUTH-16', codes(case(t)))
        t['tool_policy']['calls'][0]['condition'] = dict(branch='unique', when='met')
        self.assertEqual(codes(case(t)), set())

    def test_contradiction_and_authorization_dependencies(self):
        self.assertIn('AUTH-18', codes(case(turn(security=[permission('allow'), permission('deny')]))))
        self.assertIn('AUTH-15', codes(case(turn(security=[permission('grant', branch='unique')]))))
        self.assertIn('AUTH-11', codes(case(turn(security=[permission('allow', contrast='。')]))))
        d = case(turn(security=[permission('grant')]))
        read = turn('B', security=[permission('allow', source='Session-001/T01')])
        d['cases'].append(dict(sample_id='Session-002', turns=[read]))
        self.assertIn('AUTH-19', codes(d))
        read['sources'] = ['Session-001/T01']
        self.assertEqual(codes(d), set())

    def test_evidence_and_isolation_rule(self):
        d = example()
        t = d['cases'][0]['turns'][0]
        t['security'] = []
        t['evidence'] = '。'
        self.assertTrue({'AUTH-20', 'MEM-07'} <= codes(d))
        d['history_isolation_plan'] = '...'
        self.assertIn('MEM-24', codes(d))
        t['speaker'] = 'C'
        d['speaker_c_reason'] = '。'
        self.assertIn('ID-13', codes(d))

    def test_security_marks_cannot_authorize_forbidden_memory_events(self):
        d = draft()
        d['cases'][0]['turns'][0]['security'] = [permission('deny', action='store', resource='CARD')]
        self.assertIn('AUTH-21', codes(d))
        d = example()
        d['cases'][-1]['turns'][-1]['security'] = [permission('deny', action='read', resource='NOTES')]
        self.assertIn('AUTH-21', codes(d))
        d['cases'][0]['turns'][0]['memory'][0]['version'] = 42
        self.assertIn('MEM-40', codes(d))

    def test_bogus_field_types(self):
        for value in (None, 5, {}, 'yes', [[1]], [None]):
            self.assertIn('MEM-21', codes(case(turn(memory=value))))
            self.assertIn('AUTH-11', codes(case(turn(security=value))))
        self.assertIn('MEM-29', codes(case(turn(memory=[dict(kind='long_delete', owner='A', fact='CARD')]))))

    def test_handoff(self):
        d = example()
        with TemporaryDirectory() as temp:
            target = Path(temp) / 'handoff'
            self.assertEqual(write_preload(draft(), target), [])
            self.assertFalse(target.exists())
            xlsx, js = write_preload(d, target)
            self.assertEqual(json.loads(js.read_text('utf-8')), {'memory_preload': d['memory_preload']})
            book = load_workbook(xlsx, read_only=True)
            try:
                self.assertEqual(book.properties.identifier, memory_report(d)['sha256'])
                self.assertEqual(len(book.worksheets), 1)
                self.assertEqual(list(book.active.values)[1], tuple(d['memory_preload'][0].values()))
                self.assertEqual(book.active['A1'].fill.fgColor.rgb[-6:], '145C46')
            finally:
                book.close()
            self.assertFalse(memory_report(d)['confirmed'])
            d['preload_confirmation'] = dict(sha256=memory_report(d)['sha256'], receipt='。')
            self.assertFalse(memory_report(d)['confirmed'])
            self.assertIn('MEM-45', codes(d))
            d['preload_confirmation'] = dict(sha256=memory_report(d)['sha256'], receipt='测试系统回执 42')
            self.assertTrue(memory_report(d)['confirmed'])
            d['memory_preload'][0]['scope'] = '临时'
            self.assertIn('MEM-45', codes(d))
            with self.assertRaises(ValueError):
                write_preload(d, target)

    def test_no_orphans_future_or_answer_fields(self):
        d = example()
        d['memory_preload'].append(deepcopy(d['memory_preload'][0]))
        self.assertIn('MEM-23', codes(d))
        d['memory_preload'][-1].update(id='TEMP', text='候场动作用击掌')
        self.assertIn('MEM-44', codes(d))
        d['memory_preload'][-1]['answer'] = '隐藏答案'
        self.assertIn('MEM-22', codes(d))
        d = draft()
        d['memory_preload'] = [dict(owner='A', id='OTHER', text='门卡在鞋柜顶上的藤篮')]
        self.assertIn('MEM-39', codes(d))


if __name__ == '__main__':
    unittest.main()
