"""No live proxy settings, child processes, credentials or network access."""
from contextlib import redirect_stderr, redirect_stdout
import ctypes as ct
import io
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'scripts'))
import native_session as native
import native_transport as transport
from test_native_timing import Process, stream


class NativeTransport(unittest.TestCase):
    def setUp(self):
        self.parent = {}
        self.enterContext(patch.object(transport, 'os', SimpleNamespace(environ=self.parent)))
        self.enterContext(patch.object(transport, 'sys', SimpleNamespace(platform='win32')))
        self.settings = self.enterContext(patch.object(transport, '_windows_settings',
                                                       return_value=('127.0.0.1:12345', '<local>')))

    def unchanged(self):
        env = self.parent.copy()
        self.assertEqual(transport.mode(), 'inherit')
        self.assertEqual(transport.apply(env), 'inherit')
        self.assertEqual(env, self.parent)

    def test_single_loopback_proxy_and_preserved_exclusions(self):
        for server in ('127.0.0.1:7890', 'http://localhost:3128', '[::1]:8888'):
            with self.subTest(server=server):
                self.settings.return_value = server, '<local>;127.*;localhost;*.local;10.*'
                self.parent['no_proxy'] = 'example.test,localhost'
                env = self.parent.copy()
                self.assertEqual(transport.mode(), 'windows_loopback')
                self.assertEqual(transport.apply(env), 'windows_loopback')
                url = server if '://' in server else 'http://' + server
                for key in ('HTTP_PROXY', 'HTTPS_PROXY', 'ALL_PROXY'):
                    self.assertEqual(env[key], url)
                self.assertEqual(env['no_proxy'], 'example.test,localhost,127.0.0.1,::1')
                self.assertNotIn('NO_PROXY', env)
                self.assertEqual(self.parent, {'no_proxy': 'example.test,localhost'})

    def test_explicit_settings_and_other_platforms_do_not_query_windows(self):
        for key in ('HTTP_PROXY', 'https_proxy', 'All_Proxy', 'WS_PROXY', 'wss_proxy', 'SOCKS_PROXY'):
            with self.subTest(key=key):
                self.parent[key] = ''
                self.unchanged()
                self.parent.clear()
        self.parent['BUMI_TRANSPORT'] = 'inherit'
        self.unchanged()
        child = {}
        self.assertEqual(transport.apply(child), 'inherit')
        self.assertEqual(child, {})
        self.parent.clear()
        transport.sys.platform = 'linux'
        self.unchanged()
        self.settings.assert_not_called()

    def test_explicit_target_bypasses_take_priority(self):
        for value in ('*', 'chatgpt.com', '*.OpenAI.com', 'localhost,.chatgpt.com',
                      'api.openai.com:443', '<local>;*.com', 'https://auth.openai.com'):
            with self.subTest(value=value):
                self.parent['NO_PROXY'] = value
                self.settings.return_value = '127.0.0.1:12345', ''
                self.unchanged()
                self.parent.clear()
                self.settings.return_value = '127.0.0.1:12345', value
                self.unchanged()

    def test_remote_ambiguous_or_unavailable_settings_are_ignored_without_logging(self):
        capture = io.StringIO()
        with redirect_stdout(capture), redirect_stderr(capture):
            for value in ('', 'localhost', '127.0.0.1:0', '127.0.0.1:65536', '127.0.0.256:1234',
                          'localhost.example.test:80', 'example.test:1234', '192.168.0.1:1234',
                          'user:password@127.0.0.1:1234', 'http://127.0.0.1:1234/path',
                          'http=127.0.0.1:1234;https=127.0.0.1:1234', 'socks5://localhost:1080',
                          'https://localhost:3128', '127.0.0.1:1234;other:5678'):
                with self.subTest(value=value):
                    self.settings.return_value = value, ''
                    self.unchanged()
            self.settings.return_value = None
            self.unchanged()
            self.settings.side_effect = OSError('private')
            self.unchanged()
        self.assertEqual(capture.getvalue(), '')

    def test_child_only_preserves_original_provider_and_receipts(self):
        self.parent.update(CODEX_HOME=self.enterContext(tempfile.TemporaryDirectory()),
                           OPENAI_API_KEY='fake', BUMI_TRANSPORT='auto')
        self.enterContext(patch.object(native, 'os', SimpleNamespace(environ=self.parent)))
        self.enterContext(patch.object(native.shutil, 'which', return_value='stub'))
        popen = self.enterContext(patch.object(native.subprocess, 'Popen',
                                               side_effect=[Process(stream()), Process(stream())]))
        provider = native.Native('author', 'reviewer')
        result = provider.call('blind', 'instructions', {})
        args = popen.call_args.args[0]
        child = popen.call_args.kwargs['env']
        self.assertIn('model_provider="openai"', args)
        self.assertNotIn('OPENAI_API_KEY', child)
        self.assertNotIn('BUMI_TRANSPORT', child)
        self.assertIn('localhost', child['NO_PROXY'])
        self.assertEqual(child['HTTPS_PROXY'], 'http://127.0.0.1:12345')
        self.assertNotIn('HTTPS_PROXY', self.parent)
        self.parent['BUMI_TRANSPORT'] = 'inherit'
        self.assertEqual(provider.call('blind', 'instructions', {}), result)
        self.assertNotIn('HTTPS_PROXY', popen.call_args.kwargs['env'])


class WindowsSettings(unittest.TestCase):
    def test_auto_detect_pac_and_disabled_proxy_do_not_use_static_endpoint(self):
        for detect, pac, server, expected in [
            (True, '', 'localhost:8080', None),
            (False, 'pac', 'localhost:8080', None),
            (False, '', '', None),
            (False, '', 'localhost:8080', ('localhost:8080', '<local>')),
        ]:
            with self.subTest(detect=detect, pac=pac, server=server):
                buffers = [ct.create_unicode_buffer(v) if v else None for v in (pac, server, '<local>')]
                pointers = [ct.addressof(buf) if buf is not None else None for buf in buffers]

                def read(arg):
                    cfg = arg._obj
                    cfg.detect = detect
                    cfg.pac, cfg.server, cfg.bypass = pointers
                    return 1

                api = SimpleNamespace(WinHttpGetIEProxyConfigForCurrentUser=Mock(side_effect=read),
                                      GlobalFree=Mock())
                with patch.object(ct, 'WinDLL', create=True, return_value=api):
                    self.assertEqual(transport._windows_settings(), expected)
                self.assertCountEqual([call.args[0] for call in api.GlobalFree.call_args_list],
                                      [ptr for ptr in pointers if ptr])


if __name__ == '__main__':
    unittest.main()
