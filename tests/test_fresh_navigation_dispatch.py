"""Offline timing, provenance and exact-shoreline regression coverage."""
from types import SimpleNamespace as NS
from unittest import TestCase
from unittest.mock import Mock, patch

from tests.test_director_training_bridge import observation, public_map
from tests import test_training_scope as fixtures
from wows_autopilot.battle_status import navigation_review
from wows_autopilot.director_training_bridge import DirectorTrainingBridge, DirectorWorker
from wows_autopilot.foundation_replay_bridge import FoundationWorker
from wows_autopilot.observation_expiry import ObservationExpired
from wows_autopilot.tactical_worker import TacticalWorker
from wows_autopilot.terrain_field import TerrainBinding


class FreshNavigationTests(TestCase):
    def test_delayed_camera_tick_is_expiry_not_fatal_and_does_not_poison_next_frame(self):
        tc=fixtures.TrainingScopeTests()
        scope,world,frame,proposal=tc.fixture()
        lease=tc.lease(scope,world,frame,proposal)
        with self.assertRaises(ObservationExpired):
            scope.check(lease,world,frame,action='camera',now_game=100.795,now_monotonic=50.795)
        next_world,next_frame=tc.observation(2,100.51)
        scope.observe(next_world,next_frame,now_game=100.817,now_monotonic=50.817)
        self.assertEqual(scope.max_source_age,.75)

    def test_late_sample_does_not_touch_map_or_worker_state(self):
        bridge=object.__new__(DirectorTrainingBridge)
        bridge.field_report={'proof':'already verified'}
        bridge.field_binding=Mock(source='field')
        bridge.worker=Mock()
        bridge.field_descriptor={'field_id':'rio','sha256':'unchanged'}
        bridge.public_map=public_map()
        args=observation(411,2114.569);args[0].age_seconds=.795
        with self.assertRaises(ObservationExpired):
            bridge.observe(*args)
        bridge.field_binding.observe.assert_not_called()
        bridge.worker.request.assert_not_called()
        self.assertEqual(bridge.field_binding.source,'field')
        self.assertEqual(bridge.field_descriptor['sha256'],'unchanged')

    def test_timeout_rebuilds_only_worker_and_requires_reverified_map(self):
        from pathlib import Path
        root=Path(__file__).resolve().parents[1]
        with patch('wows_autopilot.director_training_bridge.DirectorWorker') as factory, \
                patch('wows_autopilot.foundation_replay_bridge.FoundationWorker'), \
                patch('wows_autopilot.foundation_replay_bridge.FoundationReplayBridge.observe',side_effect=TimeoutError):
            previous,replacement=(Mock(steering_context=None,trained_target=None,line_layout=None) for _ in range(2))
            factory.side_effect=[previous,replacement]
            bridge=DirectorTrainingBridge(root,public_map(),offline_terrain_report={'bound':True})
            bridge.field_binding=Mock(source='field')
            bridge.field_binding.observe.return_value='field'
            bridge.field_descriptor={'field_id':'verified terrain'}
            with self.assertRaises(TimeoutError):bridge.observe(*observation(411,2114.569))
            self.assertIs(bridge.worker,replacement)
            self.assertTrue(factory.call_args.kwargs['offline_field'])
            self.assertIsNone(bridge.field_descriptor)
            self.assertEqual(bridge.field_binding.source,'field')
            bridge.field_binding.reject.assert_not_called()
            with patch('wows_autopilot.terrain_field.export_worker_field',return_value={'field_id':'verified terrain'}) as export:
                factory.side_effect=None
                with self.assertRaises(TimeoutError):bridge.observe(*observation(413,2115.599))
                export.assert_called_once()
                self.assertEqual(replacement.terrain_packet['source'],'field')

    def test_wrong_worker_receipt_is_not_replayed_on_a_proxy(self):
        worker=object.__new__(DirectorWorker)
        names=('motion_bundle','carrier_search','execution_feedback','secondary_hit_at','trained_target',
               'observed_torpedoes','unresolved_torpedoes','line_layout')
        for key in names:setattr(worker,key,None)
        worker.public_map=public_map()
        worker.binding=TerrainBinding(source='field',field_id='real')
        proposal={'status':'planning_proposal','strategy':{'terrainModel':{'source':'proxy','sequence':412}}}
        with patch.object(FoundationWorker,'request',return_value=proposal) as request:
            with self.assertRaisesRegex(ValueError,'field bindings differ'):
                worker.request({'sequence':412,'map':{}})
            request.assert_called_once()
            self.assertNotIn('retryProxySequence',request.call_args.args[0])
        self.assertEqual(worker.binding.source,'unavailable')

    def test_telemetry_records_bound_source_separately_from_current_frame(self):
        model={'source':'field','field_id':'verified','sequence':411}
        report=navigation_review({'sourceSequence':411,'strategy':{'terrainModel':model}},None,412)
        self.assertEqual(report['terrain'],model)

    def test_protected_turn_audit_preserves_actual_evasion_steering_separately(self):
        prior={'gear':4,'heading':153.1,'exposure':14.5,'target':'cruiser'}
        alt={'gear':4,'heading':334.8,'exposure':0,'target':'cruiser'}
        turn=dict(threat='other_bb',horizon=20,viable=3,avoided=prior,alternative=alt)
        applied={'gear':3,'rudder':1}
        proposal=dict(sourceSequence=482,strategy=dict(turnExposure=turn),
                      execution=dict(steeringProposal=applied,torpedoEvasion=dict(state='committed')))
        receipt=navigation_review(proposal,None,483)
        self.assertEqual(receipt['turn_exposure'],turn)
        self.assertEqual(receipt['evasion'],'committed')
        self.assertEqual(receipt['selected'],applied)
        self.assertNotIn('turn_exposure',navigation_review({'sourceSequence':483},None,483))

    def test_worker_uses_its_own_sequence_and_separates_compute_from_poll_delay(self):
        now=[10.]
        def work(*a,**kw):
            now[0]+=.2
            raise ObservationExpired('late input')
        w=TacticalWorker(NS(prepare=work),clock=lambda:now[0])
        try:
            self.assertTrue(w.submit({'sequence':411},now[0]))
            self.assertIsInstance(w.future.exception(timeout=2),ObservationExpired)
            now[0]+=.07
            with self.assertRaises(ObservationExpired):w.poll()
            self.assertEqual(w.last_timing,dict(source_frame=411,copy_ms=0,queue_ms=0,planning_ms=200,poll_ms=70))
            self.assertIsNone(w.future)
        finally:w.close()
