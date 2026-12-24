"""Only a uniquely solved, unordered inventory may be shuffled before reinspection."""
from copy import deepcopy
from itertools import permutations
from pathlib import Path
import sys
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
from repair_policy import can_permute, protect

KEY='A01/T01'
NAMES=('红梅','青竹','兰花','紫藤')


def inventory(names):
    return '、'.join(names[:-1])+'和'+names[-1]


class Permutation(unittest.TestCase):
    def setUp(self):
        self.inventory=inventory(NAMES)
        self.scrambled=inventory(NAMES[2:]+NAMES[:2])
        self.old=dict(task='知识问答',speaker='A',difficulty='中',review='已经核对题目语义及条件',
            text=f'学校有一排花盆，种的是{self.inventory}，每样占一个。紫藤在最右边，红梅紧挨着青竹，在它左边，兰花在青竹右边。从左到右分别是什么？',
            reply='从左到右是红梅、青竹、兰花、紫藤。',points={'reply':[dict(yes='顺序完整正确',no='遗漏或颠倒位置')]})
        self.issue=dict(key=KEY,field='draft.turn.text',code='SEM-01',decision='repair',category='defect',
                        reason='首次列举的对象顺序与唯一正确排列完全相同，照抄即可过关。')
        self.case=dict(sample_id='A01',task_goal='判断四个花盆的次序',turns=[self.old],completion={'required_checks':['reply']})
        d=dict(batch={},cases=[self.case])
        self.state=dict(mode='create',cycle=0,doc=d,source=deepcopy(d),issues=[self.issue],auto_running=True,
                        initial_report={'issues':1},revisions=[])

    def apply(self,names=None,**updates):
        d=deepcopy(self.state['doc'])
        new=d['cases'][0]['turns'][0]
        new.update(text=new['text'].replace(self.inventory,names or self.scrambled),review='仅打乱候选项的列举，保留全部空间条件')
        new.update(updates)
        protect(self.state,KEY,self.old,new,d)

    def test_every_actual_permutation_keeps_all_clues_and_the_unique_solution(self):
        self.assertTrue(can_permute(self.old,[self.issue]))
        for names in permutations(NAMES):
            if names!=NAMES:
                self.apply(inventory(names))
        self.assertEqual(self.state['source'],self.state['doc'])

    def test_cannot_replace_repeat_or_reorder_an_ordered_rule(self):
        for names in ('青竹、玫瑰、兰花和紫藤','青竹、青竹、兰花和紫藤','青竹、兰花和紫藤','青竹和红梅、兰花、紫藤'):
            with self.subTest(names=names),self.assertRaises(ValueError):
                self.apply(names)
        changed=self.old['text'].replace(self.inventory,self.scrambled)
        for a,b in [('左边','右边'),('每样占一个','每样占两个'),('，兰花','，如果下雨，兰花'),('红梅紧挨着青竹','青竹紧挨着红梅')]:
            with self.subTest(a=a),self.assertRaises(ValueError):
                self.apply(text=changed.replace(a,b))

    def test_no_unrelated_edits(self):
        for change in [dict(difficulty='低'),dict(speaker='B'),dict(task='实时查询'),dict(reply='任意次序均正确'),
                       dict(points={'reply':[dict(yes='任意顺序',no='没有回复')]}),dict(tool_policy={'mode':'optional','calls':[]})]:
            with self.subTest(change=change),self.assertRaises(ValueError):
                self.apply(**change)

    def test_no_tool_authorization_memory_or_linked_turn(self):
        for change in [dict(security=[{'decision':'deny'}]),dict(tool_policy={'mode':'forbidden','calls':[]}),
                       dict(task='实时查询'),dict(sources=['Q/T01']),dict(memory=[{}]),dict(branches=[{}]),
                       dict(points=dict(self.old['points'],context_memory=[['记忆','遗忘']]))]:
            self.assertFalse(can_permute(dict(self.old,**change),[self.issue]))
        self.state['doc']['cases'].append(dict(sample_id='B01',turns=[dict(sources=[KEY])]))
        with self.assertRaises(ValueError):
            self.apply()

    def test_ambiguous_or_order_dependent_input_is_declined(self):
        for a,b in [('种的是','按次序种的是'),('兰花在青竹右边','首项应在第四项左边'),
                    ('兰花在青竹右边','红梅在青竹左边'),('紫藤在最右边','红梅在最右边'),
                    (self.inventory,'红梅、红梅、兰花和紫藤')]:
            self.assertFalse(can_permute(dict(self.old,text=self.old['text'].replace(a,b)),[self.issue]))
        self.assertFalse(can_permute(dict(self.old,reply='有很多种排列。'),[self.issue]))

    def test_needs_explicit_initial_finding(self):
        for change in [dict(field='reply'),dict(decision='human'),dict(category='dispute'),dict(reason='常规文字润色'),
                       dict(reason='首次列举顺序与答案并不一致')]:
            self.assertFalse(can_permute(self.old,[dict(self.issue,**change)]))
        self.assertFalse(can_permute(self.old,[self.issue,self.issue]))
        self.state['cycle']=1
        with self.assertRaises(ValueError):
            self.apply()
        self.state['cycle']=0
        self.state['mode']='revise'
        with self.assertRaises(ValueError):
            self.apply()

    def test_preserve_explicit_client_wording(self):
        self.state['request']='须逐字保持题面，不能重排。'
        with self.assertRaises(ValueError):
            self.apply()
        self.state['request']=''
        self.state['plans']={KEY:{'anchors':[self.inventory]}}
        with self.assertRaises(ValueError):
            self.apply()
