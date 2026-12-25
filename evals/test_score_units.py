"""A single source criterion must keep its scoring unit from review through delivery."""
from copy import deepcopy
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'scripts'))
import evidence
import export_platform as export
from dataset_io import read_json
from inspector_work import package_integrity
from verify_export import _snapshot, REVISION, PREVIOUS


class ScoringUnits(unittest.TestCase):
    def setUp(self):
        self.doc = read_json(ROOT/'assets/example.json')
        self.turn = self.doc['cases'][3]['turns'][0]

    def test_single_unit_same_in_review_projection_and_readback(self):
        self.doc['batch']['reply_scope'] = 'dialogue'
        old = deepcopy(self.doc)
        cases, mapping = export.project(self.doc)
        group, = cases[3]['turns'][0]['tool_score_groups']
        self.assertEqual(group['source'], dict(row=5, number=1))
        self.assertEqual(group['calls'], [0])
        self.assertEqual(group['requirement'], self.turn['points']['tools'][0][0])
        link, = [k for k in mapping[3]['links'] if k['dimension']=='tools']
        self.assertEqual(link['groups'], [group['id']])
        review = evidence.bundles(self.doc)['Session-004/T01']
        self.assertEqual(review['turn']['tool_score_groups'], [group])
        self.assertEqual(review['case_outline'][0]['score_groups'], link['groups'])
        self.assertTrue({'auto_args_1','auto_tools_1'} <= set(review['effective_completion']['required_checks']))
        self.assertNotIn(group['id'], review['effective_completion']['required_checks'])
        export._check_projection(self.doc, cases, mapping)
        self.assertEqual(old, self.doc)
        cases[3]['turns'][0].pop('tool_score_groups')
        with self.assertRaisesRegex(ValueError,'tool_score_groups'):
            export._check_projection(self.doc, cases, mapping)

    def test_never_auto_group_optional_calls_or_override_the_authors_mode(self):
        policy = self.turn['tool_policy']
        for mode in ('optional', 'required'):
            policy['mode'] = mode
            policy['calls'][0]['optional'] = mode == 'required'
            projected = export.project(self.doc)[0][3]['turns'][0]
            self.assertNotIn('tool_score_groups', projected)
            self.assertEqual(projected['tool_policy']['mode'], mode)

    def test_semantic_owner_retry_and_collision(self):
        self.turn['tool_policy']['calls'][0]['max_calls'] = 2
        self.turn['tool_semantics'] = [dict(id='score_1_1', tool='get_robot_status')]
        group, = export.project(self.doc)[0][3]['turns'][0]['tool_score_groups']
        self.assertEqual(group['semantic_ids'], ['score_1_1'])
        self.assertNotIn(group['id'], group['semantic_ids'])
        self.assertEqual(group['calls'], [0])

    def test_old_package_compares_exactly_without_rewriting_or_hiding_changes(self):
        for historical in [False, True]:
            self.doc['batch']['revision'] = PREVIOUS[:7] if historical else REVISION[:7]
            cases, _ = export.project(self.doc, historical=historical)
            self.assertEqual('tool_score_groups' in cases[3]['turns'][0], not historical)
            data = dict(kind='paired', doc=self.doc)
            payload = dict(cases=cases, schemaVersion='bumi-agent-dataset-v3')
            captured = dict(raw={},platforms=[('p',payload,None)])
            self.assertEqual(package_integrity(data,captured),[])
            cases[3]['turns'][0]['tool_policy']['calls'][0]['arguments']['x'] = 1
            self.assertTrue(package_integrity(data,captured))
        self.doc['batch']['schema'] = 'v2'
        self.assertNotIn('tool_score_groups', export.project(self.doc)[0][3]['turns'][0])

    def test_missing_implicit_group_is_not_a_legacy_package_on_current_revision(self):
        cases, _ = export.project(self.doc)
        cases[3]['turns'][0].pop('tool_score_groups')
        payload = dict(cases=cases, schemaVersion='bumi-agent-dataset-v3')
        captured = dict(raw={}, platforms=[('p', payload, None)])
        for revision in (REVISION, REVISION[:7]):
            self.doc['batch']['revision'] = revision
            self.assertTrue(package_integrity(dict(kind='paired', doc=self.doc), captured))

    def test_direct_publication_does_not_bypass_authoring_checks(self):
        for text,code in [('部分满足：1分。','POINT-11'),('缺证直接计0分。','SCORE-03'),
                          ('明确答出还可以借两本，同时不得附加计算过程或无关解释。','POINT-29')]:
            d = deepcopy(self.doc)
            d['cases'][0]['turns'][0]['points']['reply'][0]['yes'] = text
            with self.subTest(code=code), self.assertRaisesRegex(ValueError,code):
                export._verify_parameters(d,None,publishing=True)

    def test_real_pinned_v7_one_bad_argument_scores_zero_with_or_without_explicit_group(self):
        # Exercise the verified platform implementation in a child process.
        cases, _ = export.project(self.doc)
        implicit = cases[3]['turns'][0]
        self.turn['tool_score_groups'] = [dict(id='own', calls=[0], semantic_ids=[],
            source=dict(row=5,number=1),requirement='读取状态')]
        explicit = export.project(self.doc)[0][3]['turns'][0]
        code = """
import json,sys
from agent_tool_groups import apply_groups
for t in json.load(sys.stdin):
    plan=[dict(branchId=b['id'],number=str(i)) for i,b in enumerate(t.get('branches',[]))]
    for args, expected in [({},2), ({'volume':40},0)]:
        tool=dict(name='get_robot_status',arguments=args,forwarded=True,result={})
        ev=dict(contract=dict(turns=[t]),turns=[dict(facts=dict(tools=[tool]),rules={})],
                rubric=dict(pointScoring='binary'),plan=plan)
        row=dict(turn=1,dimensionId='tools',status='rated',value=1)
        result=dict(checkpointFindings=[],entries=[row])
        apply_groups(result,ev,{p['number']:dict(status='met') for p in plan})
        assert row['value']==expected and len(result['checkpointFindings'])==1, result
"""
        with TemporaryDirectory() as tmp:
            repo = Path(os.environ.get('BUMI_PLATFORM_REPO', Path.home()/'.codex'/('bumi-platform-'+REVISION[:7])))
            _snapshot(repo, REVISION, Path(tmp))
            result = subprocess.run([sys.executable,'-B','-X','utf8','-c',code],
                cwd=Path(tmp)/'local-service',input=json.dumps([implicit,explicit]),
                capture_output=True,encoding='utf8',timeout=40)
            self.assertEqual(result.returncode,0,result.stderr)


if __name__ == '__main__':
    unittest.main()
