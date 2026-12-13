import json
import hashlib
from pathlib import Path
import tempfile
import unittest
import os
from wows_autopilot.battle_archive import snapshot_sources,finalize_archive,verify_archive,collect_probe_journal,snapshot_installed_probe

class BattleArchiveTests(unittest.TestCase):
    def test_source_objects_deduplicate_without_linking_mutable_working_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);source=root/'model.py';source.write_text('version=1')
            a=root/'a';b=root/'b';a.mkdir();b.mkdir()
            snapshot_sources(root,a,['model.py']);snapshot_sources(root,b,['model.py'])
            pa=a/'source-snapshot/model.py';pb=b/'source-snapshot/model.py'
            self.assertTrue(os.path.samefile(pa,pb));self.assertFalse(os.path.samefile(source,pa))
            source.write_text('version=2');self.assertEqual(pa.read_text(),'version=1')
    def test_installed_probe_snapshot_must_match_the_staged_bytes(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1]/'output') as directory:
            root=Path(directory);source=root/'probe';source.mkdir();folder=root/'archive';folder.mkdir()
            (source/'Main.py').write_bytes(b'# fixture only\n')
            (source/'fields.json').write_text(json.dumps({'capture_limits':{'id':'trial'}}))
            plan={'capture_id':'trial','source_sha256':hashlib.sha256((source/'Main.py').read_bytes()).hexdigest(),
                  'staged_fields_sha256':hashlib.sha256((source/'fields.json').read_bytes()).hexdigest()}
            report=snapshot_installed_probe(source,folder,plan)
            self.assertEqual((folder/'installed-probe/Main.py').read_bytes(),(source/'Main.py').read_bytes())
            self.assertFalse(report['loaded_client_code_independently_verified'])
            (source/'Main.py').write_bytes(b'# changed\n')
            other=root/'other';other.mkdir()
            with self.assertRaises(ValueError):snapshot_installed_probe(source,other,plan)
            self.assertEqual(list(other.iterdir()),[])

    def test_published_sample_coverage_requires_counts_context_and_stable_files(self):
        for bad_count in (False,True):
            with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1]/'output') as directory:
                root=Path(directory);source=root/'probe';source.mkdir();folder=root/'archive';folder.mkdir()
                full={'session':'s','battle_serial':1,'sequence':1,'probe_sampling':{'capture_limits':{'id':'trial'}},
                    'components':{'global':{'battleTimer':[{'data':{'battleTime':0}}]}}}
                projection={'session':'s','battle_serial':1,'projection_tick':1,'capture_id':'trial'}
                for name,row in [('full',full),('projection',projection)]:
                    (source/('journal-trial-'+name+'.jsonl')).write_text(json.dumps(row)+'\n')
                stream={'appended_count':1,'published_count':1,'first_appended_index':1,'last_appended_index':1}
                status={'state':'closed','binding':{'capture_id':'trial','session':'s','battle_serial':1},
                    'published_sample_coverage_complete':True,'close_reason':'battle_not_active',
                    'streams':{'full':dict(stream,published_count=2 if bad_count else 1),'projection':stream}}
                (source/'journal-trial-status.json').write_text(json.dumps(status))
                result=collect_probe_journal(source,folder,'trial',('s',1))
                self.assertEqual(result['published_sample_coverage_verified'],not bad_count)
                self.assertTrue(result['battle_opening_observed'])
                self.assertFalse(result['whole_battle_coverage_claimed'])

    def test_other_battle_journal_is_rejected_before_copy(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1]/'output') as directory:
            root=Path(directory);folder=root/'archive';folder.mkdir()
            (root/'journal-trial-status.json').write_text(json.dumps({'binding':{'capture_id':'trial','session':'other','battle_serial':1}}))
            with self.assertRaises(ValueError):collect_probe_journal(root,folder,'trial',('s',1))
            self.assertEqual(list(folder.iterdir()),[])

    def test_archived_code_survives_edit_and_record_tamper_is_detected(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1]/'output') as directory:
            root=Path(directory);folder=root/'capture';folder.mkdir()
            (root/'controller.py').write_text('version=1')
            snapshot_sources(root,folder,['controller.py'])
            (folder/'frames.jsonl').write_text('{"sequence":1}\n')
            finalize_archive(folder);(root/'controller.py').write_text('version=2')
            self.assertTrue(verify_archive(folder)['hashes_match'])
            with self.assertRaises(ValueError):finalize_archive(folder)
            (folder/'supplement.json').write_text('{}')
            self.assertEqual(verify_archive(folder)['unlisted_files'],['supplement.json'])
            self.assertEqual((folder/'source-snapshot/controller.py').read_text(),'version=1')
            (folder/'frames.jsonl').write_text('{"sequence":2}\n')
            self.assertEqual(verify_archive(folder)['mismatches'],['frames.jsonl'])
            self.assertFalse(verify_archive(folder)['complete_battle_coverage_proven'])

    def test_archive_does_not_allow_manifest_path_to_escape_capture(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1]/'output') as directory:
            folder=Path(directory)
            (folder/'battle-archive-manifest.json').write_text(json.dumps({'capture_id':'a','files':{'../outside':{'sha256':'x'}}}))
            with self.assertRaises(ValueError):verify_archive(folder)

if __name__=='__main__':unittest.main()
