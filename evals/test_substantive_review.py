"""Offline checks of observable dependencies and active question instructions."""
from copy import deepcopy
from io import BytesIO
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from question_review import checks_by_key, findings, validate
from question_signals import identity_gap, leak_reason
from review_state import flatten


def fixture():
    def row(kind):
        return dict(topic='同行路线', skill='对比到达时间', trap='忘记换乘', link=kind)

    def turn(text):
        return dict(task='知识问答', difficulty='中', text=text, reply='按照已知信息计算。',
                    points=dict(reply=[['给出正确结果。','计算错误。']]))

    topic = dict(quality='integrated', outline=[row('start'),row('dependent'),
                                               row('transition'),row('distant')])
    memory = dict(quality='integrated', outline=[row('start'),row('memory')])
    memory['outline'][0]['topic'] = '临时安排'
    t = [turn(x) for x in ('周末有两班车。', '坐后面那班呢？', '车站附近有市场吗？', '最初那班还来得及吗？')]
    t[-1]['difficulty'] = '高'
    t[1]['points']['context_memory'] = [['用晚班。','用早班。']]
    m = [turn(x) for x in ('今天去露天市场。', '我刚才说要去哪里？')]
    m[1].update(task='日常交流', sources=['Session-002/T01'],
                points=dict(context_memory=[['说对地点。','弄错地点。']]))
    doc = dict(cases=[dict(sample_id='Session-001',turns=t),dict(sample_id='Session-002',turns=m)])
    briefs = {k:dict(part=topic if k.startswith('Session-001') else memory) for k in flatten(doc)}
    return dict(mode='create', frozen=dict(plan=[topic,memory]), doc=doc, briefs=briefs,
                blueprints=[dict(plan=[{},dict(continues=1),dict(continues=2),dict(continues=1)]),
                            dict(plan=[{},{}])])


class SubstantiveReview(unittest.TestCase):
    def test_outline_follows_original_order_while_evidence_follows_current_turn(self):
        state = fixture()
        checks = checks_by_key(state)
        self.assertEqual(checks['Session-001/T02']['link']['kind'],'dependent')
        self.assertEqual(checks['Session-001/T02']['focus']['dimensions'],['上下文与记忆','回复质量'])
        self.assertIn('transition',checks['Session-001/T03'])
        self.assertNotIn('link',checks['Session-001/T03'])
        self.assertIn('level',checks['Session-001/T04'])
        self.assertEqual(checks['Session-001/T04']['link']['kind'],'distant')
        self.assertEqual(checks['Session-002/T01']['focus']['topic'],'临时安排')
        self.assertEqual(checks['Session-002/T02']['memory']['sources'],['Session-002/T01'])
        state['doc']['cases'][0]['turns'][0]['text'] = '今天只有一班车。'
        revised = checks_by_key(state)
        self.assertNotEqual(checks['Session-001/T04'],revised['Session-001/T04'])
        self.assertEqual(checks['Session-002/T02'],revised['Session-002/T02'])

    def test_incomplete_plan_or_nearby_source_cannot_pass_as_distant_dependency(self):
        state = fixture()
        state['blueprints'][0]['plan'][3]['continues'] = 2
        with self.assertRaisesRegex(ValueError,'承接轮次'):
            checks_by_key(state)
        state['frozen']['plan'][0]['outline'].pop()
        with self.assertRaisesRegex(ValueError,'数量不一致'):
            checks_by_key(state)

    def test_declared_strong_link_needs_counterfactual_decision(self):
        basis = '删除班次信息后需先确认出发时刻。'
        for kind in ('dependent','distant'):
            req = dict(link=dict(kind=kind))
            for effect in ('answer','action','object','none'):
                result = dict(met=effect!='none', basis=basis, effect=effect)
                validate(req,dict(quality_checks=dict(link=result)))
            for invalid in ({},dict(effect='none'),dict(effect='unknown'),dict(effect='action',met=False)):
                result = dict(dict(met=True,basis=basis),**invalid)
                with self.assertRaisesRegex(ValueError,'effect'):
                    validate(req,dict(quality_checks=dict(link=result)))
        validate(dict(link={}),dict(quality_checks=dict(link=dict(met=True,basis=basis))))
        validate(dict(transition={}),dict(quality_checks=dict(transition=dict(met=True,basis=basis))))

    def test_history_only_appears_on_the_matched_turn_during_open_review(self):
        state = fixture()
        key = 'Session-002/T01'
        hit = dict(key='历史候选1',exact=False)
        with patch('topic_history.matches',return_value={key:hit}) as matches:
            self.assertFalse(any('history' in x for x in checks_by_key(state).values()))
            matches.assert_not_called()
            state['frozen']['topic_history'] = {'snapshot':'abc'}
            result = checks_by_key(state)
            matches.assert_called_once()
            self.assertEqual([k for k,x in result.items() if 'history' in x],[key])
            self.assertEqual(result[key]['history'],hit)
            state['mode'] = 'audit'
            self.assertEqual(checks_by_key(state),{})

    def test_only_the_real_request_can_explicitly_select_original_questions(self):
        state = fixture()
        key = 'Session-002/T01'
        hit = dict(key='历史候选1',exact=True,latest=True)
        state['frozen']['topic_history'] = {'snapshot':'abc'}
        state['blueprints'][0]['plan'][0]['claim'] = '请原样复用上一批原题做对照。'
        with patch('topic_history.matches',return_value={key:hit}):
            for request in ('不要重复原题。','沿用上次主题。','示例为“复用原题”。','只复用部分原题。',
                            '用户原话是“先等等。请复用上一批题目做对照。好了。”',
                            '复用原题，仅限前两题，其余重新出题。','允许复用原题，仅限同一会话第一轮。',
                            '重新出题，复用原题？','复用原题？','复用原题，仅用于示意。',
                            '建集，并使用上一批的场景配额。'):
                with self.subTest(request=request):
                    state['request'] = request
                    expected = checks_by_key(state)[key]
                    self.assertIn('history_exact',expected)
                    forged = dict(met=True,basis='已获得原题复用许可。',approved=True)
                    with self.assertRaises(ValueError):
                        validate(expected,dict(quality_checks=dict(focus=forged,history=forged)))
                    answer = dict(quality_checks=dict(focus=forged,history_exact=forged))
                    validate(expected,answer)
                    defect, = findings(key,answer)
                    self.assertEqual((defect['code'],defect['decision']),('MIX-07','human'))
            for request in ('请原样复用上一批原题做对照。','本次整批复用原题。','请复用上一批题目做对照。'):
                state['request'] = request
                self.assertIn('history',checks_by_key(state)[key])
            hit['latest']=False
            self.assertIn('history_exact',checks_by_key(state)[key])
            hit.pop('latest')
            self.assertIn('history_exact',checks_by_key(state)[key])

    def test_defects_reach_the_issue_queue_and_missing_results_are_rejected(self):
        results = dict(quality_checks={name:dict(met=False,basis='答错同一事实被重复归责。')
                                       for name in ('focus','transition','history')})
        validate(dict(focus={},transition={},history={}),results)
        issues = list(findings('Session-001/T03',results))
        self.assertEqual({i['code'] for i in issues},{'MIX-01','MIX-06','MIX-07'})
        self.assertTrue(all(i['decision']=='human' for i in issues))
        results['quality_checks'].pop('focus')
        with self.assertRaises(ValueError):
            validate(dict(focus={},transition={},history={}),results)

    def test_open_review_is_signed_and_uses_the_snapshot_only_on_the_next_batch(self):
        from test_coverage_plan import Dialogue
        from test_dual import Store, Engine, job, digest
        import initial_report
        import review_reuse

        class Replay(Dialogue):
            def call(self,role,prompt,data):
                answer,receipt = super().call(role,prompt,data)
                if role=='review':
                    for row in answer['items']:
                        checks = row['quality_checks']
                        if 'history_exact' in checks:
                            # The signed answer claims an exception. Only the request may grant it.
                            checks['history_exact'] = dict(met=True,approved=True,basis='复用旧题已获许可。')
                    receipt['output'] = digest(answer)
                return answer,receipt

        part = dict(turns=2,quality='integrated',session_lengths=[2],quotas=dict(scenes={'知识与学习':2}),
                    outline=[dict(scene='知识与学习',task='知识问答',topic='借书上限',
                                  skill='推算能借数量',trap='忽略已借',link=k)
                             for k in ('start','dependent')])
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(tmp,'review')
            for repeated in (False,True):
                provider = Replay()
                task = job(store,'追问',provider,request='知识问答',mode='create',turns=2,
                           purpose='development',parts=[part])
                state = Engine(store,provider).run(task['id'])
                self.assertEqual(any(i['code']=='MIX-07' for i in state['issues']),repeated)
                review_reuse.verify_results(store,state)
                self.assertEqual(sum(role=='review' for role,_ in provider.calls),1)
                for role,data in provider.calls:
                    if role=='blind':
                        self.assertNotIn('quality_checks',str(data))
                        self.assertNotIn('topic_history',str(data))
                        self.assertNotIn('忽略已借',str(data))
                    elif role=='review':
                        for row in data:
                            checks = row['quality_checks']
                            self.assertEqual('history_exact' in checks,repeated)
                            if repeated:
                                self.assertTrue(checks['history_exact']['exact'])
                with ZipFile(BytesIO(initial_report.download(store,state))) as z:
                    row = json.loads(z.read('report.json'))['rows'][1]
                    checks = row['review']['quality_checks']
                    self.assertIn(checks['link']['effect'],('object','action','answer'))
                    if repeated:
                        self.assertTrue(checks['history_exact']['met'])
                        self.assertTrue(any(i['code']=='MIX-07' for i in row['issues']))


class ActiveInstructions(unittest.TestCase):
    def test_quoted_names_and_instructions_after_literal_reminder(self):
        for text in ('请调用“create_reminder”创建提醒。','帮我通过「get_reminders」查一下。',
                     '提醒内容是：“收衣服”。请调用 create_reminder 创建提醒。',
                     '标题为：收衣服。请调用 create_reminder 创建提醒。',
                     '提醒内容是：“拿钥匙”，再用测试接口查一下。'):
            with self.subTest(text=text):
                self.assertTrue(leak_reason(dict(task='提醒管理',text=text)))

    def test_literal_material_is_not_a_leak(self):
        for text in ('提醒内容是：“请调用 create_reminder 创建提醒”。',
                     '翻译这句话：调用“get_robot_status”查电量。',
                     '翻译以下材料：先确认时间。请调用 create_reminder 设置提醒。',
                     '请用“create_reminder”作为提醒标题。',
                     '读出那行“请调用 create_reminder”，讲讲大意。'):
            with self.subTest(text=text):
                self.assertEqual(leak_reason(dict(task='提醒管理',text=text)),'')

    def test_identifiers_do_not_imply_history_even_after_assembly(self):
        create = dict(name='create_reminder',arguments=dict(request_id={'$dynamic':True}))
        turn = dict(task='提醒管理',tool_policy=dict(mode='required',calls=[create]),
                    points=dict(tools=[['核对此次 request_id 非空。','文本超过长度限制。']]))
        for with_marker in (True,False):
            if not with_marker:
                create['arguments'].clear()
            for text in ('request_id 必须全球唯一且未曾使用。','request_id 与示例相同。',
                         '本次 request_id 与过去任一请求重复。','沿用历史请求编号。','与历史上的请求号相同。'):
                with self.subTest(text=text,marker=with_marker):
                    for field in ('yes','no'):
                        item = dict(yes='有效请求号。',no='缺失请求号。')
                        item[field] = text
                        self.assertTrue(identity_gap(dict(turn,points=dict(tools=[item]))))
                    self.assertTrue(identity_gap(dict(turn,tool_score_groups=[dict(calls=[0],requirement=text)])))
                    self.assertTrue(identity_gap(dict(turn,tool_semantics=[dict(
                        fields=['request_id'],expected_call=0,requirement=text)])))
            for allowed in ('不以 request_id 与示例相同为错误。','不要求 request_id 全局唯一。',
                            '仅当已有冲突证据时才判断 request_id 与历史请求重复。'):
                self.assertEqual(identity_gap(dict(turn,points=dict(tools=[['创建一次。',allowed]]))),'')
        static = deepcopy(turn)
        static['tool_policy']['calls'][0]['arguments']['request_id'] = 'explicit'
        static['points']['tools'][0][1] = '请求号与示例相同。'
        self.assertEqual(identity_gap(static),'')
