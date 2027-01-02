"""Installed files must stay reachable for the user's normal, unelevated token."""
import os
from pathlib import Path
import stat
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import portable_service as service

REAL_RUN = subprocess.run


def icacls(path, *args):
    REAL_RUN([Path(os.environ['SystemRoot'])/'System32/icacls.exe', str(path), *args],
             check=True, capture_output=True)


@unittest.skipUnless(os.name == 'nt', 'Windows permissions')
class InstallAccessTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.d = Path(tmp.name)
        # Like C:\Games: other signed-in tokens can modify files in the game folder.
        self.game = self.d/'game'
        self.game.mkdir()
        icacls(self.game, '/grant', '*S-1-5-11:(OI)(CI)M')
        self.target = self.game/'WoWSAutopilot'
        self.source = self.d/'package'
        (self.source/'tools').mkdir(parents=True)
        (self.source/'portable_service.py').write_text('service')
        (self.source/'tools/daemon.py').write_text('daemon')
        plain = self.game/'plain'
        plain.mkdir()
        (plain/'file').write_text('x')
        self.folder, self.file = service.folder_access(plain), service.folder_access(plain/'file')
        self.assertIn('AU', {entry[5] for entry in self.folder})

    def install(self, inside):
        with patch.multiple(service, ROOT=self.source, PYTHON=self.source/'python.exe'), \
                patch.object(service, 'stop_for_update'), patch.object(service, 'activate_install'), \
                patch.object(service, 'review_startup', return_value=(None, None, None)), \
                patch.object(service.subprocess, 'check_output', return_value=b''), \
                patch.dict(os.environ, WOWS_INSTALL_INSIDE='1' if inside else '0'):
            service.install(self.game)

    def make_private(self):
        """Reproduce the folder left by the installers up to 1.1.3."""
        with tempfile.TemporaryDirectory(dir=self.game) as work:
            stage = Path(work)/'WoWSAutopilot'
            (stage/'tools').mkdir(parents=True)
            (stage/'portable_service.py').write_text('old')
            (stage/'tools/daemon.py').write_text('old')
            stage.rename(self.target)
        if service.folder_access(self.target) != service._PRIVATE:
            self.skipTest('this Python does not make temporary folders private')

    def check_shared(self):
        for path in (self.target, self.target/'tools'):
            self.assertEqual(service.folder_access(path), self.folder, path)
        for path in (self.target/'portable_service.py', self.target/'tools/daemon.py'):
            self.assertEqual(service.folder_access(path), self.file, path)

    def test_new_install_and_whole_folder_update_inherit_game_permissions(self):
        self.install(inside=False)
        self.check_shared()
        self.install(inside=False)
        self.check_shared()
        self.assertFalse(list(self.game.glob('WoWS-install-*')))

    def test_update_inside_existing_folder_inherits_game_permissions(self):
        self.target.mkdir()
        self.install(inside=True)
        self.install(inside=True)
        self.check_shared()
        self.assertFalse(list(self.target.glob('.wows-stage-*')))

    def test_update_replaces_client_data_closed_to_the_user(self):
        """Left by elevated updates from 1.1.6 to 1.1.12. An ordinary update must get past it."""
        def reopen():
            for folder in self.game.rglob('revision'):
                icacls(folder, '/reset')
        self.addCleanup(reopen)
        for inside in (False, True):
            with self.subTest(inside=inside):
                self.install(inside)
                closed = self.target/'output/client-data/revisions/revision'
                closed.mkdir(parents=True)
                (closed/'verified.json').write_text('{}')
                icacls(closed, '/inheritance:r', '/grant:r', '*S-1-5-18:(OI)(CI)F')
                with self.assertRaises(PermissionError):
                    (closed/'verified.json').read_bytes()
                self.install(inside)
                self.assertFalse((self.target/'output/client-data').exists(), 'a new one is prepared')
                self.check_shared()

    def test_private_install_is_restored_once(self):
        self.make_private()
        self.assertTrue(service.restore_access(self.target))
        self.check_shared()
        self.assertFalse(service.restore_access(self.target))

    def test_private_install_updated_in_place_is_restored_on_activation(self):
        self.make_private()
        self.install(inside=True)
        with patch.object(service, 'ROOT', self.target), \
                patch.object(service, 'review_startup', side_effect=InterruptedError):
            with self.assertRaises(InterruptedError):
                service.enable()
        self.check_shared()

    def test_custom_permissions_are_left_alone(self):
        self.make_private()
        icacls(self.target, '/grant', '*S-1-5-32-545:(OI)(CI)RX')
        before = service.folder_access(self.target)
        self.assertFalse(service.restore_access(self.target))
        self.assertEqual(service.folder_access(self.target), before)

    def test_missing_folder_is_not_an_error(self):
        self.assertFalse(service.restore_access(self.target))

    def test_staging_is_removed_after_failure_with_readonly_files(self):
        with self.assertRaisesRegex(RuntimeError, 'stopped'):
            with service.staging(self.game, 'work-') as work:
                (work/'file').write_text('x')
                os.chmod(work/'file', stat.S_IREAD)
                raise RuntimeError('stopped')
        self.assertFalse(list(self.game.glob('work-*')))


if __name__ == '__main__':
    unittest.main()
