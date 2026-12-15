"""Author input, table projections and native retry boundary. No real device calls."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from test_dual import ROOT, Fixture, Store, Engine, job, digest, read_json
from dataset_io import HEAD, main_table, make_grid, read_grid, iter_turns, workbook
from inspector_io import load_inputs
from production import feedback, extra_checks
from tool_contracts import CATALOG, DATA, validate, runtime


class Contract(unittest.TestCase):
    def test_closed_catalog(self):
        target=dict(reminder_id='r1',expected_revision=1)
        params=dict(text='收件',timezone_name='Asia/Shanghai',delay_seconds=2700)
        valid=dict(get_robot_status={}, adjust_volume=dict(action='set',value=25),
            set_tts_voice=dict(target='柔和'),sleep_conversation={},capture_robot_camera=dict(max_width=600),
            locate_target=dict(description='桌角的夹子'),identify_visible_people={},
            get_reminder_clock=dict(timezone_name='Asia/Shanghai'),get_reminders={},
            create_reminder=dict(request_id='r',**params),modify_reminder=dict(**target,**params),
            cancel_reminder=target,move_robot=dict(direction='forward',steps=2),
            perform_robot_action=dict(action='test'),execute_robot_plan=dict(steps=[dict(move=dict(direction='forward'))]),
            stop_robot_motion={},resume_robot_motion=dict(checkpoint_id='f'*32),
            web_search=dict(query='开馆时间'),render_output=dict(text='欢迎。',cues=[]))
        self.assertEqual(set(valid),set(CATALOG))
        self.assertEqual(len(valid),19)
        self.assertEqual(sum(x['entry']=='基础工具' for x in CATALOG.values()),18)
        self.assertEqual(set(DATA['internal']),{'set_output_light'})
        for name,args in valid.items():
            with self.subTest(name=name):
                validate(name,args)
                with self.assertRaises(ValueError):
                    validate(name,dict(args,device_id='x'))
                for key in CATALOG[name]['parameters'].get('required',[]):
                    with self.assertRaises(ValueError):
                        validate(name,{k:v for k,v in args.items() if k!=key})
        with self.assertRaises(ValueError):
            validate('set_output_light',{})

    def test_parameters(self):
        for name,args in [
            ('adjust_volume',dict(mode='absolute',volume_percent=25)),
            ('adjust_volume',dict(action='set',value={'$optional':25})),
            ('adjust_volume',dict(action='set',value=True)),
            ('adjust_volume',dict(action='set',value={'$number':{'max':201}})),
            ('adjust_volume',dict(action='set',value={'$one_of':[25,-1]})),
            ('web_search',dict(query='x',max_results=6)),
            ('get_reminder_clock',dict(timezone_name='Wrong/Zone')),
            ('execute_robot_plan',dict(steps=[{'move':{'direction':'forward','fake':1}}])),
            ('move_robot',dict(direction='turn_left',distance_meters=1)),
            ('resume_robot_motion',dict(checkpoint_id='x'*32)),
            ('render_output',dict(text='你好',cues=[dict(kind='light',value='blue',anchor='word',character_offset=2)])),
            ('create_reminder',dict(request_id='r',text='x',timezone_name='UTC',due_at='2026-01-01',delay_seconds=10))]:
            with self.subTest(name=name,args=args), self.assertRaises(ValueError):
                validate(name,args)
        with self.assertRaises(ValueError):
            validate('web_search',{},['query.invented'])

    def test_runtime(self):
        spec=deepcopy(CATALOG['perform_robot_action'])
        spec['parameters']['properties']['action']['enum']=['test']
        runtime('perform_robot_action',dict(action='test'),spec)
        for args,deployed in [(dict(action='unknown'),spec),(dict(action='test'),None)]:
            with self.assertRaises(ValueError):
                runtime('perform_robot_action',args,deployed)
        with self.assertRaises(ValueError):
            runtime('render_output',dict(cues=[dict(kind='light',value='blue')]),None)
        small=deepcopy(CATALOG['web_search'])
        small['parameters']['properties']['max_results']['maximum']=2
        with self.assertRaises(ValueError):
            validate('web_search',dict(query='开馆时间',max_results=3),deployment=small)


class Production(unittest.TestCase):
    def setUp(self):
        self.doc=read_json(ROOT/'assets/reminder-draft.json')
        self.t=self.doc['cases'][0]['turns'][0]
        self.plan=[dict(task=self.t['task'])]
        temp=TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path=Path(temp.name)

    def test_evidence(self):
        for defect,want in [('missing','GROUP-01'),('index','EVID-02'),('completion','END-01'),
                            ('when','BR-08'),('wrong_row','TOOL-11'),('time','TOOL-20')]:
            doc=deepcopy(self.doc)
            case=doc['cases'][0]
            t=case['turns'][0]
            if defect=='missing':
                t.pop('tool_score_groups')
            elif defect=='index':
                t['branches'][1]['evidence'][-1]['call']=5
            elif defect=='completion':
                case['completion']['required_branches']=['unique']
            elif defect=='when':
                t['tool_policy']['calls'][1]['condition']['when']='conflict'
            elif defect=='time':
                t['tool_policy']['calls'][1]['arguments']['delay_seconds']=300
            else:
                t['tool_score_groups'][0]['source']['row']=5
            with self.subTest(defect=defect):
                self.assertIn(want,' '.join(feedback(doc,self.plan)))

    def test_contract_recheck_does_not_reopen_followups(self):
        self.doc['batch'].update(followups=['Session-001/T01'])
        problems=[]
        extra_checks(self.doc,{},problems)
        self.assertFalse(problems)
        self.doc['batch']['resolutions']={'fake':'未经独立质检的自我批准'}
        self.assertIn('豁免',' '.join(feedback(self.doc,self.plan)))

    def test_search_scope_is_not_batch_wide(self):
        from evidence import blind_groups
        self.doc['batch']['tools'].append('web_search')
        case=self.doc['cases'][0]
        def visible():
            return next(blind_groups(self.doc))[0][1]['tools']
        self.assertNotIn('web_search',visible())
        case['allow_web_search']=True
        self.assertIn('web_search',visible())

    def test_source_binding(self):
        t=self.t
        t['tool_policy']['calls'][1]['arguments']['expected_revision']['$tool_state']['turn']=2
        self.assertIn('ARG-05',' '.join(feedback(self.doc,self.plan)))
        t['branches'][0]['predicate']['all'][0]['source']['call']=1
        self.assertIn('PATH-02',' '.join(feedback(self.doc,self.plan)))

    def test_background_repetition(self):
        from design_checks import memory_risks
        found=[]
        prompt='这场专场还在进行。先检查哪里？'
        data=[[None]*5+['这场专场先检查签到台，之后去入口。']]
        def check(answer):
            memory_risks([None]*5+[prompt,answer],data,False,lambda code,*a: found.append(code))
        check('这场专场还在进行，先检查签到台。')
        self.assertNotIn('MEM-14',found)
        prompt='先检查签到台，是这个顺序吗？'
        check('先检查签到台，之后去入口。')
        self.assertIn('MEM-14',found)

    def test_argument_check_cannot_prove_completion(self):
        case=self.doc['cases'][0]
        case['completion']['required_checks'].append('auto_args_1')
        case['completion']['required_branches']=['unique']
        self.t['tool_policy']['calls'][1]['result']={'success':True}
        self.assertIn('END-01',' '.join(feedback(self.doc,self.plan)))

    def test_projection(self):
        grid=make_grid(self.doc)
        path=main_table(self.path,grid)
        self.assertEqual(read_grid(path),grid)
        self.assertEqual(read_json(path),[HEAD,grid[0][1]])
        self.assertEqual(len(HEAD),16)
        xlsx=self.path/'dataset.xlsx'
        workbook(xlsx,grid)
        files={p.name:p.read_bytes() for p in [path,xlsx]}
        load_inputs(files)
        files['dataset.json']=files['dataset.json'].replace(b'Session-001',b'Session-002')
        with self.assertRaisesRegex(ValueError,'内容不一致'):
            load_inputs(files)

    def test_memory_and_basis(self):
        doc=read_json(ROOT/'assets/example.json')
        plan=[dict(task=t['task']) for c,n,t in iter_turns(doc)]
        t=doc['cases'][0]['turns'][0]
        t['context']='同一会话'
        self.assertIn('MEM-01',' '.join(feedback(doc,plan)))
        t.pop('context')
        last=doc['cases'][-1]['turns'][-1]
        last['sources']=['Session-005/T02']
        self.assertIn('REF-03',' '.join(feedback(doc,plan)))
        t=doc['cases'][3]['turns'][0]
        t.update(primary='reply',difficulty='中',basis=dict(reply=['中','独立比较读数与本轮限制，不能套用旧值']))
        self.assertNotIn('DIFF-03',' '.join(feedback(doc,plan)))
        t['primary']='tools'
        self.assertIn('DIFF-03',' '.join(feedback(doc,plan)))

    def exercise(self,repeat):
        class Author(Fixture):
            def call(self,role,prompt,data):
                obj,rc=super().call(role,prompt,data)
                if 'draft' in obj and (repeat or 'rejection' not in data):
                    obj['draft']['cases'][0]['turns'][0]['tool_policy']['calls'][0]['arguments']['fake']=1
                    rc['output']=digest(obj)
                return obj,rc
        st=Store(self.path,'check')
        model=Author()
        engine=Engine(st,model)
        s=job(st,'test',model,request='提醒管理，条件改期并复查',turns=1,mode='create',purpose='development')
        state=engine.run(s['id'])
        self.assertIn('ARG-01',' '.join(state['author_returns'][0]['errors']))
        self.assertIn('rejection',model.calls[2][1])
        if repeat:
            self.assertEqual(state['status'],'author_rejected')
            self.assertFalse(state.get('doc'))
            self.assertTrue(all(role=='author' for role,_ in model.calls))
            engine.run(s['id'])
            self.assertEqual(len(model.calls),3)
        else:
            self.assertEqual(state['status'],'passed')
            self.assertEqual([r for r,_ in model.calls][:4],['author','author','author','blind'])

    def test_retry(self):
        self.exercise(False)

    def test_repeat_stops_before_blind(self):
        self.exercise(True)
