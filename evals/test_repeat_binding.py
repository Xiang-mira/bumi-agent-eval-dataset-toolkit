"""Identical blind prompts must remain independent across parallel calls and a restart."""
import json
import os
import tempfile
import threading
import unittest
from unittest.mock import patch

from test_dual import Engine, Fixture, Native, ROOT, Store, Unavailable, job, read_json
from batch_plan import merge
from evidence import blind_groups


class RepeatBindingTests(unittest.TestCase):
    def test_identical_turns_keep_distinct_opaque_receipts_on_resume(self):
        overlap = threading.Barrier(3)

        class SameText(Fixture):
            def call(self, role, prompt, data):
                if role == 'blind':
                    # Make all three cache lookups happen before the first reply.
                    overlap.wait(timeout=10)
                return super().call(role, prompt, data)

        original = read_json(ROOT / 'assets/reminder-draft.json')
        doc = merge([original] * 3)
        provider = SameText()
        provider.crash = 'review'
        native = Native(provider.author, provider.reviewer)
        native.reply_trials = False  # Legacy, fixed-call transport fixture.
        with (tempfile.TemporaryDirectory() as tmp, patch.object(native, 'call', provider.call),
              patch.dict(os.environ, BUMI_WORKERS='3', BUMI_REVIEW_WORKERS='3')):
            store = Store(tmp, 'offline')
            key = job(store, '同文盲审', native, doc, mode='audit', purpose='development', limit=1)['id']
            with self.assertRaisesRegex(Unavailable, '合成中断'):
                Engine(store, native).run(key)
            paused = store.get(key)
            self.assertEqual(paused['status'], 'paused')
            self.assertEqual(len(paused['seals']), 3)
            receipts = [r for r in store.receipts(key) if r['role'] == 'blind']
            self.assertEqual(len(receipts), 3)
            for field in ('thread', 'input'):
                self.assertEqual(len({r[field] for r in receipts}), 3)

            overlap.abort()  # The restart must use the verified blind receipts.
            result = Engine(Store(tmp, 'offline'), native).run(key)
            self.assertEqual(result['status'], 'read_only')
            self.assertEqual(result['seals'], paused['seals'])
            self.assertEqual(len(result['review']), 3)
            self.assertEqual(store.audit_calls(key, result['receipt_hashes']), 6)

        rows = [data[0] for role, data in provider.calls if role == 'blind']
        self.assertEqual(len(rows), 3)
        self.assertNotIn('Session-', json.dumps(rows, ensure_ascii=False))
        for field in ('ref', 'stamp'):
            self.assertEqual(len({r[field] for r in rows}), 3)
        visible = next(blind_groups(doc, limit=1))[0][1]
        for row in rows:
            self.assertEqual({k: v for k, v in row.items() if k not in ('ref', 'stamp')}, visible)
