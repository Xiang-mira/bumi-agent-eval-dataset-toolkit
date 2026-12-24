"""Inspect native design submissions in memory without launching Codex."""
import json
import os
import tempfile
import unittest
from unittest.mock import patch

from test_native_timing import Process, stream, native
import contracts
import evidence


class DesignSchema(unittest.TestCase):
    def setUp(self):
        self.rows = contracts.bind([dict(key='A'), dict(key='B')], 'batch', 'author')
        self.prompt = evidence.DESIGN + contracts.BIND

    def submit(self, role, instructions, data, response):
        messages = stream()
        if role in ('author', 'repair'):
            messages[2]['result']['model'] = 'author'
        messages[-2]['params']['item']['text'] = json.dumps(response)
        process = Process(messages)
        with tempfile.TemporaryDirectory() as home, patch.dict(os.environ, CODEX_HOME=home), \
                patch.object(native.shutil, 'which', return_value='stub'), \
                patch.object(native.subprocess, 'Popen', return_value=process), \
                patch.object(process.stdin, 'write', wraps=process.stdin.write) as writes:
            result, receipt = native.Native('author', 'reviewer').call(role, instructions, data)
        messages = [json.loads(call.args[0]) for call in writes.call_args_list]
        params, = [m['params'] for m in messages if m['method'] == 'turn/start']
        request = dict(role=role, instructions=instructions, data=data)
        self.assertEqual(json.loads(params['input'][0]['text']), request)
        self.assertEqual(receipt['input'], native.digest(request))
        self.assertEqual(result, response)
        self.assertEqual(receipt['output'], native.digest(response))
        return params

    def test_pair_constraints_apply_to_first_request_and_retry(self):
        answers = [dict(ref=r['ref'], stamp=r['stamp'], **dict.fromkeys(evidence.LABELS, '有效的设计说明'))
                   for r in reversed(self.rows)]
        for prompt in (self.prompt, self.prompt + contracts.BIND_RETRY):
            params = self.submit('author', prompt, self.rows, dict(items=answers))
            schema = params['outputSchema']
            self.assertEqual(schema['required'], ['items'])
            self.assertFalse(schema['additionalProperties'])
            items = schema['properties']['items']
            self.assertEqual((items['type'], items['minItems'], items['maxItems']), ('array', 2, 2))
            for row, choice in zip(self.rows, items['items']['anyOf'], strict=True):
                self.assertFalse(choice['additionalProperties'])
                fields = choice['properties']
                self.assertEqual(choice['required'], list(fields))
                self.assertEqual(set(fields), {'ref', 'stamp', *evidence.LABELS})
                for key in ('ref', 'stamp'):
                    self.assertEqual(fields[key], dict(type='string', enum=[row[key]]))
                for key in evidence.LABELS:
                    self.assertEqual(fields[key], dict(type='string'))
        self.assertEqual(contracts.order(self.rows, answers), answers[::-1])

    def test_other_native_tasks_do_not_send_schema(self):
        for role, data in [('author', dict(slots=self.rows)), ('blind', self.rows),
                           ('review', self.rows), ('repair', self.rows)]:
            with self.subTest(role=role):
                self.assertNotIn('outputSchema', self.submit(role, 'other task', data, {}))

    def test_size_bound_and_invalid_bindings(self):
        rows = contracts.bind([{}] * 11, 'batch', 'author')
        for n in (1, 10):
            options = native._design_options(dict(role='author', data=rows[:n]))
            self.assertEqual(len(options['outputSchema']['properties']['items']['items']['anyOf']), n)
        for invalid in ([], rows, [rows[0]] * 2, [{}], [None], [dict(rows[0], stamp=42)],
                        [dict(rows[0], ref='g' * 16)], [dict(rows[0], stamp='short')]):
            self.assertEqual(native._design_options(dict(role='author', data=invalid)), {})

    def test_untrusted_response_is_never_rebound_in_transport(self):
        a, b = self.rows
        for invalid in ([a, a], [dict(a, stamp=b['stamp']), b], [b]):
            self.submit('author', self.prompt, self.rows, dict(items=invalid))
            with self.assertRaises(ValueError):
                contracts.order(self.rows, invalid)
