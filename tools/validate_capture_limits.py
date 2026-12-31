"""Run the pending probe only with fake APIs/clocks in temporary directories."""
import hashlib,json,sys,unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT));sys.path.insert(0,str(ROOT/'tests'))
from test_telemetry_probe import TelemetryProbeTests
from test_projection_probe import ProjectionProbeTests
from test_direct_motion_probe import DirectMotionProbeTests
from test_full_battle_capture import FullBattleCaptureTests
from test_asymmetric_capture import AsymmetricCaptureTests
from test_battle_journal_probe import JournalProbeTests
from test_projection_map_probe import ProjectionMapProbeTests
from test_projection_handover import ProjectionHandoverTests
from test_own_weapon_ranges import OwnRangeProbeTests
from test_probe_feedback_events import ProbeFeedbackTests
from test_marker_probe import MarkerProbeTests
from test_carrier_search import AirMarkerTests
from test_knife_cycle import ProbeTests as KnifeProbeTests
from test_cruise_transition import CruiseTransitionTests
from test_knife_depth import DepthProbeTests

def main():
    names=[name for name in unittest.defaultTestLoader.getTestCaseNames(TelemetryProbeTests)
           if any(part in name for part in ('capture','active_limits','wall_deadline','sample_cap','sampling_starts','slow_collection','invalid_limits','full_trial'))]
    suite=unittest.TestSuite(TelemetryProbeTests(name) for name in names)
    suite.addTest(ProjectionProbeTests('test_static_lab_capture_has_explicit_300_second_bound_and_cannot_escalate_active_trial'))
    suite.addTest(ProjectionProbeTests('test_moving_lab_fast_channel_stops_at_same_wall_deadline'))
    suite.addTest(ProjectionProbeTests('test_fast_projection_does_not_resample_full_battle_and_honors_pause'))
    suite.addTests(unittest.defaultTestLoader.loadTestsFromTestCase(DirectMotionProbeTests))
    suite.addTests(unittest.defaultTestLoader.loadTestsFromTestCase(FullBattleCaptureTests))
    added_cases=(AsymmetricCaptureTests,JournalProbeTests,ProjectionMapProbeTests,ProjectionHandoverTests,OwnRangeProbeTests,ProbeFeedbackTests,
                 MarkerProbeTests,AirMarkerTests,KnifeProbeTests,CruiseTransitionTests,DepthProbeTests)
    for case in added_cases:suite.addTests(unittest.defaultTestLoader.loadTestsFromTestCase(case))
    result=unittest.TextTestRunner(verbosity=1).run(suite)
    report={'source_sha256':hashlib.sha256((ROOT/'sandbox/TelemetryProbe/Main.py').read_bytes()).hexdigest(),
            'mock_clock_and_api_only':True,'live_verified':False,'tests':names,'tests_run':result.testsRun,
            'failures':len(result.failures),'errors':len(result.errors),'passed':result.wasSuccessful(),
            'max_wall_seconds_from_first_active_battle_sample':90,'max_samples':180,
            'explicit_static_aim_lab_limits':{'wall_seconds':300,'samples':600},
            'explicit_moving_aim_lab_limits':{'wall_seconds':300,'samples':600},
            'explicit_full_battle_training_limits':{'wall_seconds':900,'samples':1800},
            'explicit_asymmetric_battle_limits':{'wall_seconds':2100,'samples':4200},
            'additional_fake_api_test_cases':{case.__name__:unittest.defaultTestLoader.getTestCaseNames(case) for case in added_cases},
            'full_battle_profile_tests':unittest.defaultTestLoader.getTestCaseNames(FullBattleCaptureTests),
            'profile_binding_helper_sha256':hashlib.sha256((ROOT/'wows_autopilot/training_profile.py').read_bytes()).hexdigest(),
            'game_inputs_sent':0,'deployed':False,
            'limitations':['clock availability inside the actual client still needs validation',
                           'an in-flight blocked game API cannot be forcibly interrupted by its own callback',
                           'limits are checked before sampling and again before publishing; expired frames are discarded']}
    (ROOT/'output/probe-capture-limit-validation.json').write_text(json.dumps(report,indent=2))
    print(json.dumps({k:v for k,v in report.items() if k!='tests'},indent=2))
    if not result.wasSuccessful():raise SystemExit(1)

if __name__=='__main__':main()
