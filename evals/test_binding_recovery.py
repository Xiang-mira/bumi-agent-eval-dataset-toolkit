"""Bounded receipt recovery. No model output is repaired by position."""
import tempfile
import unittest
from unittest.mock import patch

from test_dual import ROOT, Engine, Fixture, Store, Unavailable, digest, job, read_json, snapshot
from test_review_queue import different, merge
import contracts
import qa_contract as qa


class Fault(Fixture):
    def __init__(self, role, error, count=1):
        super().__init__()
        self.role, self.error, self.count = role, error, count
        self.prompts = []

    def call(self, role, prompt, data):
        out, receipt = super().call(role, prompt, data)
        if role != self.role:
            return out, receipt
        self.prompts.append(prompt)
        rows = out['items']
        if len(self.prompts) > self.count:
            rows.reverse()
        elif self.error == 'timing':
            next(iter(rows[0]['requirements'].values()))[0].update(kind='action', timing='later')
        elif self.error == 'omit':
            rows.pop()
        elif self.error == 'foreign':
            rows[-1]['ref'] = 'wrong-batch'
        elif self.error == 'missing':
            del rows[-1]['ref']
        elif self.error == 'duplicate':
            rows[-1]['ref'] = rows[0]['ref']
        elif self.error == 'stamp':
            rows[-1]['stamp'] = 'wrong-stamp'
        elif self.error == 'receipt':
            receipt['input'] = 'wrong-input'
        receipt['output'] = digest(out)
        return out, receipt


class BindingRecovery(unittest.TestCase):
    def begin(self, provider):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = Store(tmp.name, 'retry')
        doc = read_json(ROOT/'assets/reminder-draft.json')
        self.k = job(self.store, '逐题绑定', provider, merge([doc, different(doc)]))['id']
        return Engine(self.store, provider)

    def test_only_failed_submission_is_retried_and_order_is_irrelevant(self):
        for role, error in [('author', e) for e in ('missing','foreign','duplicate','stamp','omit')] + [
                ('blind','timing'), ('blind','foreign'), ('review','missing')]:
            with self.subTest(role=role, error=error):
                p = Fault(role, error)
                engine = self.begin(p)
                end = engine.run(self.k)
                self.assertEqual(end['status'], 'passed')
                attempts = [rows for r,rows in p.calls if r==role]
                self.assertEqual(len(attempts), 2)
                self.assertEqual(attempts[0], attempts[1])
                hint = qa.REFERENCE_RETRY if role=='review' else contracts.BIND_RETRY
                self.assertIn(hint,p.prompts[1])
                if role=='blind':
                    self.assertIn(qa.BLIND_RETRY,p.prompts[1])
                    self.assertNotIn('Session-',p.prompts[1])
                self.assertEqual(self.store.audit_calls(self.k,end['receipt_hashes']),3)
                self.assertTrue(snapshot(self.store,self.k)['exportable'])

    def test_failure_twice_blocks_publication_and_never_registers_bad_answers(self):
        for role in ('author','blind','review'):
            with self.subTest(role=role):
                p = Fault(role,'foreign',2)
                engine = self.begin(p)
                with self.assertRaisesRegex(qa.InvalidReference, 'ref 不属于本次输入'):
                    engine.run(self.k)
                self.assertEqual(len(p.prompts),2)
                self.assertFalse(any(r['role']==role for r in self.store.receipts(self.k)))
                self.assertEqual(self.store.get(self.k)['status'],'paused')
                self.assertFalse(snapshot(self.store,self.k)['exportable'])

    def test_failed_receipt_verification_is_never_a_model_retry(self):
        p = Fault('author','receipt')
        with self.assertRaises(Unavailable):
            self.begin(p).run(self.k)
        self.assertEqual(len(p.prompts),1)
        self.assertFalse(self.store.receipts(self.k))

    def test_crash_before_design_checkpoint_recovers_accepted_retry(self):
        p = Fault('author','missing')
        engine = self.begin(p)
        with patch.object(engine,'checkpoint',side_effect=OSError('interrupted')):
            with self.assertRaises(OSError):
                engine.run(self.k)
        self.assertEqual(len(p.prompts),2)
        self.assertEqual(len(self.store.receipts(self.k)),1)
        end = Engine(self.store,p).run(self.k)
        self.assertEqual(end['status'],'passed')
        self.assertEqual(len(p.prompts),2)
        self.assertEqual(self.store.audit_calls(self.k,end['receipt_hashes']),3)

    def test_empty_arguments_follow_matched_same_tool_semantics(self):
        from dataset_io import REV, LEGACY_REV
        tool = 'get_reminders'
        turn = dict(tool_policy=dict(calls=[dict(name=tool,arguments={})]))
        def rule(revision=REV):
            return qa.contract(dict(revision=revision),{},turn)['rules'].get(tool,'')
        self.assertIn('只接受空对象',rule())
        turn['tool_semantics'] = [dict(tool='get_robot_status')]
        self.assertIn('只接受空对象',rule())
        turn['tool_semantics'] = [dict(tool=tool,fields=['reminder_id'],optional_fields=['reminder_id'])]
        self.assertIn('不强制实参为空',rule(REV[:7]))
        self.assertIn('optional_fields',rule())
        self.assertNotIn('arguments={}',rule(LEGACY_REV))
        self.assertEqual(rule('unknown'),'')
        turn['tool_policy']['calls'][0]['arguments']={'reminder_id':'R7'}
        self.assertNotIn('arguments={}',rule())

    def test_blind_timing_hint_and_validator_share_the_boundary(self):
        row = dict(ref='abc',clauses=qa.clauses('稍后我举手，再停下，现在只报数'))
        self.assertIn('"abc":["C1","C2"]',qa.blind_retry([row]))
        req = {k:[dict(kind='condition',goal='举手后才停止报数')] for k in row['clauses']}
        req['C2'][0]['timing']='later'
        self.assertEqual(qa.targets(row,dict(requirements=req))['C2.1']['timing'],'later')
        req['C3'][0]['timing']='later'
        with self.assertRaises(qa.InvalidReference):
            qa.targets(row,dict(requirements=req))
