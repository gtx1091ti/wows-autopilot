"""Local-only fixtures for post-publication cleanup. No installer or publisher starts."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
import zipfile

from installer import release_cleanup as rc


class ReleaseRetentionTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.out = self.root / 'output'
        self.release = self.out / 'release-1.0.40'
        self.release.mkdir(parents=True)
        self.bundle = self.release / rc.BUNDLE
        self.app = {'version.txt': b'1.0.40', 'vm-runtime-manifest.json': b'{}', 'data/file.bin': b'test'}
        with zipfile.ZipFile(self.bundle, 'x') as pack:
            pack.writestr('Install.cmd', 'setup')
            for name, data in self.app.items():
                pack.writestr('WoWSAutopilot/' + name, data)
        self.sha = rc.digest(self.bundle)
        rc.record_build(self.bundle)
        self.unpack = self.bundle.with_suffix('')
        self.trial = self.release / 'check-39'
        with zipfile.ZipFile(self.bundle) as z:
            z.extractall(self.unpack)
            z.extractall(self.trial, [p for p in z.namelist() if p != 'Install.cmd'])

    def json(self, path, value):
        path.write_text(json.dumps(value),encoding='utf8')

    def test_release_local_only_and_idempotent(self):
        old = self.out / 'release-1.0.39'
        old.mkdir()
        (old / rc.BUNDLE).write_bytes(b'old')
        unrelated = self.release / 'user'
        unrelated.mkdir()
        log = self.release / 'remote-proof/report.log'
        log.parent.mkdir()
        log.write_text('keep')
        copy = log.parent/'download.zip'
        copy.write_bytes(self.bundle.read_bytes())
        self.assertEqual(rc.finish(self.bundle,self.sha),8)
        for item in (self.trial,self.unpack,copy):
            self.assertFalse(item.exists())
        for item in (self.bundle,old/rc.BUNDLE,unrelated,log,self.release/rc.MARKER):
            self.assertTrue(item.exists())
        self.assertEqual(rc.finish(self.bundle,self.sha),0)

    def test_no_marker_or_wrong_verified_hash_preserves_everything(self):
        with self.assertRaises(ValueError):
            rc.finish(self.bundle,'0'*64)
        (self.release/rc.MARKER).unlink()
        with self.assertRaises(FileNotFoundError):
            rc.finish(self.bundle,self.sha)
        self.assertTrue(self.trial.is_dir())
        self.assertTrue(self.unpack.is_dir())

    def test_modified_same_size_file_and_unrelated_log_block_deletion(self):
        (self.unpack/'Install.cmd').write_bytes(b'other')
        (self.trial/'mine.log').write_text('unique')
        self.assertEqual(rc.finish(self.bundle,self.sha),0)
        self.assertTrue((self.trial/'mine.log').exists())

    def test_external_hardlink_and_directory_link_are_left_alone(self):
        outside = self.root/'outside'
        outside.mkdir()
        (outside/'my.log').write_text('keep')
        os.link(self.unpack/'Install.cmd',outside/'boot')
        try:
            (self.trial/'files').symlink_to(outside,target_is_directory=True)
        except OSError:
            (self.trial/'.git').mkdir()
        self.assertEqual(rc.finish(self.bundle,self.sha),0)
        self.assertEqual((outside/'my.log').read_text(),'keep')

    def test_unmanaged_export(self):
        elsewhere = self.root / rc.BUNDLE
        elsewhere.write_bytes(self.bundle.read_bytes())
        rc.record_build(elsewhere)
        self.assertFalse((self.root / rc.MARKER).exists())
        with self.assertRaises(ValueError):
            rc.finish(elsewhere,self.sha)

    def test_mock_install_does_not_accept_a_real_client_or_user_backup(self):
        import shutil
        target=self.out/'acceptance-abcdef0'
        app=target/'WoWSAutopilot'
        shutil.copytree(self.trial/'WoWSAutopilot',app)
        client=target/'test-game/bin/123'
        stub=client/'bin64/WorldOfWarships64.exe'
        stub.parent.mkdir(parents=True)
        stub.touch()
        dummy={'PnFModsLoader.py':b'',
               'PnFMods/TelemetryProbe/trace.jsonl':b'',
               'PnFMods/TelemetryProbe/snapshot.json':b'{}',
               'PnFMods/TelemetryProbe/pause.json':b'{"reason":"standalone_setup"}',
               'gui/uss_settings.xml':(
                   b'<root><mods><xmlfile>keep-me</xmlfile><xmlfile>../unbound/mods/AutoTask/port.xml</xmlfile>'
                   b'<swffile>../unbound/flash/AutoTaskPort.swf</swffile></mods></root>')}
        for key,b in dummy.items():
            p=client/'res_mods'/key
            p.parent.mkdir(parents=True,exist_ok=True)
            p.write_bytes(b)
        hashes={k:hashlib.sha256(v).hexdigest() for k,v in self.app.items()}
        self.assertEqual(len(rc.mock_install(target,hashes,123)),2)
        stub.write_bytes(b'real')
        self.assertFalse(rc.mock_install(target,hashes,123))
        stub.write_bytes(b'')
        original=app/'install-backups/123/gui/uss_settings.xml'
        original.parent.mkdir(parents=True)
        original.write_bytes(b'user settings')
        self.assertFalse(rc.mock_install(target,hashes,123))

    def test_dual_channel_and_git_archive(self):
        def git(*args):
            return subprocess.check_output(['git','-C',str(self.root),*args]).decode().strip()
        git('init','-q')
        (self.root/'example').write_bytes(b'data')
        git('add','example')
        git('-c','user.name=Local Tests','-c','user.email=test@example.invalid',
            '-c','commit.gpgsign=false','commit','-qm','fixture')
        commit=git('rev-parse','HEAD')
        acc=self.out/('acceptance-'+commit[:7])
        (acc/'src').mkdir(parents=True)
        git('archive','--format=tar','--output='+str(acc/'source.tar'),commit)
        (acc/'src/example').write_bytes(b'data')
        self.json(acc/'check.json',dict(commit=commit,installed_twice=True,game_inputs=0,
            manifest=hashlib.sha256(b'{}').hexdigest()))
        self.json(acc/'committed-tests.json',dict(commit=commit,n=1,failed=1,errors=0))
        ver='1.0.40'
        old='1.0.39'
        patch='delta-1.0.39-to-1.0.40.zip'
        names=[rc.BUNDLE,*rc.INSTALLERS]
        for name in [patch,*rc.INSTALLERS]:
            (self.release/name).write_bytes(name.encode())
        files={n:dict(sha256=rc.digest(self.release/n),bytes=(self.release/n).stat().st_size)
               for n in [*names,patch]}
        def save(k,v):
            self.json(self.release/(k+'.json'),v)
        save('build-info',dict(commit=commit,version=ver,files=files,build=1))
        save('offline-verification',{old:{'files':3}})
        save('github-published',dict(commit=commit,tag='v'+ver,verified=names,checked_updater=True))
        with self.assertRaises(FileNotFoundError):
            rc.finish(self.bundle,self.sha,dual=True)
        self.assertTrue(self.trial.is_dir())
        receipt=dict(commit=commit,version=ver,sha256=self.sha,delta=files[patch]['sha256'])
        receipt['from']=old
        save('consumer-verified',receipt)
        (self.release/patch).write_bytes(b'changed')
        with self.assertRaises(ValueError):
            rc.finish(self.bundle,self.sha,dual=True)
        self.assertTrue((acc/'src').exists())
        (self.release/patch).write_bytes(patch.encode())
        with self.assertRaisesRegex(ValueError, 'acceptance tests'):
            rc.finish(self.bundle,self.sha,dual=True)
        self.assertTrue(self.unpack.exists())
        self.json(acc/'committed-tests.json',dict(commit=commit,n=1,failed=0,errors=0))
        rc.finish(self.bundle,self.sha,dual=True)
        self.assertFalse((acc/'src').exists())
        self.assertFalse((acc/'source.tar').exists())
        self.assertTrue((acc/'check.json').exists())
        self.assertTrue((acc/'committed-tests.json').exists())
        for name in files:
            self.assertTrue((self.release/name).is_file())
