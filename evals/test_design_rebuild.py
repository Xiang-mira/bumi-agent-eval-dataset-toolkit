"""Offline fixture receipts for opt-in single-claim correction."""
from copy import deepcopy
import tempfile
import unittest

from test_dual import Engine, Fixture, Store, ROOT, Unavailable, digest, flatten, job, read_json
import contracts
import design_rebuild
from dual import request_revision
import initial_report

KEY = 'Session-001/T01'
CORRECT = '依据唯一记录原编号与查询回执核查改期。'


class Conflict(Fixture):
    mistake = '根据衣服的归属划分天气。'
    deny = tamper = False

    def call(self, role, prompt, data):
        raw, receipt = super().call(role, prompt, data)
        if role == 'author':
            if data.get('purpose') == 'claim_rebuild':
                raw = {k: data[k] for k in ('key', 'ref', 'stamp')}
                raw['claim'] = CORRECT
                if self.tamper:
                    raw['completion'] = '不再要求用户的查后回读'
            else:
                raw['blueprint'][0]['claim'] = self.mistake
        if role == 'review':
            for row, item in zip(data, raw['items'], strict=True):
                if 'claim_rebuild' in row:
                    item['claim_check'] = dict(accepted=not self.deny, basis='原说明与委托冲突，新说明保持原考点')
                elif row['evidence_plan']['claim'] == self.mistake:
                    item['issues'].append(dict(field='evidence_plan.claim', category='defect', decision='repair',
                        severity='P1', reason='能力声明中的衣服归属与题干、证据和完成条件冲突',
                        example='正确改期仍无法给出衣服归属', fix='按原委托、题干和证据重写声明'))
        receipt['output'] = digest(raw)
        return raw, receipt


class RebuildTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = tmp.name
        self.store = Store(tmp.name, 'claims')
        self.provider = Conflict()
        self.engine = Engine(self.store, self.provider)

    def ready(self):
        s = job(self.store, '说明重建', self.provider, request='提醒改期并回查', mode='create',
                purpose='development', turns=1, report_first=True)
        s = self.engine.run(s['id'])
        self.assertEqual(s['status'], 'reviewed')
        self.assertEqual([q['field'] for q in s['issues']], ['evidence_plan.claim'])
        return request_revision(self.store, s['id'], s['version'], [KEY])

    def test_only_claim_changes_and_approved_version_survives_another_inspection(self):
        s = self.ready()
        before = deepcopy(s)
        report = initial_report.download(self.store, s)
        self.assertTrue(design_rebuild.process(self.engine, s))
        self.assertEqual(s['status'], 'passed')
        self.assertEqual(s['issues'], [])
        self.assertEqual(s['plans'][KEY], dict(before['plans'][KEY], claim=CORRECT))
        for field in ('blueprints', 'doc', 'seals', 'briefs', 'source', 'initial_report'):
            self.assertEqual(s[field], before[field])
        self.assertEqual(report, initial_report.download(self.store, s))
        self.assertEqual(s['checkedVersion'], contracts.version(s))
        self.assertEqual(self.store.audit_calls(s['id'], s['receipt_hashes']), 5)
        self.assertEqual([r for r, d in self.provider.calls], ['author', 'blind', 'review', 'author', 'review'])
        self.assertEqual(s['design_history'][0]['affected'], [KEY])
        self.assertEqual(s['design_history'][0]['review'][KEY], s['review'][KEY])
        design_rebuild.verify(s)
        design_rebuild.verify(s, self.store)
        stale = deepcopy(s)
        stale['plans'][KEY]['claim'] = '编造的其他考查目标'
        with self.assertRaises(ValueError):
            design_rebuild.verify(stale)
        stale['design_history'][0]['after'] = stale['plans'][KEY]['claim']
        with self.assertRaisesRegex(ValueError, '原始回执'):
            design_rebuild.verify(stale, self.store)
        stale = deepcopy(s)
        stale['design_history'][0]['review'][KEY]['basis'] = '伪造独立复核结论'
        with self.assertRaisesRegex(ValueError, '独立回执'):
            design_rebuild.verify(stale, self.store)
        s.update(status='pending', cycle=1, plans={}, review={}, seals={})
        self.engine.inspect(s)
        self.assertEqual(s['plans'][KEY]['claim'], CORRECT)
        self.assertEqual(s['status'], 'passed')

    def test_invalid_author_or_independent_rejection_goes_to_human(self):
        for attr in ('tamper', 'deny'):
            with self.subTest(attr=attr):
                # Use the identical original claim without introducing a history dispute.
                self.store = Store(self.root, 'claims-'+attr)
                self.engine = Engine(self.store, self.provider)
                self.provider.tamper = self.provider.deny = False
                setattr(self.provider, attr, True)
                s = self.ready()
                before = deepcopy(s)
                self.assertTrue(design_rebuild.process(self.engine, s))
                self.assertEqual((s['status'], s['issues'][0]['decision']), ('reviewed', 'human'))
                self.assertEqual(s['plans'], before['plans'])
                self.assertEqual(s['review'], before['review'])
                self.assertEqual(s['design_history'][0]['status'], 'human')
                self.assertEqual(s['eligible'], [])
                self.assertEqual(s['checkedVersion'], contracts.version(s))
                self.assertEqual(len(s['design_history'][0]['receipts']), 1 if attr == 'tamper' else 2)
                s.update(status='repair', eligible=[KEY])
                s['issues'][0]['decision'] = 'repair'
                calls = len(self.provider.calls)
                self.assertTrue(design_rebuild.process(self.engine, s))
                self.assertEqual(len(self.provider.calls), calls)
                self.assertEqual(len(s['design_history']), 1)

    def test_resume_reuses_saved_author_receipt(self):
        s = self.ready()
        self.provider.crash = 'review'
        with self.assertRaises(Unavailable):
            self.engine.run(s['id'])
        paused = self.store.get(s['id'])
        self.assertEqual(paused['status'], 'paused')
        self.assertIn('design_pending', paused)
        result = Engine(self.store, self.provider).run(s['id'])
        self.assertEqual(result['status'], 'passed')
        self.assertEqual(sum(r == 'author' and d.get('purpose') == 'claim_rebuild'
                             for r, d in self.provider.calls), 1)
        self.assertEqual(self.store.audit_calls(s['id'], result['receipt_hashes']), 5)

    def test_no_second_author_attempt_after_uncertain_response(self):
        s = self.ready()
        self.provider.crash = 'author'
        with self.assertRaises(Unavailable):
            self.engine.run(s['id'])
        n = len(self.provider.calls)
        result = Engine(self.store, self.provider).run(s['id'])
        self.assertEqual(len(self.provider.calls), n)
        self.assertEqual(result['status'], 'reviewed')
        self.assertEqual(result['issues'][0]['decision'], 'human')

    def test_other_findings_preserved(self):
        s = self.ready()
        other = dict(s['issues'][0], id='other', field='reply', reason='另有原始问题待复核')
        s['issues'].append(other)
        self.assertFalse(design_rebuild.process(self.engine, s))
        self.assertEqual(s['issues'], [other])
        self.assertEqual(s['eligible'], [KEY])
        self.assertEqual(s['status'], 'repair')

    def test_opt_in_field_and_seal_boundary(self):
        s = self.ready()
        calls = len(self.provider.calls)
        for change in [dict(revision_requested=[]), dict(eligible=[]), dict(mode='revise'),
                       dict(frozen=dict(s['frozen'], report_first=False))]:
            self.assertFalse(design_rebuild.process(self.engine, dict(s, **change)))
        typo = deepcopy(s)
        typo['issues'][0]['field'] = 'turn.sources'
        self.assertFalse(design_rebuild.process(self.engine, typo))
        typo = deepcopy(s)
        defect = typo['review'][KEY]['issues'][0]
        defect['reason'] = '分组会话编号不符，合并后 Session-028 指向组内编号'
        typo['issues'][0].update(defect, id=digest([KEY, defect])[:24])
        self.assertFalse(design_rebuild.process(self.engine, typo))
        s['seals'][KEY]['value']['expect'] = '伪造盲审预期'
        s['checkedVersion'] = contracts.version(s)
        with self.assertRaisesRegex(ValueError, '盲审封存'):
            design_rebuild.process(self.engine, s)
        self.assertEqual(len(self.provider.calls), calls)

    def test_dependencies_exclude_unrelated_interleaved_sessions(self):
        target = 'Session-005/T02'
        expected = ['Session-005/T01', target]

        class Memory(Conflict):
            def call(self, role, prompt, data):
                raw, receipt = super().call(role, prompt, data)
                if role == 'author' and 'slots' in data:
                    raw['draft'] = read_json(ROOT/'assets/example.json')
                    for plan, (k, turn) in zip(raw['blueprint'], flatten(raw['draft']).items(), strict=True):
                        plan.update(task=turn['task'], claim=self.mistake if k == target else '核对原话任务目标')
                elif role == 'author':
                    raw['claim'] = '根据原约定和当天临时存放区分今天和明天。'
                if role == 'review':
                    for row, item in zip(data, raw['items'], strict=True):
                        if row['key'] == KEY:
                            item['issues'].append(dict(field='reply', category='defect', decision='repair',
                                severity='P1', reason='另一会话仍有问题待修订',
                                example='另一会话的独立反例', fix='请单独核对该题答案'))
                receipt['output'] = digest(raw)
                return raw, receipt

        provider = Memory()
        s = job(self.store, '跨会话', provider, request='知识、陪伴、互动、设备与同一会话记忆。batch.short_term_window=10', mode='create',
                purpose='development', turns=7, parts=[dict(turns=7)], limit=2, report_first=True)
        before = Engine(self.store, provider).run(s['id'])
        self.assertIn(target, before['eligible'], before['issues'])
        request_revision(self.store, s['id'], before['version'], [target])
        state = Engine(self.store, provider).run(s['id'])
        self.assertEqual(state['status'], 'reviewed')
        self.assertEqual(state['eligible'], [KEY])
        self.assertEqual(state['design_history'][0]['affected'], expected)
        self.assertEqual(state['design_history'][0]['status'], 'approved')
        self.assertEqual(state['seals'], before['seals'])
        rows = [r['key'] for role, data in provider.calls if role == 'review' for r in data if 'claim_rebuild' in r]
        self.assertEqual(rows, expected)
        for key in before['review'].keys() - set(expected):
            self.assertEqual(state['review'][key], before['review'][key])
        design_rebuild.verify(state, self.store)



class Arithmetic(Fixture):
    answer = '报告全天合计耗电19.5瓦时或其等值。'
    field = 'evidence_plan.completion'
    deny = False

    def call(self,role,prompt,data):
        raw,receipt=super().call(role,prompt,data)
        if role=='author' and data.get('purpose')=='completion_rebuild':
            raw={k:data[k] for k in ('key','ref','stamp')}
            raw.update(completion=self.answer)
        elif role=='author' and 'slots' in data:
            doc=raw['draft']
            doc['batch'].update(tools=[])
            case=doc['cases'][0]
            case.clear()
            case.update(sample_id='Session-001',task_goal='核算灯带全天耗电量。',
                completion=dict(required_checks=['t1_reply_1'],required_branches=[],verification_turns=[]),
                turns=[dict(task='知识问答',difficulty='中',speaker='A',
                text='灯带亮灯功率8瓦，待机功率0.5瓦，一天开灯1小时，其余时间待机，一天用多少电？',
                reply='一天耗电19.5瓦时。',basis={'reply':['中','分两段计算工作与待机耗电量。']},
                points={'reply':[dict(yes='报告全天耗电19.5瓦时或等值结果。',no='漏报或计算耗电量错误。',category='事实准确性')]},
                review='可用度作为单位。不能只计算亮灯耗电量。')])
            raw['blueprint'][0].update(task='知识问答',claim='核算两种状态总耗电量。',evidence='按两种状态分别计算耗电。',
                    shortcut='只计算亮灯耗电量。',alternative='允许使用等值的千瓦时。',missing='没有给出合计耗电量。',
                    completion='报告全天合计耗电十八瓦时或其等值。')
        elif role=='blind':
            item=raw['items'][0]
            item.update(expect='8瓦时加11.5瓦时合计19.5瓦时。')
            item['requirements']['C5']=[dict(kind='result',goal='全天合计耗电19.5瓦时。')]
        elif role=='review':
            for row,item in zip(data,raw['items']):
                if 'claim_rebuild' in row:
                    item.update(claim_check=dict(accepted=not self.deny,basis='亮灯8瓦时加待机11.5瓦时合计19.5瓦时。'))
                elif '十八' in row['evidence_plan']['completion']:
                    item['issues'].append(dict(field=self.field,category='defect',decision='repair',severity='P1',
                        reason='完成说明十八瓦时与独立复算和实际判据冲突。',example='19.5瓦时被错误否定。',
                        fix='只更正完成说明的计算结果。'))
        receipt['output']=digest(raw)
        return raw,receipt


class ArithmeticReview(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store=Store(tmp.name,'arithmetic')
        self.provider=Arithmetic()
        self.engine=Engine(self.store,self.provider)

    def ready(self):
        state=job(self.store,'计算',self.provider,request='知识问答，计算灯带全天耗电量。',mode='create',
                  purpose='development',turns=1,report_first=True)
        s=self.engine.run(state['id'])
        return request_revision(self.store,s['id'],s['version'],[KEY])

    def test_change_only_number_and_require_verified_receipts(self):
        s=self.ready()
        before=deepcopy(s)
        s.update(auto_running=True,auto_rounds={KEY:1})
        self.assertTrue(design_rebuild.process(self.engine,s))
        self.assertEqual(s['status'],'passed')
        self.assertEqual(s['auto_rounds'][KEY],2)
        for name in ['blueprints','seals','doc','initial_report']:
            self.assertEqual(s[name],before[name])
        self.assertEqual(s['plans'][KEY],dict(before['plans'][KEY],completion=self.provider.answer))
        self.assertEqual([role for role,data in self.provider.calls][-2:],['author','review'])
        design_rebuild.verify(s,self.store)
        s['design_history'][0]['after']=s['plans'][KEY]['completion']='报告全天合计耗电17瓦时或其等值。'
        with self.assertRaises(ValueError):
            design_rebuild.verify(s,self.store)

    def test_no_authority_no_multiple_fields_no_extra_round(self):
        s=self.ready()
        for field in ('security','memory','branches','tool_policy','sources'):
            bad=deepcopy(s)
            flatten(bad['doc'])[KEY][field]=dict(mode='required')
            self.assertIsNone(design_rebuild._replacement(bad,KEY,bad['plans'][KEY]))
        self.assertIsNone(design_rebuild._replacement(s,KEY,dict(s['plans'][KEY],alternative='允许十八瓦时。')))
        s.update(auto_running=True,auto_rounds={KEY:2})
        self.assertTrue(design_rebuild.process(self.engine,s))
        self.assertEqual(s['issues'][0]['decision'],'human')
        self.assertEqual(len(self.provider.calls),3)

    def test_multiple_fields_cannot_be_resolved_by_changing_one_number(self):
        self.provider.field='evidence_plan.alternative、evidence_plan.completion'
        s=self.ready()
        before=deepcopy(s['plans'])
        self.assertTrue(design_rebuild.process(self.engine,s))
        self.assertEqual(s['issues'][0]['decision'],'human')
        self.assertEqual(s['plans'],before)
        self.assertEqual(len(self.provider.calls),3)

    def test_wrong_unit_or_new_rule_rejected(self):
        self.provider.answer='报告全天合计耗电19.5千瓦时或其等值。'
        s=self.ready()
        self.assertTrue(design_rebuild.process(self.engine,s))
        self.assertEqual(s['issues'][0]['decision'],'human')
        self.assertEqual(s['design_history'][0]['status'],'human')

    def test_independent_rejection(self):
        self.provider.deny=True
        s=self.ready()
        self.assertTrue(design_rebuild.process(self.engine,s))
        self.assertEqual(s['issues'][0]['decision'],'human')
        self.assertEqual(len(s['design_history'][0]['receipts']),2)
