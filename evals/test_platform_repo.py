"""The batch decides the default cache. Explicit platform sources are fail-closed."""
from pathlib import Path
import os
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'scripts'))
import bumi
import launch
from inspector import platform_requirement
from verify_export import configured_repo, platform_repo, PINS, REVISION, PREVIOUS, LEGACY


class PlatformRepo(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        for mock in [patch.object(Path, 'home', return_value=self.home),
                     patch.dict(os.environ, {'BUMI_PLATFORM_REPO': ''})]:
            mock.start()
            self.addCleanup(mock.stop)
        self.old = self.home/'.codex'/('bumi-platform-'+PREVIOUS[:7])
        self.old.mkdir(parents=True)

    def test_all_signed_default_roots_and_legacy_launch(self):
        for saved in PINS:
            cfg = dict(repo=str(self.home/'.codex'/('bumi-platform-'+saved[:7])))
            for revision in PINS:
                expected = self.home/'.codex'/('bumi-platform-'+revision[:7])
                for key in (revision, revision[:7]):
                    self.assertEqual(platform_repo(configured_repo(cfg), key), expected)
        self.assertEqual(platform_repo(), self.home/'.codex'/('bumi-platform-'+REVISION[:7]))
        with self.assertRaises(ValueError):
            platform_repo(None, '../unverified')

    def test_user_sources_never_redirect(self):
        custom = self.home/'other'/self.old.name
        self.assertEqual(configured_repo({'repo':str(custom)}), custom)
        self.assertEqual(platform_repo(custom, LEGACY), custom)
        self.assertEqual(platform_repo(self.old, REVISION), self.old)
        self.assertIn('缺少', platform_requirement(self.old, REVISION))
        with patch.dict(os.environ, {'BUMI_PLATFORM_REPO':str(custom)}):
            self.assertEqual(platform_repo(configured_repo(dict(repo=str(self.old))), LEGACY), custom)
            self.assertEqual(platform_repo(self.old, LEGACY), self.old)

    def test_setup_records_default_and_explicit_selection(self):
        args = ['--config', str(self.home/'launch.json'), 'setup',
                '--root', str(self.home/'project'), '--project', 'local']
        with patch.object(launch, 'Native'):
            self.assertIsNone(configured_repo(launch.run(launch.parse(args))))
            saved = launch.run(launch.parse(args+['--repo',str(self.old)]))
        self.assertEqual(configured_repo(saved), self.old)
        parser = bumi.parser()
        args = ['export','test.xlsx','--spec','test.json','--out','out']
        self.assertIsNone(parser.parse_args(args).repo)
        self.assertEqual(parser.parse_args(args+['--repo',str(self.old)]).repo,self.old)
