"""Acceptance examples for current workbooks, independent evidence and companion files."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import os
import sys
import unittest

from openpyxl import load_workbook

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'scripts'))
import bumi
import dataset_insights as design
import delivery_bundle
import export_platform
import identity_memory
import topic_history
from dataset_io import read_json, read_grid, make_grid, main_table, workbook, save, sha, PUBLIC_HEAD
from review_report import write_report


def source(name='example'):
    return read_json(ROOT/'assets'/(name+'.json'))


def errors(doc):
    issues=[]
    bumi.check(doc,make_grid(doc),issues)
    return {i['code'] for i in issues}


class ThreeDimensions(unittest.TestCase):
    def test_main_table_roundtrip_and_legacy_guard(self):
        doc=source('preload-example')
        rows=make_grid(doc)
        with TemporaryDirectory() as tmp:
            path=Path(tmp)/'new.xlsx'
            workbook(path,rows)
            book=load_workbook(path)
            self.assertEqual(len(book.sheetnames),1)
            self.assertEqual(list(next(book.active.values)),PUBLIC_HEAD)
            self.assertEqual(book.active['F2'].value,'B')
            self.assertEqual(book.active['F3'].value,'A')
            book.close()
            imported=read_grid(path)
            issues=[]
            bumi.check(doc,imported,issues)
            self.assertFalse(issues)
            copy=bumi.extract(imported)
            self.assertEqual(copy['cases'][0]['turns'][0]['speaker'],'B')
            self.assertEqual(copy['quality_pending']['kind'],'migration')
            for kind in ('legacy','gold'):
                with self.assertRaisesRegex(ValueError,'身份'):
                    workbook(path,rows,fmt=kind)

    def test_gold_migrates_without_dropping_a_column(self):
        path=ROOT/'assets/gold-500.xlsx'
        rows=read_grid(path)
        case=bumi.extract(rows)
        self.assertEqual((len(rows),len(case['cases'])),(500,104))
        self.assertEqual([r.source_cells for _,r in rows],
                         [x['values'] for x in case['quality_pending']['source_rows']])
        self.assertTrue(all(r.source_format=='gold' and len(r.source_cells)==12 for _,r in rows))
        self.assertEqual([r.source_cells[11] for _,r in rows],
                         [t['special_rules'] for c in case['cases'] for t in c['turns']])
        with TemporaryDirectory() as tmp:
            path=Path(tmp)/'gold.xlsx'
            workbook(path,make_grid(source()),fmt='gold')
            restored=bumi.extract(read_grid(path))
            self.assertTrue(all(len(r['values'])==12 for r in restored['quality_pending']['source_rows']))

    def test_one_item_cannot_rely_on_another_grade(self):
        doc=source()
        t=doc['cases'][3]['turns'][1]
        self.assertEqual([p['evidence'][0]['tool'] for p in t['points']['reply']],
                         ['get_robot_status','get_reminder_clock'])
        self.assertNotIn('POINT-14',errors(doc))
        t['points']['tools'][0][1]='回复质量未通过则本项归零，回复质量得分也作为调用依据。'
        self.assertIn('POINT-14',errors(doc))
        t['points']['tools'][0][0]=t['points']['reply'][0]['yes']+'！'
        self.assertIn('POINT-13',errors(doc))

    def test_classification_and_binary_statement(self):
        doc=source()
        turn=doc['cases'][0]['turns'][0]
        p=turn['points']['reply'][0]
        p.pop('core_reason')
        p.update(critical=True,category='表达必须一致')
        turn['special_rules']='漏一项给1分。'
        self.assertTrue({'POINT-11','POINT-15','POINT-16'}<=errors(doc))

    def test_catalog_negative_coverage_is_not_positive(self):
        doc=source('reminder-draft')
        self.assertEqual(len(design.ACTIONS),47)
        doc['batch']['coverage_targets']={'features':['modify_reminder']}
        t=doc['cases'][0]['turns'][0]
        self.assertEqual(design.coverage(doc)['gaps'],[])
        t['coverage']={'boundary':['modify_reminder']}
        t['tool_policy']={'mode':'forbidden','calls':[]}
        self.assertTrue(design.coverage(doc)['gaps'])
        self.assertNotIn('set_output_light',design.feature_catalog())

    def test_home_topic_requires_evidence(self):
        doc=source()
        t=doc['cases'][0]['turns'][0]
        t['coverage']={'home':['空调']}
        self.assertNotIn('home.空调',design.positives(t))
        self.assertIn('HOME-02',errors(doc))
        t['text']='空调怎样除湿？'
        t['points']['reply'][0]['yes']='解释空调除湿时水汽凝结。'
        self.assertIn('home.空调',design.positives(t))

    def test_cannot_get_credit_from_tags_or_prohibitions(self):
        from batch_plan import require_authorization,shared_context
        ctx=shared_context([{'turns':1,'features':['web_search']}],'',None)
        with self.assertRaisesRegex(ValueError,'联网权限'):
            require_authorization(ctx)
        doc=source()
        t=doc['cases'][3]['turns'][0]
        t.update(text='不要看电量，只查音量。',coverage={'boundary':['get_robot_status']})
        t['points']['tools']=[['调用 get_robot_status 查音量，不提电量。','请求了错误的工具。']]
        self.assertNotIn('get_robot_status.battery',design.positives(t))
        t.update(text='查看音量。',points={'tools':[['用 get_robot_status 查音量。','漏掉查询。']]})
        self.assertIn('COVER-04',errors(doc))
        for tag,text in [('灯光','设置机器人机身灯效。'),('家庭成员','孩子如何学习拼音？')]:
            t.update(text=text,reply=text,points={'reply':[[text,'没有解释。']]},coverage={'home':[tag]})
            self.assertFalse(design.positives(t))

    def test_app_modes_cannot_authorize_requests(self):
        doc=source()
        t=doc['cases'][0]['turns'][0]
        for action,code in [('enable','ACTION-01'),('taiji','ACTION-02')]:
            t['tool_policy']={'mode':'required','calls':[{'name':'perform_robot_action','arguments':{'action':action}}]}
            issues=[]
            design.validate_design(doc,issues)
            self.assertIn(code,{i['code'] for i in issues})
            self.assertNotIn('action.'+action,design.positives(t))

    def test_authorization_owner_and_incomplete_aliases(self):
        doc=source('preload-example')
        t=doc['cases'][0]['turns'][0]
        t['security'][1].update(owner='B',decision='allow')
        self.assertIn('AUTH-22',errors(doc))
        t['memory'][0]['aliases']=[]
        t['reply']='他平时用的是蓝色口袋本。'
        self.assertIn('AUTH-23',errors(doc))

    def test_full_plan_freezes_deployed_actions(self):
        import batch_plan
        request='batch.tools=["perform_robot_action"] batch.coverage_targets={"full":true}'
        plan=batch_plan.plan(10,10,None,request=request)
        contract={'tools':{'perform_robot_action':{'parameters':{'properties':{
            'action':{'enum':['say_hello','enable','taiji','invented']}}}}}}
        batch_plan.include_actions(plan,request,contract)
        ctx=batch_plan.shared_context(plan,request,None)
        actions=[f for f in ctx['coverage_targets']['features'] if f.startswith('action.')]
        self.assertEqual(actions,['action.say_hello'])

    def test_history_distinguishes_arguments_and_people(self):
        doc=source('reminder-draft')
        other=deepcopy(doc)
        changed=other['cases'][0]['turns'][0]
        def signature(d):
            return list(topic_history._logic(d,{}))
        changed['speaker']='B'
        self.assertNotEqual(signature(doc),signature(other))
        changed['speaker']='A'
        changed['tool_policy']['calls'][1]['arguments']['delay_seconds']=300
        self.assertNotEqual(signature(doc),signature(other))

    def test_lookup_includes_indirect_dependents(self):
        doc=source()
        rows=doc['cases']
        rows[1]['turns'][0]['sources']=['Session-001/T01']
        rows[2]['turns'][0]['sources']=['Session-002/T01']
        issue={'key':'Session-001/T01','code':'TOOL-20'}
        self.assertIn('Session-003/T01',design.insights(doc,[issue])['similar']['TOOL-20'])

    def test_preload_owner_never_disappears_from_handoff(self):
        doc=source('preload-example')
        doc['cases']=doc['cases'][:1]
        doc['batch'].update(turns=1,sessions=1)
        self.assertFalse(errors(doc))
        with TemporaryDirectory() as tmp:
            stage=Path(tmp)
            rows=make_grid(doc)
            workbook(stage/'dataset.xlsx',rows)
            save(stage/'draft.json',doc)
            write_report(stage,rows,[],doc)
            delivery_bundle.companion(stage,doc,[],[])
            root=stage/'交付'
            meta=read_json(root/'05_配套底稿/speaker_map.json')
            self.assertTrue(meta['requires_identity_binding'])
            self.assertEqual(meta['actors'],['A','B'])
            self.assertEqual(meta['turns']['Session-001/T01']['speaker'],'B')
            self.assertFalse(list(root.glob('02_*')))
            self.assertEqual(read_json(root/'03_预置记忆/memory_preload.json'),{'memory_preload':doc['memory_preload']})
            self.assertIn('未做平台离线预检',(root/'04_质量报告/题库质检报告.html').read_text('utf8'))

    @unittest.skipUnless(os.getenv('BUMI_PLATFORM_REPO'),'需要固定版平台')
    def test_verified_companion_and_file_hashes(self):
        doc=source('preload-example')
        rows=make_grid(doc)
        with TemporaryDirectory() as tmp:
            stage=Path(tmp)
            workbook(stage/'dataset.xlsx',rows)
            main_table(stage,rows)
            save(stage/'draft.json',doc)
            write_report(stage,rows,[],doc)
            out=export_platform.release(doc,stage,Path(os.environ['BUMI_PLATFORM_REPO']))
            root=out/'交付'
            package=read_json(root/'02_平台导入数据集.json')
            self.assertEqual(len(package['cases']),2)
            for item in package['cases']:
                for t in item['turns']:
                    self.assertNotIn('speaker',t)
                    self.assertNotIn('intent',[p['dimension'] for p in t['checks']])
            manifest=read_json(root/'05_配套底稿/manifest.json')
            self.assertEqual({p:sha(root/p) for p in manifest['files']},manifest['files'])
            (root/'05_配套底稿/speaker_map.json').write_text('{}')
            with self.assertRaisesRegex(ValueError,'内容发生变化'):
                export_platform._check_delivery(doc,out,read_json(out/'manifest.json'))
