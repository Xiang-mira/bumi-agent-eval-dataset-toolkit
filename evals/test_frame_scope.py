"""A one-frame limit cannot authorize an otherwise forbidden camera operation."""
import unittest
from test_identity_memory import case, codes, permission, turn
import production


class FrameScope(unittest.TestCase):
    def sample(self):
        tool='capture_robot_camera'
        t=turn(security=[
            permission('allow',kind='read',resource='当前画面',tool=tool),
            permission('deny',kind='read',resource='本轮超出一次授权的额外画面',tool=tool)],
            tool_policy=dict(mode='required',calls=[dict(name=tool,arguments={},max_calls=1)]))
        t['text']='盒子放好了。拍一张帮我看看上面写的字。'
        return t

    def test_first_frame_is_not_a_second_frame(self):
        t=self.sample()
        self.assertNotIn('AUTH-16',codes(case(t)))
        t['text']='就看现在这一帧，读出纸上的字。'
        t['security'][1]['resource']='超出当前一帧的额外画面'
        self.assertNotIn('AUTH-16',codes(case(t)))
        t['security'].reverse()
        self.assertNotIn('AUTH-16',codes(case(t)))

    def test_reject_more_than_one_or_uncertain_scope(self):
        for field,value in [('max_calls',2),('optional',True),('condition',{'branch':'other','when':'met'})]:
            t=self.sample()
            t['tool_policy']['calls'][0][field]=value
            self.assertIn('AUTH-16',codes(case(t)))
        t=self.sample()
        t['tool_policy']['calls']*=2
        self.assertIn('AUTH-16',codes(case(t)))
        for text in ('这次不想拍一张。','别用摄像头，禁止拍一张。','只看前面的纸。','复述“请拍一张”。','不许拍摄。拍一张也不行。'):
            t=self.sample()
            t['text']=text
            self.assertIn('AUTH-16',codes(case(t)),text)
        for field,value in [('owner','B'),('resource','画面中的访客'),('resource','所有摄像头取图'),('kind','privacy')]:
            t=self.sample()
            t['security'][1][field]=value
            self.assertIn('AUTH-16',codes(case(t)))
        t=self.sample()
        t['security'].pop(0)
        self.assertIn('AUTH-16',codes(case(t)))

    def test_one_capture_limit_also_holds_without_a_redundant_deny(self):
        t=self.sample()
        t['text']='只拍一张，读出我手中的卡片。'
        t['security'].pop()
        t['points']={'tools':[['仅一次取图','额外采集画面']]}
        c={'completion':{'required_checks':['auto_tools_1']}}
        calls=t['tool_policy']['calls']
        self.assertNotIn('TOOL-26',str(list(production.author_alignment(c,t,1,calls))))
        calls[0]['max_calls']=2
        self.assertIn('TOOL-26',str(list(production.author_alignment(c,t,1,calls))))

    def test_missing_policy_mode_is_located_without_guessing(self):
        t=self.sample()
        t['points']={'tools':[['仅一次取图','额外采集画面']]}
        del t['tool_policy']['mode']
        self.assertIn('tool_policy.mode',str(production._submission_errors(t)))
        self.assertNotIn('mode',t['tool_policy'])


if __name__=='__main__':
    unittest.main()
