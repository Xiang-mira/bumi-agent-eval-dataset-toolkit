"""Regression tests for A's compact contract, including the rejected two-call shape."""
from copy import deepcopy
from tempfile import TemporaryDirectory
import unittest

from test_dual import ROOT, Engine, Fixture, Store, digest, job, read_json
from dataset_io import iter_turns, make_grid
from fast_checks import canonical_draft
import author_payload
import author_retry
from check_dependencies import automatic_checks
import evidence
import export_platform
import production


def device():
    doc = read_json(ROOT/'assets/example.json')
    case = doc['cases'][3]
    turn = case['turns'][1]
    turn['branches'][0]['id'] = 'clock_known'
    # Keep the source's declared evidence but rebase the example into a single turn.
    for item in [*turn['branches'], *turn['points']['reply']]:
        for ref in item.get('evidence', []):
            ref['turn'] = 1
    case.update(sample_id='Session-001', turns=[turn], completion=dict(
        required_checks=['t1_reply_1','auto_tools_1'], required_branches=['clock_known'],
        verification_turns=[]))
    case.pop('completion_review', None)
    doc['cases'] = [case]
    doc['batch'].pop('quotas', None)
    doc['batch'].pop('execution', None)
    doc['batch'].update(sessions=1, turns=1)
    return doc, case, turn


class StructureTests(unittest.TestCase):
    def test_real_single_turn_error_pattern_keeps_only_one_policy_and_leaves_review_to_author(self):
        doc, case, turn = device()
        turn['tool_score_groups'] = [dict(calls=[i], source={'number': i+1}) for i in range(2)]
        turn['completion'] = case.pop('completion')
        turn['completion']['required_checks'] = ['auto_tools_1','auto_tools_2','t1_reply_1']
        before = deepcopy(doc)
        out, counts = canonical_draft(doc)
        self.assertEqual(doc, before)
        self.assertEqual(counts['tool_check_refs'], 1)
        self.assertEqual(counts['score_requirements'], 2)
        self.assertEqual(out['cases'][0]['completion']['required_checks'], ['auto_tools_1','t1_reply_1'])
        self.assertNotIn('completion_review', out['cases'][0])
        groups = out['cases'][0]['turns'][0]['tool_score_groups']
        for i,g in enumerate(groups):
            self.assertEqual(g['source'], dict(number=i+1,row=2))
            self.assertEqual(g['requirement'], turn['points']['tools'][i][0])
            self.assertEqual(g['semantic_ids'], [])
            self.assertEqual(g['calls'], [i])
        self.assertEqual(len({g['id'] for g in groups}), 2)
        self.assertEqual(canonical_draft(out), (out, {}))
        export_platform._check_projection(out, *export_platform.project(out))

    def test_only_the_complete_unambiguous_single_turn_sequence_can_collapse(self):
        for checks in [['auto_tools_2'], ['auto_tools_1','auto_tools_3'],
                       ['auto_tools_1','auto_tools_2','auto_tools_2'], ['auto_tools_1','auto_args_2']]:
            raw, case, _ = device()
            case['completion']['required_checks'] = checks
            self.assertEqual(canonical_draft(raw)[0]['cases'][0]['completion'], case['completion'])
        for change in ({'optional':True},{'condition':{'branch':'x','when':'met'}},{'max_calls':2}):
            raw, case, turn = device()
            turn['tool_policy']['calls'][0].update(change)
            case['completion']['required_checks'] += ['auto_tools_2']
            self.assertEqual(canonical_draft(raw)[0]['cases'][0]['completion'], case['completion'])

    def test_implicit_groups_follow_unique_names_not_position_and_preserve_collision(self):
        raw, case, turn = device()
        turn.pop('tool_score_groups')
        turn['points']['tools'].reverse()
        turn['points']['reply'][0]['id'] = 'score_1_1'
        case['completion']['required_checks'] = ['score_1_1','auto_tools_1']
        turn['orderedTools'] = True
        out, counts = canonical_draft(raw)
        t = out['cases'][0]['turns'][0]
        self.assertEqual(t['rules'], dict(orderedTools=True))
        self.assertEqual(counts['score_groups'], 2)
        self.assertEqual([g['calls'] for g in t['tool_score_groups']], [[1],[0]])
        self.assertNotIn('score_1_1', [g['id'] for g in t['tool_score_groups']])
        self.assertEqual(canonical_draft(out), (out, {}))
        turn['points']['tools'][0][0] += '另提及 get_robot_status。'
        self.assertNotIn('tool_score_groups', canonical_draft(raw)[0]['cases'][0]['turns'][0])

    def test_explicit_standard_selection_and_conditional_exception(self):
        doc, case, turn = device()
        case['completion'] = dict(required_checks='standard',required_branches=['clock_known'])
        out, _ = canonical_draft(doc)
        self.assertEqual(out['cases'][0]['completion'],dict(required_checks=['t1_reply_1','t1_reply_2','auto_tools_1'],
                         required_branches=['clock_known'],verification_turns=[]))
        case['completion'] = 'standard'
        self.assertNotIsInstance(canonical_draft(doc)[0]['cases'][0]['completion'], dict)
        rem = read_json(ROOT/'assets/reminder-draft.json')
        rem['cases'][0]['completion']['required_checks'] = 'standard'
        self.assertIn('DONE-01',str(production.feedback(canonical_draft(rem)[0],[dict(task='提醒管理')])))
        case['completion'] = dict(required_checks=['auto_args_1'],required_branches=[])
        self.assertEqual(canonical_draft(doc)[0]['cases'][0]['completion']['required_checks'],['auto_args_1'])

    def test_semantic_only_calls_do_not_offer_static_argument_checks(self):
        doc,case,turn = device()
        p = turn['tool_policy']
        p['calls'] = [dict(name='get_reminders',arguments={})]
        turn['tool_semantics'] = [dict(id='selection',tool='get_reminders')]
        turn['tool_score_groups'] = [dict(calls=[0]),dict(calls=[])]
        out,_ = canonical_draft(doc)
        self.assertTrue(all('semantic_ids' not in g for g in out['cases'][0]['turns'][0]['tool_score_groups']))
        self.assertEqual(list(automatic_checks(turn,1,doc['batch'])),['auto_tools_1'])
        self.assertNotIn('auto_args_1',evidence.case_outline(case,doc['batch'])[0]['checks'])
        p['calls'][0]['stable_arguments'] = ['key']
        self.assertIn('auto_args_1',list(automatic_checks(turn,1,doc['batch'])))

    def test_tool_details_follow_catalogue_and_never_remove_grant_limits(self):
        for catalogue,want in [({},False),({'get_reminders':{}},True),(None,True)]:
            data = {} if catalogue is None else {'parameter_catalog':catalogue}
            text=production.author_prompt(data)
            self.assertEqual('tool_score_groups' in text,want)
            self.assertIn('batch.tools',text)
            self.assertIn('set_output_light',text)
            self.assertIn('completion_review',text)

    def test_compact_examples_preserve_cases_and_evidence_without_modifying_references(self):
        for name in ['example','reminder-draft']:
            full = read_json(ROOT/f'assets/{name}.json')
            before = deepcopy(full)
            raw = author_payload.compact_examples([full])[0]
            self.assertEqual(full,before)
            self.assertNotIn('schema',raw['batch'])
            raw['batch'] = deepcopy(full['batch'])
            doc,_ = canonical_draft(raw)
            self.assertEqual(make_grid(doc),make_grid(full))
            self.assertEqual(list(evidence.blind_groups(doc)),list(evidence.blind_groups(full)))
            self.assertEqual(production.feedback(doc,[dict(task=t['task']) for _,_,t in iter_turns(doc)]),[])
            self.assertEqual(canonical_draft(doc), (doc,{}))
            for a,b in zip(doc['cases'],full['cases']):
                self.assertEqual(a['completion']['required_branches'],b['completion']['required_branches'])
                self.assertCountEqual(a['completion']['required_checks'],b['completion']['required_checks'])

    def test_only_one_shared_field_is_writable(self):
        doc = read_json(ROOT/'assets/example.json')
        plan = [dict(ref=str(i),task=t['task']) for i,(_,_,t) in enumerate(iter_turns(doc))]
        for code, name in [('DONE-02 多个分支需同时成立','completion_review'),
                           ('DONE-03 required_checks 引用失效或重复','completion.required_checks')]:
            error = 'Session-004/T01 '+code
            payload = author_retry.prepare(dict(parameter_catalog={},baseline={}), doc,plan,dict(errors=[error]))
            target = payload['targets'][0]
            self.assertEqual(target['fields'],[])
            self.assertEqual(target['case_fields'],[name])
            self.assertNotIn('parameter_catalog',payload)
            identity = {k:target[k] for k in ('key','ref','stamp')}
            for bad in [dict(changes={'rules':[]}),dict(changes={'points':{}}),
                        dict(case_changes={'completion':{}}),dict(changes={'tool_score_groups':[]})]:
                with self.assertRaises(ValueError):
                    author_retry.apply(doc,payload,dict(patches=[dict(identity,**bad)]))
            if name.endswith('required_checks'):
                options = payload['context']['Session-004']['completion_options']
                self.assertIn('auto_tools_2',options[1]['checks'])
                self.assertNotIn('status_2_0',options[1]['checks'])
                value = ['t1_reply_1', 't2_reply_1']
            else:
                value = '两轮各有可核对的结果，可在同一会话内依次得到。'
            patch = dict(identity, case_changes={name:value})
            changed = author_retry.apply(doc,payload,dict(patches=[patch]))
            self.assertEqual(changed['cases'][3]['turns'],doc['cases'][3]['turns'])
            self.assertEqual(changed['cases'][3]['completion']['required_branches'],['available1','available2'])
            self.assertNotEqual(changed,doc)

    def test_single_case_explanation_only_and_incomplete_score_map(self):
        for defect in ('completion_review','calls'):
            raw=read_json(ROOT/'assets/reminder-draft.json')
            case=raw['cases'][0]
            if defect=='completion_review':
                case.pop(defect)
            else:
                case['turns'][0]['tool_score_groups'][0].pop(defect)
            doc,_=canonical_draft(raw)
            plan=[dict(task='提醒管理',ref='one')]
            errors=production.feedback(doc,plan)
            data=author_retry.prepare({},doc,plan,dict(errors=errors))
            self.assertIsNotNone(data, errors)
            target=data['targets'][0]
            if defect=='completion_review':
                self.assertEqual((target['fields'],target['case_fields']),([],['completion_review']))
            else:
                self.assertEqual((target['fields'],target['case_fields']),(['tool_score_groups'],[]))

    def test_missing_completion_is_located_and_explicit_conflicts_are_retained(self):
        raw=read_json(ROOT/'assets/reminder-draft.json')
        case=raw['cases'][0]
        case.pop('completion')
        doc,_=canonical_draft(raw)
        feedback=production.feedback(doc,[dict(task='提醒管理')])
        self.assertTrue(any(x.startswith('Session-001/T01 DONE-01') for x in feedback),feedback)
        self.assertNotIn('completion',doc['cases'][0])
        raw,case,turn=device()
        turn['rules']={'orderedTools':True}
        turn['orderedTools']=False
        new=canonical_draft(raw)[0]
        self.assertEqual(new['cases'][0]['turns'][0]['rules'],turn['rules'])
        self.assertIn('MAP-02',str(production.feedback(new,[dict(task=turn['task'])])))

    def test_engine_reassembles_compact_contract_before_blind_review(self):
        class Compact(Fixture):
            def call(self,role,prompt,data):
                result,receipt = super().call(role,prompt,data)
                if role=='author':
                    self.sent = deepcopy(data['examples'])
                    result['draft'] = author_payload.compact_examples([result['draft']])[0]
                    self.received = deepcopy(result)
                    receipt['output'] = digest(result)
                return result,receipt

        with TemporaryDirectory() as tmp:
            st = Store(tmp,'assembly')
            provider = Compact()
            state = job(st,'缩写',provider,mode='create',purpose='development',turns=1,request='提醒管理，改期后复查。')
            state['frozen'].update(compact_input=True,compact_output=True)
            st.save(state,'启用精简交稿',{})
            done = Engine(st,provider).run(state['id'])
            self.assertEqual(done['status'],'passed',done.get('error'))
            self.assertEqual([role for role,_ in provider.calls].count('author'),1)
            self.assertNotIn('schema',provider.sent[0]['batch'])
            self.assertEqual(done['blueprints'][0]['receipt'],digest(provider.received))
            self.assertEqual(done['normalizations'][0]['changes']['score_ids'],3)
            self.assertEqual(st.audit_calls(state['id'],done['receipt_hashes']),len(st.receipts(state['id'])))
