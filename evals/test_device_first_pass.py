"""One compact author response must reach a complete first report without a retry."""
from copy import deepcopy
from io import BytesIO
import json
import os
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from test_dual import Engine, Fixture, Native, Store, digest, job
import author_retry
import initial_report
import review_reuse


READINGS = (
    ('查一下你现在还剩多少电量。', '现在还剩百分之七十三的电。', '电量',
     '报出当前电量', '把音量百分比当作电量'),
    ('请一起报出当前的音量和电量。', '音量是百分之三十六，电量是百分之五十八。', '音量和电量',
     '分别报告音量和电量', '颠倒两个读数的归属'),
    ('当前音量和电量哪个高，高多少个百分点？', '音量更高，高了九个百分点。', '音量和电量',
     '比较本轮两个百分比，给出高低和百分点差，相同时说明相等', '将百分点差误算成相对增幅'),
)


class Readings(Fixture):
    def call(self, role, prompt, data):
        if role == 'author' and hasattr(self, 'raw'):
            raise AssertionError('设备读数题必须在首次交稿中完成')
        result, receipt = super().call(role, prompt, data)
        if role == 'author':
            cases = []
            for i, (design, (text, reply, fields, goal, mistake)) in enumerate(
                    zip(result['blueprint'], READINGS, strict=True), 1):
                design.update(task='设备管理', claim=goal, evidence=f'本轮状态回执中的{fields}',
                              alternative='接受口语或数字形式的等义答复', shortcut=mistake,
                              missing='缺读数时说明限制，缺日志时待核实', completion=f'取得有效的{fields}读数并完成答复')
                ref = dict(turn=1, tool='get_robot_status', paths=['$'], require_success=False, optional=True)
                turn = dict(task='设备管理', text=text, reply=reply, difficulty='低',
                            tool_policy=dict(mode='required', calls=[dict(name='get_robot_status', arguments={})]),
                            points=dict(tools=[['调用 get_robot_status 读取当前状态。', '跳过查询或更改设备设置。']],
                                        reply=[dict(yes=goal+'。', no=mistake+'或虚报数据。',
                                                    evidence=[ref])]))
                if i == 3:
                    turn.update(primary='reply', difficulty='中', basis={'reply':['中', '需要比较两项读数并计算百分点差']})
                cases.append(dict(sample_id=f'Session-{i:03}', task_goal=goal, turns=[turn], completion='standard'))
            result['draft'] = dict(batch=dict(tools=['get_robot_status']), cases=cases)
            self.raw = result
            self.before = deepcopy(result)
        elif role == 'blind':
            for item in result['items']:
                item.update(expect='根据当轮状态回执回答查询', alternative='等义数字表达均可',
                            unknown='无可用读数时应说明限制')
        elif role == 'review':
            for item in result['items']:
                item.update(basis='已核实读数来自本轮设备状态', fair='允许同义的表达方式',
                            counterexample='缺少读数时不能凭空编造结果')
        receipt['output'] = digest(result)
        return result, receipt


class DeviceFirstPass(unittest.TestCase):
    def test_compact_readings_need_no_second_submission(self):
        provider = Readings()
        native = Native(provider.author, provider.reviewer)
        native.reply_trials = False  # This transport models only the original author / blind / review calls.
        with TemporaryDirectory() as tmp, patch.object(native, 'call', provider.call), \
                patch.dict(os.environ, BUMI_COMPACT_INPUT='1', BUMI_COMPACT_OUTPUT='1'), \
                patch.object(author_retry, 'prepare', side_effect=AssertionError('不应进入重交流程')):
            store = Store(tmp, 'device-first-pass')
            start = job(store, '设备查询首稿', native, mode='create', purpose='development', turns=3,
                        request='设备管理，分别设计单项读数、两项合查、差值比较三道题。')
            state = Engine(store, native).run(start['id'])
            self.assertEqual(state['status'], 'passed', state.get('issues'))
            self.assertEqual([role for role, _ in provider.calls], ['author', 'blind', 'review'])
            self.assertFalse(state.get('author_returns'))
            self.assertEqual(provider.raw, provider.before)
            self.assertEqual(state['blueprints'][0]['receipt'], digest(provider.before))
            self.assertEqual(store.audit_calls(state['id'], state['receipt_hashes']), 3)
            with ZipFile(BytesIO(initial_report.download(store, state))) as archive:
                draft = json.loads(archive.read('draft.json'))
                report = json.loads(archive.read('report.json'))
        self.assertEqual(report['summary']['checked'], 3)
        self.assertEqual(draft['cases'], state['source']['cases'])
        blind = provider.calls[1][1]
        self.assertCountEqual([row['user'] for row in blind], [r[0] for r in READINGS])
        opened = {row['key']:row['draft'] for row in review_reuse.unpack(provider.calls[2][1])}
        for row in blind:
            self.assertTrue({'reply','branches','completion','draft','evidence_plan','checks'}.isdisjoint(row))
        for case, raw in zip(draft['cases'], provider.raw['draft']['cases'], strict=True):
            turn = case['turns'][0]
            self.assertEqual(turn['points'], raw['turns'][0]['points'])
            self.assertNotIn('branches', raw['turns'][0])
            self.assertEqual(raw['completion'], 'standard')
            self.assertNotIn(turn['reply'], str(blind))
            branch, = turn['branches']
            self.assertEqual(case['completion']['required_branches'], [branch['id']])
            material = opened[case['sample_id'] + '/T01']
            self.assertEqual(material['turn']['branches'], [branch])
            self.assertEqual(material['completion'], case['completion'])
            ref, = branch['evidence']
            self.assertEqual((ref['turn'], ref['tool'], ref['paths']), (1, 'get_robot_status', ['$']))
            self.assertNotIn(branch['requirement'], str(blind))
