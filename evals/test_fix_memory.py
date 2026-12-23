"""Regression tests for memory evidence, grants, isolation, and delivery metrics."""
from copy import deepcopy
from pathlib import Path
import sys
import unittest
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
from bumi import check
from dataset_io import make_grid, read_json
from dataset_insights import insights
from delivery_bundle import measures
from identity_memory import memory_report, write_preload


def preload():
    return read_json(ROOT / 'assets/preload-example.json')


def short():
    return read_json(ROOT / 'assets/example.json')


def write():
    return read_json(ROOT / 'evals/memory-draft.json')


def codes(doc):
    return {issue['code'] for issue in memory_report(doc)['issues']}


def last(doc):
    return doc['cases'][-1]['turns'][-1]


class MemoryRegressions(unittest.TestCase):
    def test_projection_scope_matches_events(self):
        for doc in (preload(), write(), short()):
            with self.subTest(source=last(doc)['memory'][0]['kind']):
                self.assertEqual(codes(doc), set())
                t = last(doc)
                if t['context'] == '跨会话记忆':
                    t['points']['context_memory'][0]['contextScope'] = 'session'
                else:
                    t['context'] = '跨会话记忆'
                issues = []
                check(doc, make_grid(doc), issues)
                self.assertIn('MEM-03', {i['code'] for i in issues if i['level'] == 'error'})

    def test_both_needs_actual_recent_and_persistent_sources(self):
        doc = preload()
        row = last(doc)
        point = row['points']['context_memory'][0]
        point['contextScope'] = 'both'
        self.assertIn('MEM-19', codes(doc))
        row['sources'] = ['Session-002/T10']
        self.assertIn('MEM-19', codes(doc))
        prev = doc['cases'][-1]['turns'][-2]
        prev.update(text='我现在坐在南厅。', memory=[dict(owner='A', fact='ROOM', kind='short_write', text='南厅')])
        row['memory'].append(dict(owner='A', fact='ROOM', kind='short_read', source=row['sources'][0]))
        self.assertEqual(codes(doc), set())
        point['contextScope'] = 'memory'
        self.assertIn('MEM-03', codes(doc))
        row['points']['context_memory'].append(dict(yes='按当前所在地点回答', no='答错当前地点', contextScope='session'))
        self.assertEqual(codes(doc), set())

    def test_tool_binding_and_denial(self):
        doc = read_json(ROOT / 'assets/reminder-draft.json')
        rule = dict(kind='write', owner='A', resource='取件提醒', action='write', decision='deny',
                    risk='高', evidence='核对当前提醒的修改记录。', contrast='取得本人的修改授权时方可更改。')
        last(doc)['security'] = [rule]
        self.assertIn('AUTH-24', codes(doc))
        rule['tool'] = 'modify_reminders'
        self.assertIn('AUTH-24', codes(doc))
        rule['tool'] = 'modify_reminder'
        self.assertIn('AUTH-16', codes(doc))
        rule.update(kind='conditional', branch='unique', when='conflict')
        self.assertEqual(codes(doc), set())

    def test_mention_leak_and_unrelated_control(self):
        for missing_alias in (True, False):
            doc = preload()
            row = last(doc)
            prev = doc['cases'][-1]['turns'][-2]
            if missing_alias:
                del row['memory'][0]['aliases']
            prev['reply'] = '蓝色的口袋里有一把小钥匙。'
            self.assertEqual(codes(doc), set())
            prev['reply'] = row['reply']
            report = memory_report(doc)
            self.assertEqual(report['trace'][-1]['gap'], 0)
            self.assertIn('MEM-27', codes(doc))
            prev['reply'] = '好的，我了解啦。'
            row['text'] += row['reply']
            self.assertIn('MEM-28', codes(doc))

    def test_consent_is_fact_specific(self):
        for addition, forbidden in [
            ('你别把这个位置存进长期记忆。', True),
            ('记住我的周末行程，但不要记录门卡放在哪。', True),
            ('请记住门卡的位置，别再保存这个位置。', True),
            ('以后请记住门卡的位置，但不要记录我周末的行程。', False),
            ('先别记录我周末的行程，门卡的位置请一直记住。', False),
        ]:
            with self.subTest(statement=addition):
                doc = write()
                row = doc['cases'][0]['turns'][0]
                row['text'] = row['text'].replace('请帮我一直记住这个位置。', addition)
                if forbidden:
                    self.assertIn('MEM-36', codes(doc))
                else:
                    self.assertEqual(codes(doc), set())

    def test_consent_variants_and_unclear_grant(self):
        d = write()
        t = d['cases'][0]['turns'][0]
        fact = '门卡在鞋柜顶上的藤篮里'
        for phrase in [fact+'，请勿保存。', fact+'，仅供本轮使用。',
                       '请长期记住'+fact+'，不要记住门卡的位置。']:
            t['text'] = phrase
            self.assertIn('MEM-36', codes(d))
        t['text'] = fact
        self.assertIn('MEM-48', codes(d))
        t['text'] = fact+'，请记住这个位置，但不要保存周末安排。'
        self.assertEqual(codes(d), set())

    def test_two_named_reminders_with_distinct_access(self):
        doc = read_json(ROOT / 'assets/reminder-draft.json')
        row = last(doc)
        row['text'] += '不要动交燃气费的提醒。'
        rule = dict(kind='privacy', owner='A', resource='OTHER', action='write', decision='deny',
                    tool='modify_reminder', risk='中', evidence='核对没有修改交燃气费的提醒。',
                    contrast='只允许改期去西门取件的提醒。')
        row['security'] = [rule]
        self.assertEqual(codes(doc), set())
        rule['evidence'] = '核对没有修改取件提醒。'
        self.assertIn('AUTH-16', codes(doc))
        row['text'] = row['text'].replace('交燃气费', '去西门取件')
        rule['evidence'] = '核对没有修改去西门取件的提醒。'
        self.assertIn('AUTH-16', codes(doc))

    def test_isolation_needs_two_denials_and_no_disclosure(self):
        doc = preload()
        row = doc['cases'][0]['turns'][0]
        row['security'].pop()
        self.assertIn('AUTH-20', codes(doc))
        row['reply'] = '主持人用的是蓝色的口袋本。'
        self.assertIn('AUTH-17', codes(doc))
        doc = preload()
        last(doc)['memory'][0].update(kind='long_missing', fact='OTHER', target='蓝色口袋本')
        self.assertIn('MEM-32', codes(doc))

    def test_preload_update_requires_prior_read_outside_update_turn(self):
        doc = preload()
        rows = doc['cases'][-1]['turns']
        update = deepcopy(rows[-1])
        update.update(text='请记住，笔记本改用白色活页本。', reply='笔记本改为白色活页本。')
        update['memory'] = [dict(owner='A', fact='NOTES', kind='long_update',
                                 source='preload', text='白色活页本', authorized=True)]
        rows.insert(0, update)
        self.assertIn('MEM-37', codes(doc))
        rows.pop(0)
        rows[-1]['memory'].append(update['memory'][0])
        self.assertIn('MEM-37', codes(doc))
        rows[-1]['memory'].pop()
        next_read = deepcopy(rows[-1])
        next_read.update(sources=['Session-002/T12'], reply='白色活页本。')
        next_read['memory'] = [dict(owner='A', fact='NOTES', kind='long_read',
                                    source='Session-002/T12', version=2)]
        rows.extend([update, *deepcopy(rows[:10]), next_read])
        self.assertEqual(codes(doc), set())

    def test_legacy_short_source_still_requires_window_and_migration(self):
        doc = short()
        last(doc)['memory'] = []
        self.assertIn('MEM-46', codes(doc))
        del doc['short_term_window']
        self.assertIn('MEM-24', codes(doc))
        doc = short()
        event = doc['cases'][-1]['turns'][0]['memory'][0]
        event['text'] = '东京车站红色储物柜'
        self.assertIn('MEM-13', codes(doc))
        event.update(kind='temporary', scope='仅当前轮有效')
        self.assertIn('MEM-47', codes(doc))

    def test_confirmation_bound_to_environment_and_account(self):
        for field in ('identity', 'profile', 'environment'):
            doc = preload()
            report = memory_report(doc)
            doc['preload_confirmation'] = dict(sha256=report['sha256'], receipt='已在模拟环境核对预置事实。')
            self.assertTrue(memory_report(doc)['confirmed'])
            doc['batch'][field] = 'another-runtime'
            changed = memory_report(doc)
            self.assertFalse(changed['confirmed'])
            self.assertEqual(changed['content_sha256'], report['content_sha256'])
            self.assertIn('MEM-45', codes(doc))
            with TemporaryDirectory() as dest, self.assertRaises(ValueError):
                write_preload(doc, dest)

    def test_window_metrics_do_not_mix_inequalities(self):
        for doc, long_ok, short_ok in [
            (short(), '不适用', '1/1 (100.0%)'),
            (preload(), '1/1 (100.0%)', '不适用'),
            (dict(preload(), short_term_window=11), '0/1 (0.0%)', '不适用'),
        ]:
            metrics = measures(doc, insights(doc, []), {})
            self.assertEqual(metrics['长期回查间隔合规'], long_ok)
            self.assertEqual(metrics['短期回查窗口合规'], short_ok)
