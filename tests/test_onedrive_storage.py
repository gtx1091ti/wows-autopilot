"""Offline verification of release grouping, restoration and deletion limits."""
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from installer.make_delta import build, inventory
from installer import onedrive_storage as cloud


class ChannelStorageTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.data = {'stable': hashlib.shake_128(b'unchanged').digest(16000),
                     'x': b'new', 'y': b'new', 'z': b'new'}
        self.target = self.archive(cloud.BUNDLE, '2.0.0')
        for name in cloud.INSTALLERS:
            (self.root/name).write_bytes(name.encode())

    def archive(self, name, version, **overrides):
        path = self.root/name
        with zipfile.ZipFile(path, 'x', zipfile.ZIP_DEFLATED) as z:
            z.writestr('WoWSAutopilot/version.txt', version)
            for key, value in dict(self.data, **overrides).items():
                z.writestr('WoWSAutopilot/'+key, value)
        return path

    def test_recent_versions_keep_tiny_updates_older_versions_share(self):
        versions = ['1.0.' + str(n) for n in range(4, 38)] + ['1.1.0']
        changes = {v: frozenset(range(4 if i < 29 else 3 if i < 33 else 2 if i == 33 else 1))
                   for i, v in enumerate(versions)}
        result = cloud.groups(changes, {0:800, 1:700, 2:7100, 3:52000}, 200)
        self.assertEqual(result, [versions[:29], versions[29:33], ['1.0.37'], ['1.1.0']])
        self.assertEqual(cloud.groups({'1.0.10':set(), '1.0.9':set()}, {}, 0),
                         [['1.0.9'], ['1.0.10']])

    def test_non_nested_differences_and_same_version_rebuild_restore(self):
        bases = [self.archive('old%d.zip'%i, '1.0.%d'%i, **{k:b'old'})
                 for i,k in enumerate(('x','y','z','x','y','z','x'))]
        bases.append(self.archive('rebuilt.zip','1.0.6',y=b'other'))
        build(bases,self.target,self.root)
        plan = cloud.compact(self.target)
        self.assertEqual(plan,cloud.compact(self.target))
        self.assertEqual(len(plan['routes']),7)
        self.assertLessEqual(len(plan['assets']),7)
        self.assertTrue(set(cloud.INSTALLERS) <= plan['assets'].keys())
        self.assertIn(cloud.BUNDLE,plan['assets'])
        self.assertTrue(any(n.startswith('shared-') for n in plan['assets']))
        with zipfile.ZipFile(self.target) as z:
            target = inventory(z)
        for path in bases:
            with zipfile.ZipFile(path) as before:
                local = inventory(before)
                key = before.read('WoWSAutopilot/version.txt').decode()
            with zipfile.ZipFile(self.root/plan['routes'][key]) as delta:
                for k in set(delta.namelist()) - {'files.sha256'}:
                    local[k] = hashlib.sha256(delta.read(k)).hexdigest()
            self.assertEqual(local,target)
        with zipfile.ZipFile(self.root/plan['routes']['1.0.6']) as q:
            self.assertIn('WoWSAutopilot/x',q.namelist())
            self.assertIn('WoWSAutopilot/y',q.namelist())

    def test_invalid_patch_and_mismatched_target_block_publication(self):
        base=self.archive('prior.zip','1.0.4',x=b'old')
        build([base],self.target,self.root)
        path=self.root/'delta-1.0.4-to-2.0.0.zip'
        with zipfile.ZipFile(path,'a') as z:
            z.writestr('WoWSAutopilot/y',b'wrong')
        with self.assertRaisesRegex(ValueError,'Unexpected delta member'):
            cloud.compact(self.target)
        self.assertFalse((self.root/cloud.PLAN).exists())

    def test_obsolete_files_must_be_known_unchanged_and_outside_live_set(self):
        row=dict(Size=320,Hashes={'quickxor':'a'},ModTime='1')
        key='packages/'+'f'*64+'-abc0123.zip'
        old='updaters/1.1.0/WoWS-Autopilot-Setup.exe'
        live='updaters/1.1.1/WoWS-Autopilot-Setup.exe'
        before=dict(files={key:row,old:row})
        current=dict(files={key:row,old:row,live:row})
        self.assertEqual(cloud.drop_candidates(before,current,{live:320}),[key,old])
        for extra, new in [(old,dict(row,Size=99)),(key,dict(row,Hashes={'quickxor':'b'})),
                           ('packages/'+'0'*64+'.zip',row),('../wrong',row),('notes.txt',row)]:
            files={**current['files'],extra:new}
            with self.assertRaises(ValueError):
                cloud.drop_candidates(before,dict(files=files),{live:320})
        with self.assertRaises(ValueError):cloud.drop_candidates(before,before,{live:320})
        with self.assertRaises(ValueError):cloud.drop_candidates(before,current,{live:999})

    @patch('installer.onedrive_storage.subprocess.check_output')
    def test_scope_and_missing_confirmation_block_all_cloud_changes(self,run):
        with self.assertRaisesRegex(ValueError,'Unexpected release scope'):
            cloud.remote_control(self.root,'tool','config','drive:','prune')
        (self.root/cloud.PLAN).write_text(json.dumps({'version':'2.0.0'}))
        with self.assertRaises(FileNotFoundError):
            cloud.remote_control(self.root,'tool','config','drive:WoWS-Mod-Releases/Autopilot','prune')
        run.assert_not_called()

    def test_preview_only_recycles_exact_previous_payloads_after_verified_readback(self):
        base=self.archive('older.zip','1.0.1',x=b'old')
        build([base],self.target,self.root)
        plan=cloud.compact(self.target)
        cloud.save(self.root/'latest.json',{'payload':'fixture'})
        cloud.save(self.root/'channel-readback.json',dict(verified=True,
            plan=cloud.digest(self.root/cloud.PLAN), catalog=cloud.digest(self.root/'latest.json'),
            version='2.0.0'))
        expected={q['object']:q for q in plan['assets'].values()}
        old='packages/'+'a'*64+'.zip'
        remote='drive:WoWS-Mod-Releases/Autopilot'
        def metadata(size,signature):
            return dict(Size=size,Hashes={'quickxor':signature},ModTime='1')
        files={k:metadata(q['bytes'],q['sha256'])for k,q in expected.items()}
        files['latest.json']=metadata((self.root/'latest.json').stat().st_size,'manifest')
        files[old]=metadata(15,'older-file')
        dirs=['packages','updaters','updaters/1.0.1','updaters/2.0.0']
        operations=[]
        def fake(args,**kwargs):
            cmd,path=args[3:5]
            if cmd=='lsjson':
                return json.dumps([dict(Path=k,IsDir=False,**v)for k,v in files.items()]+
                                  [dict(Path=k,IsDir=True) for k in dirs]).encode()
            if cmd=='cat':
                return (self.root/'latest.json').read_bytes()
            self.assertIn('--onedrive-hard-delete=false',args)
            if cmd=='rmdir':
                self.assertEqual(path,remote+'/updaters/1.0.1')
                dirs.remove('updaters/1.0.1')
                return b''
            self.assertEqual((cmd,path),('delete',remote))
            self.assertEqual(args[args.index('--max-delete')+1],'1')
            selected=Path(args[args.index('--files-from-raw')+1]).read_text().splitlines()
            self.assertEqual(selected,[old])
            operations.append('--dry-run' in args)
            if '--dry-run' not in args:
                del files[old]
            return b''
        def execute(step):
            cloud.remote_control(self.root,'tool','config',remote,step)
        with patch('installer.onedrive_storage.subprocess.check_output',side_effect=fake), \
             patch('installer.onedrive_storage.subprocess.run'):
            execute('snapshot')
            execute('preview')
            self.assertIn(old,files)
            files[old]['ModTime']='changed'
            with self.assertRaises(ValueError):execute('prune')
            files[old]['ModTime']='1'
            execute('prune')
            self.assertEqual(operations,[True,False])
            self.assertEqual(set(files),set(expected)|{'latest.json'})
            self.assertEqual(cloud.read(self.root/'onedrive-verified.json')['recycled'],1)
            execute('preview')
            execute('prune')
            self.assertEqual(operations,[True,False])
