"""The author and validators must agree on what a direct reading proves."""
from copy import deepcopy
import unittest

from test_dual import ROOT, read_json
from fast_checks import canonical_draft
from dataset_io import REV, iter_turns
import author_payload
import author_retry
import evidence
import production
import qa_contract


def compact():
    raw = author_payload._status_examples(False)
    raw['batch'].update(schema='v3', revision=REV[:7])
    case = raw['cases'][0]
    t = case['turns'][0]
    t['review'] = '允许口语百分数，不得编造实时状态。'
    return raw, case, t


def check(doc):
    return production.feedback(doc, [dict(task=t['task']) for _, _, t in iter_turns(doc)])


def read_pair():
    d,c,t = compact()
    clock = 'get_reminder_clock'
    d['batch'].update(tools=['get_robot_status',clock],timezone='Asia/Shanghai')
    c['task_goal']='取得当前音量和北京时间。'
    t.update(text='现在音量有多大？也告诉我北京时间。',reply='音量是百分之三十，北京时间八点。',difficulty='中')
    t['tool_policy']['calls'].append(dict(name=clock,arguments=dict(timezone_name='Asia/Shanghai')))
    t['points']['tools'].append(['调用 get_reminder_clock 以 Asia/Shanghai 查询北京时间。','漏查或时区错误。'])
    t['points']['reply'].append(dict(yes='按本轮时钟回执报告北京时间。',no='错报时间或猜测时间。',
        evidence=[dict(turn=1,tool=clock,paths=['$'],require_success=False,optional=True)]))
    return d,c,t


class ResultAssembly(unittest.TestCase):
    def test_independent_read_sources_create_one_result_without_extra_fields(self):
        raw,c,t=read_pair()
        before=deepcopy(raw)
        doc,stats=canonical_draft(raw)
        self.assertEqual(raw,before)
        self.assertEqual(stats['device_results'],1)
        clean=doc['cases'][0]
        branch,=clean['turns'][0]['branches']
        self.assertEqual(clean['completion']['required_branches'],[branch['id']])
        self.assertEqual(len(branch['evidence']),2)
        self.assertEqual({r['tool'] for r in branch['evidence']},set(doc['batch']['tools']))
        self.assertNotIn('completion_review',clean)
        self.assertEqual(clean['turns'][0]['tool_policy'], t['tool_policy'])
        self.assertEqual(list(evidence.blind_groups(doc)), list(evidence.blind_groups(raw)))
        self.assertEqual(check(doc),[])
        self.assertEqual(canonical_draft(doc),(doc,{}))

    def test_distinct_reply_evidence_preserves_paths_without_repeating_or_widening(self):
        raw,c,t=compact()
        c['completion']=dict(required_checks='standard')
        ref=t['points']['reply'][0]['evidence'][0]
        ref.update(paths=['volume'],call=0,require_success=True,optional=False)
        t['points']['reply'].append(deepcopy(t['points']['reply'][0]))
        doc,_=canonical_draft(raw)
        turn=doc['cases'][0]['turns'][0]
        branch,=turn['branches']
        self.assertEqual(branch['evidence'],[dict(ref,require_success=False,optional=True)])
        self.assertEqual(turn['points'],t['points'])
        self.assertIn('不成立',branch['requirement'])
        self.assertIn('待判',branch['requirement'])
        self.assertNotIn('百分之三十',branch['requirement'])
        self.assertEqual(turn['tool_policy']['mode'],'required')

    def test_clock_read_is_bound_to_its_own_request(self):
        raw,case,t=read_pair()
        t['points']['reply']=t['points']['reply'][1:]
        t['points']['tools']=t['points']['tools'][1:]
        t['tool_policy']['calls']=t['tool_policy']['calls'][1:]
        t.update(text='北京时间几点了？',reply='北京时间八点。',difficulty='低')
        case['task_goal']='查询北京时间。'
        doc,_=canonical_draft(raw)
        self.assertEqual(check(doc),[])
        branch,=doc['cases'][0]['turns'][0]['branches']
        self.assertEqual(branch['evidence'][0]['tool'],'get_reminder_clock')
        self.assertIn('目标时区',branch['requirement'])

    def test_no_inference_across_missing_ambiguous_or_non_result_sources(self):
        for bad in [dict(turn=2),dict(turn=True),dict(kind='definition'),dict(paths=[]),
                    dict(tool='get_reminders'),dict(before='adjust_volume'),dict(call=1),dict(call=False)]:
            with self.subTest(ref=bad):
                raw,c,t=compact()
                t['points']['reply'][0]['evidence'][0].update(bad)
                doc,_=canonical_draft(raw)
                self.assertNotIn('branches',doc['cases'][0]['turns'][0])
                self.assertTrue(check(doc))
        raw,c,t=read_pair()
        t['points']['reply'][1].pop('evidence')
        doc,_=canonical_draft(raw)
        self.assertNotIn('branches',doc['cases'][0]['turns'][0])
        self.assertIn('DONE-07',str(check(doc)))

    def test_no_synthesis_for_optional_conditional_duplicate_or_mixed_requests(self):
        for kind in ['max','duplicate','write','condition','optional','assertion','multiturn']:
            with self.subTest(kind=kind):
                raw,c,t=compact()
                calls=t['tool_policy']['calls']
                if kind=='max':
                    calls[0]['max_calls']=2
                if kind=='duplicate':
                    calls.append(deepcopy(calls[0]))
                if kind=='write':
                    calls.append(dict(name='adjust_volume',arguments=dict(action='set',value=25)))
                if kind=='condition':
                    calls[0]['condition']=dict(branch='need',when='met')
                if kind=='optional':
                    calls[0]['optional']=True
                if kind=='assertion':
                    calls[0]['result']=dict(volume=0)
                if kind=='multiturn':
                    c['turns'].append(deepcopy(t))
                doc,stats=canonical_draft(raw)
                self.assertNotIn('device_results',stats)
                self.assertFalse(any(t.get('branches') for t in doc['cases'][0]['turns']))

    def test_explicit_selections_are_never_reinterpreted(self):
        for checks in ('standard',['auto_tools_1','t1_reply_1']):
            raw,c,t=compact()
            c['completion']=dict(required_checks=checks,required_branches=[],verification_turns=[])
            doc,_=canonical_draft(raw)
            self.assertNotIn('branches',doc['cases'][0]['turns'][0])
            self.assertIn('DONE-07',str(check(doc)))
        raw,c,t=compact()
        c.pop('completion')
        doc,_=canonical_draft(raw)
        self.assertNotIn('completion',doc['cases'][0])
        self.assertIn('DONE-01',str(check(doc)))

    def test_bad_branch_proof_is_not_accepted_as_a_live_read(self):
        raw,_,_=compact()
        good,_=canonical_draft(raw)
        t=good['cases'][0]['turns'][0]
        branch,=t['branches']
        valid=dict(op='usable',source=dict(turn=1,tool='get_robot_status',path='volume'))
        other=dict(op='usable',source=dict(turn=1,tool='get_reminder_clock',path='time'))
        for bad in [dict(evidence=[dict(turn=1,tool='get_robot_status',kind='definition',paths=['$'])]),
                    dict(predicate=other),dict(predicate=dict(any=[valid,other])),
                    dict(predicate=dict(op='usable',source=dict(valid['source'],path='$')))]:
            with self.subTest(bad=bad):
                doc=deepcopy(good)
                doc['cases'][0]['turns'][0]['branches'][0].update(bad)
                self.assertIn('DONE-07',str(check(doc)))
        branch['predicate']=valid
        self.assertEqual(check(good),[])

    def test_fallback_cannot_edit_reply_or_only_supply_an_explanation(self):
        raw,c,t=compact()
        c['completion']=dict(required_checks=['t1_reply_1','auto_tools_1'],required_branches=[],verification_turns=[])
        doc,_=canonical_draft(raw)
        errors=check(doc)
        payload=author_retry.prepare({},doc,[dict(ref='1',task=t['task'])],dict(errors=errors))
        target,=payload['targets']
        self.assertEqual(target['fields'],['branches'])
        self.assertEqual(target['case_fields'],['completion.required_branches'])
        base={k:target[k] for k in ('key','ref','stamp')}
        for changes in [dict(changes={'points':{}}),dict(case_changes=dict(completion_review='详述失败情形'))]:
            with self.assertRaises(ValueError):
                author_retry.apply(doc,payload,dict(patches=[dict(base,**changes)]))

    def test_scoped_prompt_examples_pass_the_real_submission_gate(self):
        for paired in (False,True):
            tools=['get_robot_status']+(['adjust_volume'] if paired else [])
            ask='设备管理，查询音量。'+('设置音量后无条件回查。' if paired else '')
            inp=dict(request=ask,part=dict(request=ask,tools=tools,turns=5),groups=1,
                     examples=[read_json(ROOT/'assets/example.json')],baseline=qa_contract.FACTS,**production.guide())
            author_payload.prepare(inp,dict(compact_input=True,compact_output=True))
            self.assertIn('有效读数',production.author_prompt(inp))
            self.assertEqual(set(inp['parameter_catalog']),set(tools))
            example,=author_payload.compact_examples(inp['examples'])
            self.assertEqual(example['cases'][0]['completion'],'standard')
            self.assertEqual(len(example['cases']),1+paired)
            example['batch'].update(schema='v3',revision=REV[:7])
            doc,stats=canonical_draft(example)
            self.assertEqual(stats['device_results'],1)
            if paired:
                self.assertEqual(len(doc['cases'][1]['completion']['required_branches']),2)
                self.assertTrue(doc['cases'][1]['completion_review'])
            author_retry.assemble_reviews(doc,[dict(task='设备管理',alternative='可用口语百分数报告。',shortcut='把示例值当实际结果。')]*len(example['cases']))
            self.assertEqual(check(doc),[])
        self.assertNotIn('有效读数',production.author_prompt({'parameter_catalog':{}}))
