"""Exercise the shipping .NET restorer on test files only, without installing."""
from pathlib import Path
import os
import subprocess
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from installer.make_delta import build, inventory

ROOT = Path(__file__).resolve().parents[1]


class DeltaTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.d = Path(tmp.name)
        self.base = self.d/'old.zip'
        self.new = self.d/'new.zip'
        for name, version, extra in [(self.base,'1.0.4','obsolete'), (self.new,'1.0.5','new')]:
            with zipfile.ZipFile(name,'w') as z:
                z.writestr('Install.cmd',b'bootstrap')
                z.writestr('WoWSAutopilot/version.txt',version)
                z.writestr('WoWSAutopilot/data/unchanged',b'original')
                z.writestr('WoWSAutopilot/'+extra,b'new bytes')
        build([self.base],self.new,self.d)
        self.patch = self.d/'delta-1.0.4-to-1.0.5.zip'

    def test_changed_launcher_is_included_without_duplicate_payload(self):
        name='WoWSAutopilot/updater.bin'
        for package,content in ((self.base,b'old launcher'),(self.new,b'new launcher')):
            with zipfile.ZipFile(package,'a') as z:
                z.writestr(name,content)
        folder=self.d/'launcher'
        folder.mkdir()
        build([self.base],self.new,folder)
        with zipfile.ZipFile(folder/self.patch.name) as z:
            self.assertEqual(z.read(name),b'new launcher')
            self.assertNotIn('WoWSAutopilot/data/unchanged',z.namelist())

    def test_inventory_omits_unchanged_payload_and_retired_names(self):
        with zipfile.ZipFile(self.patch) as z:
            self.assertEqual(set(z.namelist()),{'files.sha256','WoWSAutopilot/new','WoWSAutopilot/version.txt'})
            self.assertIn(b'unchanged',z.read('files.sha256'))
            self.assertNotIn(b'obsolete',z.read('files.sha256'))
        with zipfile.ZipFile(self.new,'a') as z:
            z.writestr('WoWSAutopilot/../extra',b'bad')
            with self.assertRaises(ValueError):
                inventory(z)

    @unittest.skipUnless(os.name=='nt','requires Windows Framework compiler')
    def test_restore_and_fallback(self):
        compiler=Path(os.environ['WINDIR'])/'Microsoft.NET/Framework64/v4.0.30319/csc.exe'
        src=ROOT/'installer'
        program=self.d/'check.cs'
        program.write_text('''
using System;
using System.IO;
class Check {
    static int Main(string[] args) {
        var game=Path.GetFullPath("game");
        if(Setup.EnsureAccess(game,(message,pct)=>{throw new Exception("unexpected elevation");}))return 10;
        if(Setup.Prepare(new[]{"no-arguments"})!=2)return 11;
        if(Setup.Prepare(new[]{"exe","--prepare-folders",game,"wrong identity"})!=3)return 12;
        if(Directory.GetFiles(game,".wows-write-*").Length!=0)return 13;
        var r=new Channel.Entry {bytes=1024,version="1.0.5"};
        var d=new Channel.Entry {bytes=10,version=r.version,from="1.0.4",sha256=new string('0',64),url="url"};
        r.deltas=new[]{d};
        if(Delta.Select(r,"1.0.4")!=d || Delta.Select(r,"1.0.3")!=null)return 9;
        try {return Delta.Restore(args[0],"game",args[1],r.version,p=>{})?0:2;}
        catch(InvalidDataException){return 3;}
    }
}''',encoding='utf8')
        exe=self.d/'check.exe'
        subprocess.run([compiler,'/nologo','/codepage:65001','/nowarn:0649','/out:'+str(exe),
            '/r:System.Web.Extensions.dll,System.Windows.Forms.dll,System.IO.Compression.dll,System.IO.Compression.FileSystem.dll',
            src/'Setup.cs',src/'Channel.cs',src/'Delta.cs',program],check=True)
        def restore(patch,stage):
            return subprocess.run([exe,patch,stage],cwd=self.d).returncode
        with zipfile.ZipFile(self.base) as base:
            base.extractall(self.d/'game')
        self.assertEqual(restore(self.patch,'stage'),0)
        with zipfile.ZipFile(self.new) as target:
            for name in target.namelist():
                if name=='Install.cmd':
                    continue
                self.assertEqual((self.d/'stage'/name).read_bytes(),target.read(name))
        self.assertFalse((self.d/'stage/WoWSAutopilot/obsolete').exists())
        same=self.d/'game/WoWSAutopilot/data/unchanged'
        same.write_bytes(b'changed')
        self.assertEqual(restore(self.patch,'modified'),2)
        same.unlink()
        self.assertEqual(restore(self.patch,'missing'),2)
        same.write_bytes(b'original')
        with zipfile.ZipFile(self.patch) as good,zipfile.ZipFile(self.d/'bad.zip','w') as bad:
            for name in good.namelist():
                bad.writestr(name,b'bad' if name.endswith('/new') else good.read(name))
        self.assertEqual(restore('bad.zip','corrupt'),3)
        self.assertEqual((self.d/'game/WoWSAutopilot/version.txt').read_bytes(),b'1.0.4')

    @unittest.skipUnless(os.name=='nt','Windows installer')
    def test_protected_root_install_update_and_rollback(self):
        import portable_service as service
        target=self.d/'game'/'WoWSAutopilot'
        target.mkdir(parents=True)
        source=self.d/'stage'
        source.mkdir()
        (source/'portable_service.py').write_text('service')
        (source/'version.txt').write_text('old')
        with patch.object(service,'ROOT',source),patch.object(service,'PYTHON',source/'python.exe'), \
             patch.object(service,'stop_for_update') as stop,patch.object(service.subprocess,'run') as start:
            service.install_inside(target)
            stop.assert_not_called()
            self.assertEqual((target/'version.txt').read_text(),'old')
            (source/'version.txt').write_text('new')
            start.side_effect=RuntimeError('failed activation')
            with self.assertRaisesRegex(RuntimeError,'failed activation'):
                service.install_inside(target)
            self.assertEqual((target/'version.txt').read_text(),'old')
            start.side_effect=None
            service.install_inside(target)
            stop.assert_called_with(target)
            self.assertEqual((target/'version.txt').read_text(),'new')
            self.assertEqual([p.read_text() for p in (target/'install-backups').glob('version-*/version.txt')],['old'])
            self.assertEqual(list(target.parent.iterdir()),[target])

    @unittest.skipUnless(os.name=='nt','Windows installer')
    def test_failed_service_activation_restores_previous_tree(self):
        import portable_service as service
        game=self.d/'game'
        with zipfile.ZipFile(self.base) as z:
            z.extractall(game)
        with zipfile.ZipFile(self.new) as z:
            z.extractall(self.d/'stage')
        source=self.d/'stage/WoWSAutopilot'
        old=game/'WoWSAutopilot'
        (old/'portable_service.py').write_bytes(b'old')
        with patch.object(service,'ROOT',source),patch.object(service,'PYTHON',source/'python.exe'), \
             patch.object(service,'read_startup',return_value=None), \
             patch.object(service.subprocess,'check_output',return_value=b''), \
             patch.object(service.subprocess,'run',side_effect=RuntimeError('activation failed')):
            with self.assertRaisesRegex(RuntimeError,'activation failed'):
                service.install(game)
        self.assertEqual((old/'version.txt').read_bytes(),b'1.0.4')
        self.assertEqual((old/'portable_service.py').read_bytes(),b'old')
        self.assertFalse((old/'new').exists())
