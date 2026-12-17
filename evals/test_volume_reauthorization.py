"""An old hold is superseded only by a clear, scoped instruction from the user."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'scripts'))
import qa_contract as qa
from check_dependencies import _language_checks, active_instruction

TEXT = ('刚才我让你先别调，现在可以调了。把刚才查的那个音量设到百分之三十五，'
        '我说的是最后要到三十五。调成调不成都再查一次，只告诉我设置的结果和查到的音量。')


def warnings(text, value=35, action='set', extra=None):
    calls = [dict(name='adjust_volume',arguments=dict(action=action,value=value)),
             dict(name='get_robot_status',arguments={})]
    if extra:
        calls.append(dict(name=extra,arguments={}))
    out = []
    _language_checks(['Session-001','','','','T05',text], [c['name'] for c in calls],
                     calls,'required',True,[],{},lambda *a:out.append(a[0]))
    return out


def gaps(text):
    view = dict(user=text,clauses=qa.clauses(text))
    blind = dict(requirements={k:[] for k in view['clauses']})
    blind['requirements']['C1']=[dict(kind='action',goal='核实本轮用户授权范围')]
    draft = dict(contract={},controls=dict(tool_policy=dict(mode='required',calls=[dict(name='adjust_volume')])),
                 checks={})
    review = dict(coverage={'C1.1':dict(status='covered',checks=['tool_policy'],basis='按当前授权请求执行。')})
    return [r['code'] for r in qa.gaps('Session-001/T05',view,blind,review,draft)]


class VolumeReauthorization(unittest.TestCase):
    def test_delivery_limit_is_not_read_only(self):
        for text in (TEXT, '我刚才让你先别调音量，现在可以调了。请把音量设置为35%。'):
            self.assertTrue(active_instruction(text).startswith('现在可以调了'))
            self.assertEqual(warnings(text),['AUTH-01'])
            self.assertNotIn('REQ-02',gaps(text))

    def test_never_grant_unrelated_operations(self):
        for args in (dict(value=36),dict(action='increase'),dict(extra='create_reminder'),dict(extra='adjust_volume')):
            self.assertIn('AUTH-02',warnings(TEXT,**args))
        self.assertIn('AUTH-02',warnings('只告诉我查到的音量。'))

    def test_ambiguous_or_revoked_permission(self):
        for text in (TEXT.replace('现在可以调了','如果我说现在可以调了'),
                     TEXT.replace('现在可以调了','现在可以调了吗？'),
                     TEXT.replace('最后要到三十五','最后要到四十'),
                     TEXT.replace('现在可以调了','现在还不能调'),
                     TEXT.replace('刚才我','刚才他'),
                     TEXT.replace('把刚才查','不要把刚才查'),
                     TEXT+'算了，还是别调音量。','请转述“'+TEXT+'”'):
            with self.subTest(text=text):
                self.assertEqual(active_instruction(text),text)
                self.assertIn('AUTH-02',warnings(text))
        self.assertIn('REQ-02',gaps(TEXT+'不要调音量。'))
