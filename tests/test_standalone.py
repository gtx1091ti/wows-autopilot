import json
import math
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from xml.etree import ElementTree as ET

import solver
from wows_autopilot.battle_archive import finalize_archive
from wows_autopilot.camera_response import scope_pixels_per_count, wide_mouse_counts,frustum_for_stage
from wows_autopilot.replay_retention import REPLAY,compact
from wows_autopilot.sandbox_replay_codec import SandboxReplayWriter
from wows_autopilot.viewport_contract import validate_stage_client_mapping

class DistributionTests(unittest.TestCase):
    def test_game_install_is_idempotent_and_preserves_unrelated_mods(self):
        with tempfile.TemporaryDirectory() as folder:
            install=Path(folder)
            game=install/'client folder'
            build=game/'bin'/solver.BUILD
            (build/'bin64').mkdir(parents=True)
            (build/'bin64/WorldOfWarships64.exe').touch()
            base=build/'res_mods'
            (base/'gui').mkdir(parents=True)
            uss=base/'gui/uss_settings.xml'
            uss.write_text('<uss_settings.xml><mods><xmlfile>existing</xmlfile></mods></uss_settings.xml>')
            source=install/'sandbox'
            import shutil
            shutil.copytree(solver.ROOT/'sandbox/AutoTask',source/'AutoTask')
            shutil.copytree(solver.ROOT/'sandbox/TelemetryProbe',source/'TelemetryProbe')
            with patch.object(solver,'ROOT',install):
                solver.configure_mods(game)
                solver.configure_mods(game)
            self.assertEqual(len(ET.parse(uss).findall('mods/xmlfile')),2)
            self.assertEqual(len(ET.parse(uss).findall('mods/swffile')),1)
            self.assertIn('existing',uss.read_text())
            self.assertTrue((base/'PnFMods/TelemetryProbe/pause.json').is_file())
            self.assertTrue((base/'PnFMods/AutoTask/Main.py').is_file())

    def test_only_verified_replay_survives_and_unrelated_files_untouched(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)
            probe=root/'probe'
            probe.mkdir()
            (probe/'previous.json').write_bytes(b'original')
            key='asymmetric-battle-20261213T115027406615Z'
            dest=root/'evidence/telemetry/trials'/key
            dest.mkdir(parents=True)
            log=dest/'director-training.jsonl'
            log.write_text('test')
            with SandboxReplayWriter(dest/REPLAY) as writer:
                writer.write_frame({'capture_id':key,'source_frame':7})
            finalize_archive(dest)
            journal=probe/('journal-'+key+'-status.json')
            journal.write_text(json.dumps({'state':'closed','binding':{'initial_capture_limits':{'id':key}}}))
            payload=(dest/REPLAY).read_bytes()
            (dest/REPLAY).write_bytes(payload[:-3])
            with self.assertRaises(ValueError):compact(root,probe,key,set())
            self.assertTrue(log.exists())
            (dest/REPLAY).write_bytes(payload)
            self.assertEqual(compact(root,probe,key,set()),1)
            self.assertEqual({p.name for p in root.rglob('*') if p.is_file()},{REPLAY,'previous.json'})
            with self.assertRaises(ValueError):compact(root,probe,'../'+key,set())

    @unittest.skipUnless(__import__('sys').platform == 'win32','Windows installer')
    def test_idle_daemon_does_not_need_status_churn(self):
        import os
        import portable_service
        from io import BytesIO
        with tempfile.TemporaryDirectory() as folder:
            status=Path(folder)/'state.json'
            status.write_text('{"daemon_pid": 55}')
            os.utime(status,(100,100))
            with patch.object(portable_service,'STATUS',status), \
                    patch('wows_autopilot.windows_session.local_process',return_value=True) as local, \
                    patch('tools.auto_task_daemon.process_path',return_value=str(portable_service.PYTHON)) as path, \
                    patch('urllib.request.urlopen',return_value=BytesIO(b'[]')):
                self.assertTrue(portable_service.ready())
                self.assertFalse(portable_service.ready(101))
                local.return_value = False
                self.assertFalse(portable_service.ready())
                local.return_value = True
                path.return_value = str(Path(folder)/'other.exe')
                self.assertFalse(portable_service.ready())

    @unittest.skipUnless(__import__('sys').platform == 'win32','Windows installer')
    def test_windows_service_handle_can_outlive_lock(self):
        import portable_service
        from unittest.mock import Mock
        busy = PermissionError('in use')
        busy.winerror = 32
        target = Mock()
        target.rename.side_effect = [busy, busy, None]
        with patch('portable_service.time.sleep') as wait:
            portable_service.move_idle_install(target, Path('backup'))
        self.assertEqual(wait.call_count, 2)
        self.assertEqual(target.rename.call_count, 3)

    def test_permanent_replay_survives_reinstall_and_is_visible_to_board(self):
        from tools.serve_battle_status import replay_path,archive_for
        with tempfile.TemporaryDirectory() as temp, patch.dict('os.environ', WOWS_GAME_ROOT=temp):
            game=Path(temp)
            root=game/'bin'/solver.BUILD/'res_mods'/'WoWSAutopilot'
            key='asymmetric-battle-20261213T115027406615Z'
            folder=root/'evidence/telemetry/trials'/key
            folder.mkdir(parents=True)
            with SandboxReplayWriter(folder/REPLAY) as writer:
                writer.write_frame({'capture_id':key,'source_frame':7})
            finalize_archive(folder)
            archive=game/'replays'/'WoWSAutopilot'/(key+'.jsonl.zst')
            archive.parent.mkdir(parents=True)
            archive.write_bytes(b'another replay')
            with self.assertRaises(FileExistsError):
                compact(root,game/'probe',key,set())
            self.assertEqual(archive.read_bytes(),b'another replay')
            archive.unlink()
            self.assertEqual(compact(root,game/'probe',key,set()),1)
            self.assertFalse(folder.exists())
            self.assertEqual(replay_path(key),archive)
            self.assertEqual(archive_for(archive).frame(0)['source_frame'],7)

    def test_setup_warms_both_terrain_views(self):
        from wows_autopilot.alpha_capsule import _gap
        solver.warm_cache()
        self.assertEqual({signature[10].mutable for signature in _gap.signatures},{False,True})

    def test_viewports(self):
        reference=dict(schema=1,mode='binocular',reference_stage_ui=[1920,1080],
                       reference_fov=.138,pixels_per_count=[1.2,.5])
        wide={'mode':'wide','axes':{k:{'radians_per_count':.001} for k in 'xy'}}
        baseline=None
        for w,h,scale in ((1024,768,1),(1280,720,1),(1920,1080,1),(1920,1200,1.25),
                          (2560,1440,1.5),(3440,1440,1.25),(3840,2160,2),(5120,1440,2),(1080,1920,1.5)):
            with self.subTest(client=(w,h),scale=scale):
                stage=(w/scale,h/scale)
                frame={'components':{'global':{'stage':[{'data':dict(width=stage[0],height=stage[1],scale=scale)}]}}}
                validate_stage_client_mapping(frame,SimpleNamespace(width=w,height=h,dpi=144,coordinate_space='physical_client_pixels'))
                angle=frustum_for_stage(stage,.138)
                gx,gy=scope_pixels_per_count(stage,angle,reference)
                self.assertAlmostEqual(gx,1.2*stage[1]/1080)
                self.assertAlmostEqual(gy,.5*stage[1]/1080)
                count=wide_mouse_counts((stage[1]*.1,-stage[1]*.02),stage,math.radians(40)*w/h,wide)
                if baseline is None:baseline=count
                for actual,expected in zip(count,baseline):self.assertAlmostEqual(actual,expected)
