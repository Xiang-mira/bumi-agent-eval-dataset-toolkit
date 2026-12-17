"""Exercise the native event loop with in-memory pipes. No app-server process runs."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stderr
import io
import json
import os
from pathlib import Path
import queue
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'scripts'))
import native_session as native


def notice(method, **params):
    return dict(method=method, params=params)


def stream(*events):
    return [
        dict(id=1, result={}),
        dict(id=2, result=dict(data=[dict(model='author'), dict(model='reviewer')])),
        dict(id=3, result=dict(model='reviewer', modelProvider='openai', thread=dict(id='t'),
             approvalPolicy='never', sandbox=dict(type='readOnly', networkAccess=False),
             runtimeWorkspaceRoots=[])),
        dict(id=4, result=dict(turn=dict(id='r'))),
        *events,
        notice('item/completed', item=dict(type='agentMessage', text='{"value":"private"}')),
        notice('turn/completed', threadId='t', turn=dict(id='r', status='completed')),
    ]


class Process:
    def __init__(self, messages):
        self.sent = []
        sent = self.sent

        class Input(io.BytesIO):
            def write(self, data):
                sent.append(json.loads(data)['method'])
                return super().write(data)

        self.stdin = Input()
        self.stdout = io.BytesIO(b''.join(json.dumps(m).encode()+b'\n' for m in messages))

    def wait(self, timeout):
        return 0


class Timing(unittest.TestCase):
    def setUp(self):
        home = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, CODEX_HOME=home))
        self.enterContext(patch.object(native.shutil, 'which', return_value='stub'))
        self.popen = self.enterContext(patch.object(native.subprocess, 'Popen'))
        self.provider = native.Native('author', 'reviewer')
        self.log = []
        self.enterContext(native.observe_events(lambda name, **kw: self.log.append((name, kw))))

    def invoke(self, *events):
        self.popen.return_value = Process(stream(*events))
        return self.provider.call('blind', 'private instructions', {'private': True})

    def test_later_catalog_page_can_supply_second_model(self):
        messages = stream()
        messages[1:2] = [dict(id=2,result=dict(data=[dict(model='author')],nextCursor='p2')),
                         dict(id=2,result=dict(data=[dict(model='reviewer')]))]
        self.popen.return_value = Process(messages)
        _,receipt = self.provider.call('blind','instructions',{})
        self.assertEqual(receipt['model'],'reviewer')
        self.assertEqual(self.popen.return_value.sent.count('model/list'),2)
        self.assertEqual(self.popen.return_value.sent.count('turn/start'),1)

    def test_invalid_catalog_cursor_stops_before_starting_a_thread(self):
        page = dict(id=2,result=dict(data=[dict(model='author')],nextCursor='p2'))
        self.popen.return_value = Process([stream()[0],page,page])
        with self.assertRaisesRegex(native.Unavailable,'分页'):
            self.provider.call('blind','instructions',{})
        self.assertNotIn('thread/start',self.popen.return_value.sent)

    def test_invalid_model_output_is_distinct_from_a_failed_or_wrong_turn(self):
        for bad in ('```', '```json\n{}', '[]', '{"items":[],"items":[]}', '{"n":1e999}', None):
            with self.subTest(bad=bad):
                messages = stream()
                messages[-2]['params']['item']['text'] = bad
                self.popen.return_value = Process(messages)
                with self.assertRaises(native.InvalidPayload):
                    self.provider.call('blind','instructions',{})
                self.assertEqual(self.log[-1], ('native_error',dict(code='invalid_output',limited=False)))
        valid = {'items':[]}
        self.assertEqual(native.parse_output('```json\n{"items":[]}\n```'),(valid,native.digest(valid)))

    def test_first_visible_text_exactly_once_without_altering_receipt(self):
        original = self.invoke()
        self.assertEqual(self.log, [('process_start', {}), ('request_sent', {}), ('response_end', {})])
        self.log.clear()
        delta = 'item/agentMessage/delta'
        result = self.invoke(
            notice('item/reasoning/textDelta', delta='private reasoning'),
            notice(delta, threadId='wrong', delta='private'),
            notice(delta, turnId='wrong', delta='private'),
            notice(delta, delta='  '),
            notice('error', error=dict(codexErrorInfo={'httpConnectionFailed': {'httpStatusCode': 503}},
                                       message='private'), willRetry=True),
            notice(delta, threadId='t', turnId='r', delta='{'),
            notice(delta, delta='private'))
        self.assertEqual(self.log, [('process_start', {}), ('request_sent', {}),
                                    ('native_retry', dict(code='http_503', limited=False)),
                                    ('first_text', {}), ('response_end', {})])
        self.assertEqual(self.popen.return_value.sent.count('turn/start'), 1)
        self.assertEqual(result, original)

    def test_retry_and_limit_use_structured_codes_only(self):
        self.invoke(notice('error', error=dict(message='private 429', additionalDetails='secret'),
                           willRetry=True),
                    notice('error', error=dict(codexErrorInfo='usageLimitExceeded'), willRetry=True))
        self.assertEqual(self.log[2:4], [
            ('native_retry', dict(code='unknown', limited=False)),
            ('native_retry', dict(code='rate_limit', limited=True))])
        self.assertEqual(self.popen.return_value.sent.count('turn/start'), 1)

    def test_only_explicit_transport_warning_is_recorded_without_details(self):
        message = 'Falling back from WebSockets to HTTPS transport. private details 429'
        result, receipt = self.invoke(
            notice('warning', threadId='t', message='WebSocket connection timeout'),
            notice('warning', threadId='other', message=message),
            notice('configWarning', message=message),
            notice('warning', threadId='t', message=message))
        self.assertEqual(self.log, [('process_start', {}), ('request_sent', {}),
                                    ('transport_fallback', {}), ('response_end', {})])
        self.assertEqual(result, {'value': 'private'})
        self.assertFalse(receipt['rerouted'])
        self.assertEqual(self.popen.return_value.sent.count('turn/start'), 1)

    def test_terminal_limit_once_and_no_response_end(self):
        error = dict(message='private', codexErrorInfo={'httpConnectionFailed': {'httpStatusCode': 429}})
        for failure in [notice('error', error=error, willRetry=False),
                        dict(id=5, error=dict(code=-32001, data=error)),
                        notice('turn/completed', threadId='t', turn=dict(id='r', status='failed', error=error))]:
            with self.subTest(event=failure):
                self.log.clear()
                with self.assertRaises(native.Unavailable):
                    self.invoke(failure)
                self.assertEqual(self.log, [('process_start', {}), ('request_sent', {}),
                                            ('native_error', dict(code='rate_limit', limited=True))])

    def test_timeout_and_invalid_turn_are_not_limits(self):
        with patch.object(native.queue.Queue, 'get', side_effect=queue.Empty), self.assertRaises(native.Unavailable):
            self.invoke()
        self.assertEqual(self.log[-1], ('native_error', dict(code='timeout', limited=False)))
        with self.assertRaises(native.Unavailable):
            self.invoke(notice('turn/completed', threadId='t', turn=dict(id='wrong', status='completed')))
        self.assertEqual(self.log[-1], ('native_error', dict(code='invalid_turn', limited=False)))
        self.assertNotIn('response_end', [name for name, _ in self.log])

    def test_completed_text_requires_the_same_thread_and_turn(self):
        for mismatch in (dict(threadId='other'), dict(turnId='stale')):
            with self.subTest(mismatch=mismatch):
                self.log.clear()
                with self.assertRaisesRegex(native.Unavailable, '会话或轮次'):
                    self.invoke(notice('item/completed', item=dict(type='agentMessage',text='{}'), **mismatch))
                self.assertEqual(self.log[-1], ('native_error',dict(code='invalid_turn',limited=False)))

    def test_timeout_is_not_suppressed_by_a_busy_queue(self):
        with patch.object(native.time, 'monotonic', side_effect=[0, 361]):
            with self.assertRaisesRegex(native.Unavailable, '超时'):
                self.invoke(notice('item/reasoning/textDelta',delta='pending'))
        self.assertEqual(self.log[-1], ('native_error',dict(code='timeout',limited=False)))

    def test_observers_are_local_nested_and_best_effort(self):
        def fail(name, **kw):
            raise OSError('private')

        with native.observe_events(fail), redirect_stderr(io.StringIO()) as warning:
            value, _ = self.invoke()
            self.assertNotIn('private', warning.getvalue())
            self.assertEqual(value, {'value': 'private'})

        barrier = threading.Barrier(2, timeout=5)

        def work(n):
            record = []
            with native.observe_events(record.append):
                barrier.wait()
                native._emit(n)
            return record

        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(list(pool.map(work, ['a', 'b'])), [['a'], ['b']])
        self.invoke()
        self.assertEqual(self.log, [('process_start', {}), ('request_sent', {}), ('response_end', {})])


if __name__ == '__main__':
    unittest.main()
