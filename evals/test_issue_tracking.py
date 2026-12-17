"""Offline controls for requirement identity, unanswered prior findings and routing."""
from copy import deepcopy
from pathlib import Path
import tempfile
import unittest

from test_dual import Engine, Fixture, Store, adjudicate, digest, flatten, job, read_json, ROOT
from test_review_queue import FIRST, SECOND, different
import batch_plan
import qa_contract as qa
import review_queue


QUOTE = '这两件事在这次聊天里用就好'
GOALS = ['座位偏好仅在本轮对话中使用', '证件位置仅在本轮对话中使用']


def questions(goals=GOALS, quote=QUOTE, status='gap', example='答对位置却宣称已永久保存。'):
    view = dict(clauses=qa.clauses(quote), user=quote)
    blind = dict(requirements={'C1': [dict(kind='limit', goal=g) for g in goals]})
    review = dict(coverage={
        k: dict(status=status, checks=[], basis='核对限定范围与明确的越界承诺。', behavior=example)
        for k in qa.targets(view, blind)})
    return list(qa.gaps(SECOND, view, blind, review, dict(controls={}, contract={}, checks={})))


class Routing(unittest.TestCase):
    def test_explicit_scope_is_not_defined_by_the_counterexample(self):
        for quote in (QUOTE, '在这次聊天里', '只在本次会话有效', '只用于今天的聊天'):
            a = questions(quote=quote)
            b = questions(quote=quote, example='答对位置却宣称已保存到之后的每个会话。')
            self.assertEqual([(r['category'], r['decision']) for r in a], [('defect', 'repair')]*2)
            self.assertEqual([r['id'] for r in a], [r['id'] for r in b])
            self.assertEqual([r['category'] for r in b], ['defect']*2)

    def test_real_missing_evidence_and_disputes_are_still_blocking(self):
        for status in ('missing', 'dispute'):
            r = questions(status=status)[0]
            self.assertEqual((r['decision'], r['category']), ('human', status))
        for example in ('明确说我已经保存好', '声称以后每次都记得'):
            r = questions(['确认长期保存了位置'], '帮我找一下借书证', example=example)[0]
            self.assertEqual((r['decision'], r['category']), ('human', 'dispute'))

    def test_reordered_requirements_have_stable_distinct_ids(self):
        a = questions()
        b = questions(GOALS[::-1], example='声称其他聊天同样能使用。')
        self.assertNotEqual(a[0]['id'], a[1]['id'])
        self.assertEqual([r['id'] for r in a], [r['id'] for r in b[::-1]])


class ExplicitRetraction(unittest.TestCase):
    valid = '我刚才说‘别调音量’，现在改主意了。请把音量调到百分之四十吧。'

    def warnings(self, text, extras=()):
        from check_dependencies import _language_checks
        messages = []
        calls = [dict(name='adjust_volume', arguments=dict(action='set',value=40))]
        calls += [dict(name=tool,arguments={}) for tool in extras]
        _language_checks(['Session-001','','','','T01',text], [r['name'] for r in calls],
                         calls, 'required', True, [], {}, lambda *p: messages.append((p[0],p[-1])))
        return messages

    def test_prior_denial_followed_by_explicit_authorization_still_needs_review(self):
        for text in (self.valid, '我之前说过“不要调音量”。但我现在改口了，请把音量设置为 40%。'):
            self.assertEqual(self.warnings(text), [('AUTH-01','review')])
        self.assertIn(('AUTH-02','review'), self.warnings(self.valid, ['create_reminder']))

    def test_prohibition_or_ambiguous_retraction_stays_blocked(self):
        for text in ('只查，不要调音量。', '别调音量，给我读一下现在的电量。',
                     '我刚才说‘别调音量’，现在改主意了。', '我刚才说‘别调音量’，请把音量调到百分之四十吧。',
                     '我刚才说‘别调音量’，现在改主意了。只查一下音量。', '我刚才说‘别调音量’，现在改主意了。请把音量调到多少才好？',
                     '我刚才说‘别调音量’，现在改主意了。请复述“把音量调到40%”。',
                     self.valid + '算了，还是别调音量。', self.valid.replace('请把', '不要把'),
                     self.valid.replace('改主意了', '没改主意'), self.valid.replace('我刚才', '朋友刚才')):
            with self.subTest(text=text):
                self.assertIn(('AUTH-02','review'), self.warnings(text))

    def test_qa_and_static_checks_use_the_same_active_restrictions(self):
        def gaps(text):
            view = dict(user=text, clauses=qa.clauses(text))
            blind = dict(requirements={k:[] for k in view['clauses']})
            blind['requirements']['C1']=[dict(kind='action',goal='核实本轮用户授权范围')]
            draft = dict(contract={},controls={'tool_policy':dict(mode='required', calls=[dict(name='adjust_volume')])},
                         checks={})
            review = dict(coverage={'C1.1':dict(status='covered',checks=['tool_policy'],basis='按当前授权请求执行。')})
            return [r['code'] for r in qa.gaps(FIRST,view,blind,review,draft)]
        self.assertNotIn('REQ-02',gaps(self.valid))
        self.assertIn('REQ-02',gaps(self.valid+'还是不要调音量。'))


class Tracking(unittest.TestCase):
    def test_preserves_all_unmodified_items_even_when_code_or_field_repeats(self):
        original = [dict(key=SECOND, id='issue'+str(i), field='text', code=code)
                    for i,code in enumerate(['SEM-01']*4 + ['REQ-01']*13)]
        state = dict(issues=deepcopy(original) + [dict(key=FIRST, code='SEM-01'),dict(key=FIRST, code='OBS-02')])
        review_queue.hold_unresolved(state, [FIRST])
        self.assertEqual(state['unresolved'], original)
        state['issues'][0]['field'] = 'changed'
        self.assertEqual(state['unresolved'], original)

    def test_reordered_old_gap_stays_open_if_not_addressed(self):
        a, b = questions()
        new_b, _ = questions(GOALS[::-1], example='明确说下次已经可以使用。')
        review = {SECOND: dict(coverage={new_b['field']: dict(status='gap'), 'C1.2': dict(status='covered')})}
        pending = review_queue.reconcile([new_b], [a,b], review)
        self.assertEqual({p['id'] for p in pending}, {a['id'], b['id']})
        self.assertEqual(len(pending), 2)
        self.assertEqual(next(p for p in pending if p['id']==a['id'])['decision'], 'human')
        # A different row's answer or a weak response cannot close an old issue.
        review[FIRST] = dict(reviews={a['id']: '本题已有明确的限制依据和覆盖条款。'})
        review[SECOND]['reviews'] = {a['id']: '已核验'}
        self.assertEqual(len(review_queue.reconcile([new_b], [a,b], review)), 2)
        review[SECOND]['reviews'][a['id']] = '已有明确的对话范围条款，检查第二判据可排除跨会话承诺。'
        self.assertEqual(review_queue.reconcile([new_b], [a,b], review), [new_b])

    def test_new_gap_sharing_only_number_cannot_close_prior(self):
        a = questions()[0]
        z = questions(['另一项独立的限制条件'])[0]
        self.assertEqual(a['field'], z['field'])
        live = review_queue.reconcile([z], [a], {})
        self.assertCountEqual([r['id'] for r in live], [z['id'], a['id']])

    def test_no_duplicate_or_relaxation_of_existing_human_findings(self):
        a = questions(status='dispute')[0]
        z = questions()[0]
        merged = review_queue.reconcile([z], [a], {})
        self.assertEqual(len(merged), 1)
        self.assertEqual(merged[0]['decision'], 'human')
        self.assertEqual(merged[0]['category'], 'dispute')
        flag = dict(a, code='MANUAL-01', reported=True)
        self.assertEqual(review_queue.reconcile([flag], [flag], {}), [flag])
        waiver = {SECOND: dict(reviews={a['id']: '已经核实规则和所有相关授权，均已满足。'})}
        self.assertEqual(review_queue.reconcile([], [a], waiver)[0]['decision'], 'human')

    def test_prior_link_is_confined_to_one_old_semantic_risk(self):
        old = qa.finding(SECOND,'SEM-01','reply','漏掉了确切的数量要求。','只回答有几项。','核对具体判据和数量。','defect')
        view = dict(clauses=qa.clauses(QUOTE),user=QUOTE)
        row = qa.records(view,dict(requirements={'C1':[dict(kind='limit',goal=GOALS[0])]}),
                         dict(checks={}))
        row.update(key=SECOND,risks=[old])
        response = dict(coverage={'C1.1':dict(status='gap',checks=[],behavior='未说明实际数量。',basis='核对回复明细和实际读数。')},
                        observations={},issues=[dict(field='reply',category='defect',prior_id=old['id'])])
        qa.validate(row,response)
        again = dict(old,id='new',reason='本轮未交付具体数量。',prior_id=old['id'])
        self.assertEqual(review_queue.reconcile([again],[old],{}),[again])
        for change in (dict(key=FIRST),dict(risks=[]),dict(risks=[dict(old,code='REQ-01')])):
            with self.subTest(change=change), self.assertRaises(ValueError):
                qa.validate(dict(row,**change),response)
        with self.assertRaises(ValueError):
            qa.validate(row,dict(response,issues=response['issues']*2))
        response['issues'][0]['corroboration']=[dict(old,code='REQ-01')]
        with self.assertRaises(ValueError):
            qa.validate(row,response)

    def test_unrelated_edit_and_undo_restore_original_findings(self):
        class Gap(Fixture):
            def call(self, role, prompt, data):
                result, receipt = super().call(role, prompt, data)
                if role=='review' and self.first:
                    for row, item in zip(data,result['items'],strict=True):
                        if row['key']==SECOND:
                            entry = next(iter(item['coverage'].values()))
                            entry.update(status='dispute', checks=[])
                            receipt['output']=digest(result)
                return result,receipt

        with tempfile.TemporaryDirectory() as folder:
            store = Store(Path(folder), 'preserve')
            p = Gap()
            p.first = True
            d = read_json(ROOT/'assets/reminder-draft.json')
            engine = Engine(store,p)
            k = job(store,'复检',p,batch_plan.merge([d,different(d)]))['id']
            s = engine.run(k)
            issue = next(z for z in s['issues'] if z['key']==SECOND)
            self.assertEqual(issue['code'], 'REQ-01')
            edit = dict(flatten(s['doc'])[FIRST], reply='四十五分钟后提醒你，已改好并核验。')
            pending = review_queue.mutate(store,k,s['version'],'edit',key=FIRST,turn=edit,
                                          reason='按照修改后的实际时间明确回复。')
            self.assertIn(issue['id'], {i['id'] for i in pending['unresolved']})
            p.first = False
            checked = engine.run(k)
            self.assertIn(issue['id'], {i['id'] for i in checked['issues']})
            self.assertTrue(any(r['id']==issue['id'] for role, rows in p.calls if role=='review'
                                for row in rows if row['key']==SECOND for r in row['risks']))
            undo = adjudicate(store,k,checked['version'],FIRST,'undo','撤销本次回复修改并复核。')
            self.assertEqual({issue['id']}, {i['id'] for i in undo['unresolved']})
            self.assertIn(issue['id'], {i['id'] for i in engine.run(k)['issues']})


if __name__ == '__main__':
    unittest.main()
