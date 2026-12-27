"""The early receipt is a full observed frame, never permission to send a key."""
import json
from pathlib import Path
import tempfile
import unittest
from types import SimpleNamespace as NS
from unittest.mock import patch
from tests import test_telemetry_probe as probe
from tests.test_navigation_validation import world, frame, arena
from wows_autopilot.control_rollout import Controls, MotionState, MotionParameters
from wows_autopilot.navigation_validation import validate_navigation


class CruiseTransitionTests(unittest.TestCase):
    def test_transit_receipt_can_drive_controls_but_not_rerank_old_water_when_it_ages(self):
        from dataclasses import replace
        from wows_autopilot.combat_runtime import CombatRuntime
        prev=world()
        latest=replace(prev,sequence=prev.sequence+1,game_clock=prev.game_clock+.26)
        line=dict(task='advance_current_line',account=dict(currentlyVisible=0,lastSeen=0))
        dec=dict(world=prev,navigation={},foundation=dict(proposal=dict(strategy=dict(engagementLine=line))))
        state=NS(decision=dec,world=latest,controller=NS(independent_controls=True),
                 frame=dict(probe_sampling=dict(cruise_transition={'number':1})),
                 training_gate=NS(current=lambda d:d is dec))
        hold=CombatRuntime._receipt_only_until_regular_plan
        self.assertTrue(hold(state,100.28))
        self.assertTrue(hold(state,100.58))
        state.frame['visible_torpedoes']=[{}]
        self.assertFalse(hold(state,100.58))
        state.frame.pop('visible_torpedoes')
        state.world=replace(latest,game_clock=100.52)
        self.assertFalse(hold(state,100.58))
        state.world=latest
        line['account']['currentlyVisible']=1
        self.assertFalse(hold(state,100.32))
        line['account']['currentlyVisible']=0
        state.training_gate.current=lambda d:False
        self.assertFalse(hold(state,100.32))

    def test_only_a_new_valid_hud_detent_wakes_a_full_bounded_snapshot(self):
        gear=NS(type=0,state=0,value=0.)
        rudder=NS(type=1,state=0,value=0.)
        class Row:
            def __init__(self,i,d):self.id=i;self.d=d
            def __getitem__(self,name):return self.d
        rows=[Row(1,gear),Row(2,rudder)]
        hub=NS(getEntityCollections=lambda k:rows if k=='cruise' else [],getSingleEntity=lambda k:None)
        with tempfile.TemporaryDirectory() as folder,patch('time.monotonic',lambda:0.):
            config={'revision':'q','enable_projection_queries':True,'enable_fast_projection':True,
                    'cruise_transition_samples':2,
                    'capture_limits':{'purpose':'asymmetric_battle','wall_seconds':2100,'samples':4200,'id':'q'}}
            (Path(folder)/'fields.json').write_text(json.dumps(config))
            s=probe.TelemetryProbeTests().load(folder,NS(isBattleStarted=lambda:True),hub,NS(cruise='cruise'))
            self.assertTrue(s['ALIVE'][0])
            now=[100.]
            s['utils'].getTimeFromGameStart=lambda:now[0]
            s['LAST_TICK'][0]=100.
            s['fast_projection_tick']=lambda t:None
            def tick(t):
                now[0]=t;s['tick']()
                return json.loads((Path(folder)/'snapshot.json').read_bytes())
            self.assertEqual(tick(100.26)['sequence'],1)
            gear.state=1;rudder.state=-1
            a=tick(100.32)
            self.assertEqual(a['sequence'],2)
            self.assertEqual(a['probe_sampling']['cruise_transition'],dict(previous=[0,0],current=[1,-1],number=1))
            self.assertEqual(a['components']['global']['cruise'][1]['data']['state'],-1)
            self.assertEqual(tick(100.6)['sequence'],2)
            gear.state=2
            self.assertEqual(tick(100.66)['sequence'],3)
            s['configure_helm_samples'](dict(config,cruise_transition_samples=380))
            gear.state=3
            self.assertEqual(tick(100.95)['sequence'],3)
            a=tick(101.2)
            self.assertEqual(a['sequence'],4)
            self.assertNotIn('cruise_transition',a['probe_sampling'])
            self.assertEqual(s['CAPTURE_SAMPLES'][0],4)
            s['reset_capture_state']()
            self.assertIsNone(s['HELM_SAMPLING'][0])

    def test_duplicate_missing_bad_or_nonbattle_evidence_does_not_wake_probe(self):
        with tempfile.TemporaryDirectory() as folder:
            s=probe.TelemetryProbeTests().load(folder)
            r={'type':0,'state':1};q={'type':1,'state':0}
            for data in ([],[r],[r,q,r],[r,q,dict(q,state=2)],[r,dict(q,state=3)],[r,dict(q,state=True)]):
                self.assertIsNone(s['cruise_pair'](data))
            s['configure_helm_samples']({'cruise_transition_samples':480})
            self.assertFalse(s['changed_cruise'](100.3))
            self.assertIsNone(s['HELM_SAMPLING'][0])

    def test_higher_cadence_adds_an_early_path_without_replacing_delayed_paths(self):
        w=world()
        def check(enable,desired):
            sample=frame(w)
            if enable:sample['probe_sampling']={'cruise_transition_enabled':True}
            return validate_navigation(w,sample,MotionState(-100,-100,180,30,.7,0,0),desired,
                MotionParameters(),arena(),(),100.,parallel_helm={'issue':['w','e'],'steps':['w','e']})
        slow=check(False,Controls(4,2));fast=check(True,Controls(4,2))
        self.assertTrue(fast['allowed'])
        self.assertEqual([t for t in fast['trajectories']if t['mode']!='parallel_early_ack'],slow['trajectories'])
        by={t['mode']:t['points']for t in fast['trajectories']}
        self.assertGreater(by['parallel_early_ack'][-1]['north'],by['parallel_convergence'][-1]['north'])
        self.assertFalse(any(t['mode']=='parallel_early_ack' for t in check(True,Controls(1,1))['trajectories']))
