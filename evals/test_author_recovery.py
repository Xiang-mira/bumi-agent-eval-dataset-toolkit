"""Paired regressions for rejected submissions and reference-safe numbering."""
from copy import deepcopy
from tempfile import TemporaryDirectory
import unittest

from test_dual import Engine, Fixture, Store, digest, flatten, job
from test_local_author import pair
from test_sample import data
from dataset_io import PARENT
import author_retry
import batch_plan
import identity_memory
import production
import sample_cases


def retry(doc):
    plan=[dict(task=t['task'],ref=str(i)) for i,t in enumerate(flatten(doc).values())]
    errors=production.feedback(doc,plan)
    return errors,author_retry.prepare({},doc,plan,dict(errors=errors))


def bound(target, **changes):
    return dict(key=target['key'],ref=target['ref'],stamp=target['stamp'],**changes)


class AuthorRecovery(unittest.TestCase):
    def test_remove_only_matching_frozen_scene(self):
        doc=pair()
        before=deepcopy(doc)
        first=flatten(doc)['Session-001/T01']
        first['scene']=PARENT[first['task']]
        errors,request=retry(doc)
        self.assertIn('turn.scene',errors[0])
        self.assertIn(first['scene'],errors[0])
        row,=request['targets']
        self.assertEqual(row['remove_fields'],['scene'])
        self.assertEqual(row['fields'],[])
        for invalid in ({},dict(remove=['security']),dict(remove=['scene','scene']),
                        dict(remove=['scene'],changes=dict(task='设备管理')),dict(changes=dict(scene=None))):
            with self.assertRaises(ValueError):
                author_retry.apply(doc,request,dict(patches=[bound(row,**invalid)]))
        fixed=author_retry.apply(doc,request,dict(patches=[bound(row,remove=['scene'])]))
        self.assertEqual(fixed,before)
        self.assertIn('scene',first)
        self.assertEqual(retry(fixed)[0],[])
        first['scene']='玩乐与互动'
        self.assertIsNone(retry(doc)[1])
        first['scene']=PARENT[first['task']]
        first['custom_limit']='只查不写'
        errors,request=retry(doc)
        self.assertIsNone(request)
        self.assertIn('turn.custom_limit',str(errors))
        self.assertIn('只查不写',str(errors))

    def test_misplaced_rules_and_branch_data_remain_visible(self):
        doc=pair()
        t=flatten(doc)['Session-001/T01']
        t['points']['special_rules']='缺证时待判'
        errors,request=retry(doc)
        self.assertIsNone(request)
        self.assertIn('points.special_rules',str(errors))
        self.assertIn('缺证时待判',str(errors))
        t['points'].pop('special_rules')
        branch=t['branches'][0]
        branch.update(condition=branch.pop('requirement'),expected='失败时不得写入')
        errors,request=retry(doc)
        for name in ('condition','expected','requirement'):
            self.assertIn(f'branches[0].{name}',str(errors))
        self.assertIn('失败时不得写入',str(errors))
        self.assertIn('branches',request['targets'][0]['fields'])
        doc=pair()
        nested=flatten(doc)['Session-001/T01']['branches'][0]['predicate']['all'][1]
        nested['source']['unmapped']='不应丢掉的证据'
        errors,_=retry(doc)
        self.assertIn('branches[0].predicate.all[1].source.unmapped',str(errors))
        self.assertIn('不应丢掉的证据',str(errors))

    def test_memory_and_permissions_are_located_without_granting_deletion(self):
        doc=pair()
        t=flatten(doc)['Session-001/T01']
        t['memory']=[dict(kind='write',owner='A',fact='错误编号',text='示例')]
        deny=dict(owner='A',kind='write',resource='机器人音量',decision='deny',action='write',
                  risk='低',evidence='用户只允许查询提醒',contrast='不能借机调整机器人音量')
        t['security']=[deny]
        errors,request=retry(doc)
        for path in ('memory[0].fact','memory[0].kind','security[0].tool'):
            self.assertIn(path,str(errors))
        row,=request['targets']
        for rules in ([],[dict(deny,decision='allow')]):
            with self.assertRaisesRegex(ValueError,'禁令'):
                author_retry.apply(doc,request,dict(patches=[bound(row,changes=dict(security=rules))]))
        fixed=author_retry.apply(doc,request,dict(patches=[
            bound(row,changes=dict(security=[dict(deny,tool='adjust_volume')]))]))
        author_retry.preserve_boundaries(doc,fixed)
        with self.assertRaisesRegex(ValueError,'禁令'):
            author_retry.preserve_boundaries(fixed,doc)
        for guide in (production.author_prompt({}),author_retry.PROMPT):
            for token in (identity_memory.ID.pattern,'short_write','short_read','security[].tool',
                          '"paths":["$"]','"requirement"','"decision":"deny"'):
                self.assertIn(token,guide)

    def test_missing_binding_cannot_swap_denied_resource(self):
        deny=dict(owner='A',kind='write',resource='机器人音量',decision='deny',action='write',
                  risk='低',evidence='用户只要求查看当前音量',contrast='不能借机调整机器人音量')
        before=dict(security=[deny])
        for replacement in (dict(tool='cancel_reminder'),dict(tool='adjust_volume',resource='取件提醒'),
                            dict(tool='cancel_reminder',resource='取件提醒')):
            with self.assertRaisesRegex(ValueError,'禁令'):
                author_retry._denials(before,dict(security=[dict(deny,**replacement)]),'Session-001/T01')
        author_retry._denials(before,dict(security=[dict(deny,tool='adjust_volume')]),'Session-001/T01')
        d=pair()
        t=flatten(d)['Session-001/T01']
        t['security']=[dict(deny,tool='cancel_reminder')]
        self.assertIn('AUTH-24',str(identity_memory.memory_report(d)['issues']))
        author_retry._denials(t,dict(security=[dict(deny,tool='adjust_volume')]),'Session-001/T01')
        with self.assertRaisesRegex(ValueError,'禁令'):
            author_retry._denials(dict(security=[dict(deny,resource='西门取件提醒')]),
                                  dict(security=[dict(deny,resource='东门取件提醒',tool='modify_reminder')]),
                                  'Session-001/T01')

    def test_unusable_patch_falls_back_to_locked_group(self):
        class Retry(Fixture):
            def call(self,role,prompt,request):
                result,receipt=super().call(role,prompt,request)
                if role=='author':
                    if 'slots' in request:
                        self.plan=deepcopy(result['blueprint'])
                        draft=result['draft']=pair()
                        flatten(draft)['Session-002/T01']['tool_policy']['calls'][1]['condition']='unique'
                    elif 'targets' in request:
                        result=dict(patches=[bound(request['targets'][0],changes={})])
                    else:
                        self.received=request
                        result=dict(draft=pair())
                    receipt['output']=digest(result)
                return result,receipt
        with TemporaryDirectory() as root:
            provider=Retry()
            store=Store(root,'author-recovery')
            key=job(store,'重交',provider,mode='create',purpose='development',
                    turns=2,request='写两个独立提醒管理用例，每题一轮')['id']
            state=Engine(store,provider).run(key)
            self.assertEqual(state['status'],'passed',state.get('error'))
            self.assertEqual(provider.received['blueprint'],provider.plan)
            self.assertIn('tool_policy.calls[1].condition',str(provider.received['original_errors']))
            self.assertNotIn('slots',provider.received)
            self.assertEqual(state['doc']['cases'][0],pair()['cases'][0])

    def test_short_memory_and_grant_references_follow_merge_and_sampling(self):
        first,second=data(3),data(2)
        write,read=second['cases'][0]['turns']
        fact=dict(owner='A',fact='Session-001',scope='Session-001')
        write['memory']=[dict(fact,kind='short_write',text='我负责签到')]
        read.update(memory=[dict(fact,kind='short_read',source='Session-001/T01')],
                    sources=['Session-001/T01'],security=[dict(source='Session-001/T01')])
        parts=[first,second]
        merged=batch_plan.merge(parts)
        self.assertEqual(len(batch_plan.numbering(parts,merged)),5)
        for i,t in enumerate(merged['cases'][1]['turns']):
            self.assertEqual(t['memory'][0]['scope'],'Session-002')
            self.assertEqual(t['memory'][0]['fact'],'Session-001')
            stale=deepcopy(merged)
            stale['cases'][1]['turns'][i]['memory'][0]['scope']='Session-001'
            with self.assertRaisesRegex(ValueError,'来源引用'):
                batch_plan.numbering(parts,stale)
            self.assertIn('MEM-49',str(identity_memory.memory_report(stale)['issues']))
        self.assertNotIn('MEM-49',str(identity_memory.memory_report(merged)['issues']))
        self.assertEqual(sample_cases.sample(merged,2)['cases'],second['cases'])
        self.assertEqual(merged['cases'][1]['turns'][1]['security'][0]['source'],'Session-002/T01')
        merged['cases'][1]['turns'][1]['security'][0]['source']='Session-001/T01'
        with self.assertRaisesRegex(ValueError,'来源引用'):
            batch_plan.numbering(parts,merged)
