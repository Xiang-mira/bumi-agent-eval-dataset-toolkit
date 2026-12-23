"""Row-to-receipt bindings, immutable originals and platform publication guards."""
from copy import deepcopy
from io import BytesIO
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from openpyxl import load_workbook

from test_dual import Engine, Fixture, Store, job, digest
from test_design_rebuild import Conflict
from test_review_queue import FIRST, SECOND
import contracts
import dual
import evidence
import initial_report
import review_queue


class ReviewHardening(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.store = Store(self.root, 'fixture')

    def create(self, size=2, provider=None):
        provider = provider or Fixture()
        key = job(self.store, '回执核对', provider, request='提醒改期并回查', mode='create',
                  parts=[dict(turns=1) for _ in range(size)], turns=size)['id']
        return Engine(self.store, provider).run(key)

    def test_identical_questions_cannot_exchange_blind_or_review_outputs(self):
        state = self.create()
        self.assertEqual(state['status'], 'reviewed')
        self.assertEqual([q['code'] for q in state['issues']], ['ROW-02'])
        self.assertTrue(dual.receipts_complete(self.store, state))
        views = dict(pair for group in evidence.blind_groups(state['doc']) for pair in group)
        self.assertEqual(views[FIRST], views[SECOND])
        for role in ('blind', 'review'):
            with self.subTest(role=role):
                damaged = deepcopy(state)
                if role == 'blind':
                    for a,b in ((FIRST,SECOND),(SECOND,FIRST)):
                        value = state['seals'][a]['value']
                        damaged['seals'][b].update(value=value,seal=digest([views[b],value]))
                else:
                    damaged['review'][FIRST], damaged['review'][SECOND] = state['review'][SECOND], state['review'][FIRST]
                damaged['checkedVersion'] = contracts.version(damaged)
                evidence.verify_seals(damaged)
                with self.assertRaisesRegex(ValueError, '回执'):
                    initial_report._inspect(self.store, damaged)
                self.assertFalse(dual.receipts_complete(self.store, damaged))

    def test_wrong_row_or_missing_proof_blocks_both_download_and_snapshot(self):
        state = self.create(1)
        self.assertTrue(dual.snapshot(self.store,state['id'])['exportable'])
        state['qa_proofs']['review'].pop(FIRST)
        state['checkedVersion'] = contracts.version(state)
        self.store.save(state,'模拟逐题核验记录缺失')
        self.assertFalse(dual.snapshot(self.store,state['id'])['exportable'])
        with self.assertRaisesRegex(ValueError, '凭据'):
            review_queue.download(self.store,state['id'],state['version'],'work',None)

    def test_rebuilt_claim_updates_only_approved_row_proofs(self):
        for accepted in (True,False):
            # Both decisions use the same claim and must start with no prior duplicate.
            self.store = Store(self.root, 'claim-'+str(accepted))
            provider = Conflict()
            provider.deny = not accepted
            state = self.create(1,provider)
            before = deepcopy(state['qa_proofs'])
            raw = initial_report.download(self.store,state)
            dual.request_revision(self.store,state['id'],state['version'],[FIRST])
            done = Engine(self.store,provider).run(state['id'])
            self.assertEqual(done['qa_proofs']['blind'],before['blind'])
            self.assertEqual(done['qa_proofs']['review'] != before['review'],accepted)
            self.assertEqual(done['qa_proofs']['review'][FIRST]['output'],digest(done['review'][FIRST]))
            self.assertTrue(dual.receipts_complete(self.store,done))
            self.assertEqual(dual.snapshot(self.store,state['id'])['exportable'],accepted)
            self.assertEqual(initial_report.download(self.store,done),raw)

    def test_frozen_design_cannot_move_to_a_different_group(self):
        state = self.create()
        state['blueprints'].reverse()
        state['plans'] = {k:g['plan'][0] for k,g in zip((FIRST,SECOND),state['blueprints'],strict=True)}
        state['checkedVersion'] = contracts.version(state)
        with self.assertRaisesRegex(ValueError, '考点'):
            initial_report._inspect(self.store,state)
        self.assertFalse(dual.receipts_complete(self.store,state))

    def test_formal_download_cannot_return_an_empty_archive(self):
        state = self.create(1)
        with self.assertRaisesRegex(ValueError, '平台副本'):
            review_queue.download(self.store,state['id'],state['version'],'formal',None)
        with patch.object(dual,'deliver',return_value='passed'), self.assertRaisesRegex(ValueError, '对账'):
            review_queue.download(self.store,state['id'],state['version'],'formal',self.root)

    def test_initial_workbook_carries_its_own_read_only_marker(self):
        state = self.create(1)
        with ZipFile(BytesIO(initial_report.download(self.store,state))) as package:
            book = load_workbook(BytesIO(package.read('dataset.xlsx')))
            try:
                self.assertEqual(book.properties.identifier,'bumi-initial-report-v1')
                self.assertTrue(book.active.protection.sheet)
            finally:
                book.close()
