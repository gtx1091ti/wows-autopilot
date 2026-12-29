"""Append-only bounded journals using the exact probe with fake APIs."""
import builtins
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

from tests import test_telemetry_probe as fixtures


class JournalProbeTests(unittest.TestCase):
    def config(self,folder,*,identity='journal-test',seconds=2,samples=10,enabled=True,fast=False,trace=0,purpose='field_capture'):
        config={'revision':1,'record_battle_journal':enabled,'trace_limit':trace,
                'enable_projection_queries':fast,'enable_fast_projection':fast,
                'capture_limits':{'id':identity,'wall_seconds':seconds,'samples':samples,'purpose':purpose}}
        (Path(folder)/'fields.json').write_text(json.dumps(config))
        return config

    def load(self,folder,clock,battle=None):
        scope=fixtures.TelemetryProbeTests().load(folder,battle or NS(isBattleStarted=lambda:True))
        scope['utils'].getTimeFromGameStart=lambda:100+clock[0]
        return scope

    def status(self,folder,identity='journal-test'):
        return json.loads((Path(folder)/('journal-'+identity+'-status.json')).read_text())

    def test_real_sandbox_missing_append_returns_none_initialization_creates_with_write(self):
        clock=[0.];calls=[];normal_open=builtins.open
        def sandbox_open(path,mode='r',*args,**kwargs):
            calls.append((Path(path).name,mode))
            if mode=='a' and not Path(path).is_file():return None
            return normal_open(path,mode,*args,**kwargs)
        with tempfile.TemporaryDirectory() as tmp,patch('time.monotonic',lambda:clock[0]):
            self.config(tmp,fast=True)
            with patch('builtins.open',sandbox_open):scope=self.load(tmp,clock)
            self.assertTrue(scope['ALIVE'][0]);self.assertTrue(scope['JOURNAL_INITIALIZED'][0])
            self.assertEqual(scope['CAPTURE_SAMPLES'][0],1)
            for suffix in ('full','projection'):
                name='journal-journal-test-'+suffix+'.jsonl'
                self.assertEqual(next(mode for filename,mode in calls if filename==name),'w')
            clock[0]=.05;scope['tick']()
            self.assertEqual((Path(tmp)/'journal-journal-test-full.jsonl').read_text(),(Path(tmp)/'snapshot.json').read_text()+'\n')
            self.assertEqual((Path(tmp)/'journal-journal-test-projection.jsonl').read_text(),(Path(tmp)/'projection-snapshot.json').read_text()+'\n')
            self.assertIn(('journal-journal-test-full.jsonl','a'),calls)
            self.assertIn(('journal-journal-test-projection.jsonl','a'),calls)
            scope['onDel']();self.assertTrue(self.status(tmp)['published_sample_coverage_complete'])

    def test_none_create_reports_actual_stage_before_any_sample_or_none_close(self):
        normal_open=builtins.open
        for stream in ('full','projection'):
            def denied(path,mode='r',*args,**kwargs):
                if str(path).endswith('-'+stream+'.jsonl') and mode=='w':return None
                return normal_open(path,mode,*args,**kwargs)
            with self.subTest(stream=stream),tempfile.TemporaryDirectory() as tmp,patch('time.monotonic',lambda:0.):
                self.config(tmp)
                with patch('builtins.open',denied):scope=self.load(tmp,[0.])
                paused=json.loads((Path(tmp)/'paused-status.json').read_text())
                self.assertFalse(scope['ALIVE'][0]);self.assertEqual(scope['CAPTURE_SAMPLES'][0],0)
                failure=paused['battle_journal']['write_failure']
                self.assertEqual(failure['stage'],'initialize_'+stream+'_create')
                self.assertIn('open returned None',failure['error']);self.assertNotIn("attribute 'close'",failure['error'])
                self.assertFalse(paused['battle_journal']['published_sample_coverage_complete'])

    def test_none_append_records_published_gap_and_stage_without_complete_claim(self):
        clock=[0.]
        with tempfile.TemporaryDirectory() as tmp,patch('time.monotonic',lambda:clock[0]):
            self.config(tmp);scope=self.load(tmp,clock)
            scope['open']=lambda path,mode='r':None if str(path).endswith('-full.jsonl') and mode=='a' else builtins.open(path,mode)
            clock[0]=.5;scope['snapshot']();status=self.status(tmp)
            self.assertFalse(scope['ALIVE'][0]);self.assertEqual(status['write_failure']['stage'],'full_append')
            self.assertEqual(status['streams']['full']['published_count'],2)
            self.assertEqual(status['streams']['full']['appended_count'],1)
            self.assertFalse(status['published_sample_coverage_complete'])

    def test_fast_projection_open_collision_reopens_once_in_order_before_next_publish(self):
        for mode in ('once','locked','pause','short','closed','changed'):
            clock=[0.]
            with self.subTest(mode=mode),tempfile.TemporaryDirectory() as tmp,patch('time.monotonic',lambda:clock[0]):
                self.config(tmp,fast=True)
                scope=self.load(tmp,clock)
                scope['IOError']=None  # not provided by the restricted game interpreter
                attempts=[]
                def busy(path,flags='r'):
                    if str(path).endswith('-projection.jsonl') and flags=='a':
                        attempts.append(clock[0])
                        if mode=='short':
                            return NS(write=lambda text:0,close=lambda:None)
                        if len(attempts)==1 or mode=='locked':
                            return None
                    return builtins.open(path,flags)
                scope['open']=busy
                clock[0]=.06
                scope['tick']()
                self.assertEqual(len(attempts),1)
                if mode=='short':
                    self.assertFalse(scope['ALIVE'][0])
                    self.assertIn('short journal append',self.status(tmp)['write_failure']['error'])
                    continue
                first=(Path(tmp)/'projection-snapshot.json').read_text()
                self.assertTrue(scope['ALIVE'][0])
                self.assertFalse(scope['battle_journal_status']()['published_sample_coverage_complete'])
                if mode=='pause':(Path(tmp)/'pause.json').write_text('{}')
                if mode=='changed':scope['BATTLE_SERIAL'][0]+=1
                if mode=='closed':scope['onDel']()
                else:
                    clock[0]=.12
                    scope['tick']()
                rows=(Path(tmp)/'journal-journal-test-projection.jsonl').read_text().splitlines()
                if mode=='once':
                    self.assertEqual(attempts,[.06,.12,.12])
                    self.assertEqual(rows,[first,(Path(tmp)/'projection-snapshot.json').read_text()])
                    scope['onDel']()
                    self.assertTrue(self.status(tmp)['published_sample_coverage_complete'])
                else:
                    self.assertFalse(scope['ALIVE'][0])
                    self.assertEqual(rows,[])
                    self.assertEqual(len(attempts),2 if mode=='locked' else 1)
                    self.assertFalse(self.status(tmp)['published_sample_coverage_complete'])
                    if mode=='locked':
                        self.assertIn('open returned None',self.status(tmp)['write_failure']['error'])

    def test_none_status_open_reports_status_filename_stage_in_pause_receipt(self):
        clock=[0.]
        with tempfile.TemporaryDirectory() as tmp,patch('time.monotonic',lambda:clock[0]):
            self.config(tmp);scope=self.load(tmp,clock)
            scope['open']=lambda path,mode='r':None if str(path).endswith('journal-journal-test-status.json') else builtins.open(path,mode)
            clock[0]=.5;scope['snapshot']()
            paused=json.loads((Path(tmp)/'paused-status.json').read_text())
            self.assertEqual(paused['battle_journal']['write_failure']['stage'],'json_write_journal-journal-test-status.json')
            self.assertFalse(paused['battle_journal']['published_sample_coverage_complete'])

    def test_none_field_config_open_stops_before_unbounded_fallback_sampling(self):
        normal_open=builtins.open
        def denied(path,mode='r',*args,**kwargs):
            return None if str(path).endswith('fields.json') else normal_open(path,mode,*args,**kwargs)
        with tempfile.TemporaryDirectory() as tmp,patch('time.monotonic',lambda:0.):
            self.config(tmp)
            with patch('builtins.open',denied):scope=self.load(tmp,[0.])
            self.assertFalse(scope['ALIVE'][0]);self.assertEqual(scope['CAPTURE_SAMPLES'][0],0)
            self.assertEqual(json.loads((Path(tmp)/'paused-status.json').read_text())['reason'],'field_config_open_failed')

    def test_opt_in_only_and_original_payload_is_appended_exactly(self):
        clock=[0.]
        with tempfile.TemporaryDirectory() as tmp,patch('time.monotonic',lambda:clock[0]):
            self.config(tmp,enabled=False);scope=self.load(tmp,clock)
            self.assertEqual(list(Path(tmp).glob('journal-*')),[])
        with tempfile.TemporaryDirectory() as tmp,patch('time.monotonic',lambda:clock[0]):
            self.config(tmp);scope=self.load(tmp,clock)
            self.assertEqual((Path(tmp)/'journal-journal-test-full.jsonl').read_text(),(Path(tmp)/'snapshot.json').read_text()+'\n')
            self.assertFalse(self.status(tmp)['published_sample_coverage_complete'])
            scope['onDel']()
            status=self.status(tmp);self.assertTrue(status['published_sample_coverage_complete'])
            self.assertFalse(status['whole_battle_coverage_claimed'])
            self.assertEqual(status['binding']['session'],scope['SESSION'])

    def test_fast_packets_reuse_encoding_without_resampling_full_world(self):
        clock=[0.];calls=[]
        with tempfile.TemporaryDirectory() as tmp,patch('time.monotonic',lambda:clock[0]):
            self.config(tmp,fast=True)
            scope=self.load(tmp,clock,NS(isBattleStarted=lambda:True,getAllShips=lambda:calls.append('ships') or []))
            full=(Path(tmp)/'snapshot.json').read_bytes();before=len(calls);encodings=[];original=scope['utils'].jsonEncode
            def encode(value):
                if isinstance(value,dict) and 'projection_tick' in value:encodings.append(value['projection_tick'])
                return original(value)
            scope['utils'].jsonEncode=encode
            clock[0]=.05;scope['tick']()
            self.assertEqual((Path(tmp)/'journal-journal-test-projection.jsonl').read_text(),(Path(tmp)/'projection-snapshot.json').read_text()+'\n')
            clock[0]=.075;scope['tick']();clock[0]=.11;scope['tick']()
            self.assertEqual(encodings,[1,2]);self.assertEqual(len(calls),before)
            self.assertEqual((Path(tmp)/'snapshot.json').read_bytes(),full)
            self.assertEqual(scope['CAPTURE_SAMPLES'][0],1)
            scope['onDel']();status=self.status(tmp)
            self.assertEqual(status['streams']['projection']['appended_count'],2)
            self.assertTrue(status['published_sample_coverage_complete'])

    def test_sample_cap_includes_last_published_frame_and_no_later_fast_packet(self):
        clock=[0.]
        with tempfile.TemporaryDirectory() as tmp,patch('time.monotonic',lambda:clock[0]):
            self.config(tmp,samples=2,fast=True);scope=self.load(tmp,clock)
            clock[0]=.05;scope['tick']();clock[0]=.5;scope['tick']()
            self.assertFalse(scope['ALIVE'][0]);status=self.status(tmp)
            self.assertEqual(status['streams']['full']['appended_count'],2)
            self.assertEqual(status['streams']['projection']['appended_count'],2)
            self.assertTrue(status['published_sample_coverage_complete'])
            before=(Path(tmp)/'journal-journal-test-projection.jsonl').read_bytes()
            clock[0]=1.;scope['tick']();scope['onDel']()
            self.assertEqual((Path(tmp)/'journal-journal-test-projection.jsonl').read_bytes(),before)
            self.assertEqual(self.status(tmp)['close_reason'],'capture_limit_reached')
            paused=json.loads((Path(tmp)/'paused-status.json').read_text())
            self.assertEqual(paused['battle_journal']['streams'],status['streams'])

    def test_journal_can_exceed_legacy_trace_without_changing_240_limit(self):
        clock=[0.]
        with tempfile.TemporaryDirectory() as tmp,patch('time.monotonic',lambda:clock[0]):
            self.config(tmp,purpose='full_battle_training',seconds=900,samples=241,trace=240)
            scope=self.load(tmp,clock)
            for i in range(2,242):clock[0]=(i-1)*.5;scope['snapshot']()
            self.assertEqual(scope['TRACE_LIMIT'],240)
            self.assertEqual(len((Path(tmp)/'trace.jsonl').read_text().splitlines()),240)
            self.assertEqual(len((Path(tmp)/'journal-journal-test-full.jsonl').read_text().splitlines()),241)
            self.assertTrue(self.status(tmp)['published_sample_coverage_complete'])

    def test_unsafe_capture_ids_never_create_journal_paths(self):
        for identity in ('../outside','a/b','a\\b','C:evil','name.ext','中文','a\nfile'):
            with self.subTest(identity=identity),tempfile.TemporaryDirectory() as tmp,patch('time.monotonic',lambda:0.):
                self.config(tmp,identity=identity);scope=self.load(tmp,[0.])
                self.assertFalse(scope['ALIVE'][0]);self.assertFalse((Path(tmp)/'snapshot.json').exists())
                self.assertEqual(list(Path(tmp).glob('journal-*')),[])

    def test_any_existing_capture_file_refuses_cross_session_resume_or_truncate(self):
        for suffix in ('full.jsonl','projection.jsonl','status.json'):
            with self.subTest(suffix=suffix),tempfile.TemporaryDirectory() as tmp,patch('time.monotonic',lambda:0.):
                self.config(tmp)
                old=Path(tmp)/('journal-journal-test-'+suffix);old.write_text('old session evidence\n')
                (Path(tmp)/'capture-used.json').write_text(json.dumps({'id':'later-other-capture'}))
                scope=self.load(tmp,[0.])
                self.assertFalse(scope['ALIVE'][0]);self.assertEqual(old.read_text(),'old session evidence\n')
                self.assertEqual(scope['SEQUENCE'][0],0)

    def test_active_toggle_cannot_start_partial_journal_or_silently_disable_one(self):
        for enabled in (True,False):
            with self.subTest(enabled=enabled),tempfile.TemporaryDirectory() as tmp,patch('time.monotonic',lambda:0.):
                config=self.config(tmp,enabled=enabled);scope=self.load(tmp,[0.]);snapshot=(Path(tmp)/'snapshot.json').read_bytes()
                config['record_battle_journal']=not enabled;config['revision']=2
                (Path(tmp)/'fields.json').write_text(json.dumps(config));scope['snapshot']()
                self.assertFalse(scope['ALIVE'][0]);self.assertEqual(scope['CAPTURE_SAMPLES'][0],1)
                self.assertEqual((Path(tmp)/'snapshot.json').read_bytes(),snapshot)

    def test_slow_encoding_and_pause_during_encoding_never_append_unpublished_sample(self):
        for failure in ('deadline','pause'):
            clock=[0.]
            with self.subTest(failure=failure),tempfile.TemporaryDirectory() as tmp,patch('time.monotonic',lambda:clock[0]):
                self.config(tmp);scope=self.load(tmp,clock);before=(Path(tmp)/'snapshot.json').read_bytes()
                original=scope['utils'].jsonEncode
                def encode(value):
                    if isinstance(value,dict) and value.get('schema')==2:
                        if failure=='deadline':clock[0]=3.
                        else:(Path(tmp)/'pause.json').write_text('{}')
                    return original(value)
                scope['utils'].jsonEncode=encode;clock[0]=.5;scope['snapshot']()
                self.assertFalse(scope['ALIVE'][0]);self.assertEqual(scope['CAPTURE_SAMPLES'][0],1)
                self.assertEqual((Path(tmp)/'snapshot.json').read_bytes(),before)
                self.assertEqual(self.status(tmp)['streams']['full']['appended_count'],1)

    def test_partial_append_failure_reports_gap_and_stops_without_claiming_complete(self):
        clock=[0.]
        with tempfile.TemporaryDirectory() as tmp,patch('time.monotonic',lambda:clock[0]):
            self.config(tmp);scope=self.load(tmp,clock)
            def failing_open(path,mode='r',*args,**kwargs):
                handle=builtins.open(path,mode,*args,**kwargs)
                if str(path).endswith('-full.jsonl') and mode=='a':
                    def fail(text):handle.write(text[:10]);raise IOError('disk full mid append')
                    return NS(write=fail,close=handle.close)
                return handle
            scope['open']=failing_open;clock[0]=.5;scope['snapshot']()
            status=self.status(tmp)
            self.assertFalse(scope['ALIVE'][0]);self.assertEqual(scope['CAPTURE_SAMPLES'][0],2)
            self.assertEqual(status['streams']['full']['published_count'],2)
            self.assertEqual(status['streams']['full']['appended_count'],1)
            self.assertFalse(status['published_sample_coverage_complete']);self.assertEqual(status['state'],'failed')
            self.assertIn('disk full',status['write_failure']['error'])

    def test_status_write_failure_is_visible_in_pause_receipt_not_false_complete(self):
        clock=[0.]
        with tempfile.TemporaryDirectory() as tmp,patch('time.monotonic',lambda:clock[0]):
            self.config(tmp);scope=self.load(tmp,clock)
            def failing_open(path,mode='r',*args,**kwargs):
                if str(path).endswith('journal-journal-test-status.json') and mode=='w':raise IOError('status disk failed')
                return builtins.open(path,mode,*args,**kwargs)
            scope['open']=failing_open;clock[0]=.5;scope['snapshot']()
            paused=json.loads((Path(tmp)/'paused-status.json').read_text())
            self.assertFalse(scope['ALIVE'][0]);self.assertFalse(paused['battle_journal']['published_sample_coverage_complete'])
            self.assertIsNotNone(paused['battle_journal']['write_failure'])
            self.assertFalse(self.status(tmp)['published_sample_coverage_complete'])

    def test_pause_after_publication_reports_missing_append_and_correct_sample_count(self):
        clock=[0.]
        with tempfile.TemporaryDirectory() as tmp,patch('time.monotonic',lambda:clock[0]):
            self.config(tmp);scope=self.load(tmp,clock)
            def pausing_open(path,mode='r',*args,**kwargs):
                handle=builtins.open(path,mode,*args,**kwargs)
                if str(path).endswith('/snapshot.json') and mode=='w':
                    def close():handle.close();(Path(tmp)/'pause.json').write_text('{}')
                    return NS(write=handle.write,close=close)
                return handle
            scope['open']=pausing_open;clock[0]=.5;scope['snapshot']()
            status=self.status(tmp)
            self.assertEqual(scope['CAPTURE_SAMPLES'][0],2)
            self.assertEqual(status['streams']['full']['published_count'],2)
            self.assertEqual(status['streams']['full']['appended_count'],1)
            self.assertFalse(status['published_sample_coverage_complete'])

    def test_changed_session_or_battle_cannot_append_to_original_journal(self):
        for field in ('session','battle'):
            clock=[0.]
            with self.subTest(field=field),tempfile.TemporaryDirectory() as tmp,patch('time.monotonic',lambda:clock[0]):
                self.config(tmp);scope=self.load(tmp,clock);before=(Path(tmp)/'snapshot.json').read_bytes()
                if field=='session':scope['SESSION']='new-session'
                else:scope['BATTLE_SERIAL'][0]+=1
                clock[0]=.5;scope['snapshot']()
                self.assertFalse(scope['ALIVE'][0]);self.assertEqual((Path(tmp)/'snapshot.json').read_bytes(),before)
                self.assertEqual(self.status(tmp)['streams']['full']['appended_count'],1)
                self.assertFalse(self.status(tmp)['published_sample_coverage_complete'])


if __name__=='__main__':unittest.main()
