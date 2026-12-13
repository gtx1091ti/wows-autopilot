import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from tools import install_telemetry_probe as installer
from wows_autopilot.runtime_paths import BUILD,game_executable,probe_directory,reviewed_evidence


class VmRuntimeTests(unittest.TestCase):
    def test_guest_install_and_binding_share_one_build(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ,{'WOWS_GAME_ROOT':tmp}):
            self.assertEqual(game_executable(),Path(tmp)/'bin'/BUILD/'bin64/WorldOfWarships64.exe')
            self.assertEqual(probe_directory(),Path(tmp)/'bin'/BUILD/'res_mods/PnFMods/TelemetryProbe')

    def test_legacy_evidence_is_local_and_rejects_escape(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            result=reviewed_evidence(root,'D:/code/wows_autopilot/evidence/telemetry/trials/sample/frames.jsonl')
            self.assertEqual(result,root.resolve()/'evidence/telemetry/trials/sample/frames.jsonl')
            for name in ('../outside','evidence/telemetry/../../outside','X:/other/evidence/telemetry/frames.jsonl'):
                with self.subTest(name=name),self.assertRaises(ValueError):reviewed_evidence(root,name)

    def test_fresh_guest_probe_waits_for_an_explicit_stage(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)/'guest solver';probe=root/'sandbox/TelemetryProbe'
            probe.mkdir(parents=True);(root/'output').mkdir()
            (probe/'Main.py').write_text('pass')
            (probe/'fields.json').write_text('{}')
            game=Path(tmp)/'guest game';build=game/'bin'/BUILD
            (build/'bin64').mkdir(parents=True);(build/'bin64/WorldOfWarships64.exe').touch()
            (build/'res_mods').mkdir();(build/'res_mods/PnFModsLoader.py').touch()
            with patch.object(installer,'ROOT',root),patch('sys.argv',['install','--game',str(game),'--build',BUILD,'--start-paused']):
                installer.main()
                installed=build/'res_mods/PnFMods/TelemetryProbe'
                self.assertTrue((installed/'pause.json').is_file())
                self.assertTrue(json.loads((installed/'fields.json').read_bytes())['enable_event_rearm'])
                self.assertFalse((installed/'paused-status.json').exists())
                with self.assertRaises(RuntimeError):installer.main()
