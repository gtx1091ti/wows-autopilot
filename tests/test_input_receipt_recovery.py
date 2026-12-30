"""Recovery of observed failures in the three Dec 28 support captures. No OS input."""
from types import SimpleNamespace as NS
from unittest import TestCase
from unittest.mock import Mock, patch
from tests.test_cruiser_he import frame
from wows_autopilot.combat_runtime import CombatRuntime
from wows_autopilot.control_feedback import ParallelHelmFeedback, Controls
from wows_autopilot.main_ammunition import MainHESelection
from wows_autopilot.ship_identity import NAPOLI, NAPOLI_B, LATOUCHE_TREVILLE


class MainSelectionRecoveryTests(TestCase):
    def test_spent_opening_pairs_recover_only_on_later_observed_response(self):
        for ship in (NAPOLI,NAPOLI_B,LATOUCHE_TREVILLE):
            for last,confirmed in ((17,24),(17,23)):
                with self.subTest(ship=ship,confirmed=confirmed):
                    selection=MainHESelection(ship)
                    keys=[];events=[]
                    def call(n,t,ack=None,*,allowed=True,shell='AP',mode=0,budget=None):
                        return selection.update(frame(ship,shell,n,mode),{'state':'decoded_ui_observation'},t,
                            may_press=allowed,send=keys.append,events=events,helm_ack_frame=ack,
                            budget=6-len(keys) if budget is None else budget)
                    for n,t in ((12,0.),(13,.16),(16,2.3),(last,2.48)):
                        self.assertFalse(call(n,t))
                    for stale in (None,-1,last,confirmed+3,True):
                        self.assertFalse(call(confirmed-1,5.,stale))
                    self.assertFalse(call(confirmed,5.,confirmed,allowed=False))
                    self.assertFalse(call(confirmed,5.,confirmed,budget=1))
                    self.assertFalse(call(confirmed,5.,confirmed,mode=1))
                    self.assertEqual(keys,[1,2,1,2])
                    self.assertFalse(call(confirmed,5.,confirmed))
                    self.assertFalse(call(confirmed,5.13,confirmed))
                    self.assertEqual(keys,[1,2]*3)
                    self.assertEqual(sum(e['kind']=='main_shell_recovery' for e in events),1)
                    self.assertFalse(call(confirmed,5.2,confirmed,shell='HE'))
                    self.assertFalse(call(100,40.,99,budget=6))
                    self.assertEqual(len(keys),6)
                    self.assertTrue(call(101,41.,100,shell='HE'))
                    self.assertEqual(len(keys),6)

    def test_already_confirmed_shell_consumes_no_recovery_budget(self):
        selection=MainHESelection(LATOUCHE_TREVILLE)
        for n in range(14,200):
            self.assertTrue(selection.update(frame(LATOUCHE_TREVILLE,'HE',n),
                {'state':'decoded_ui_observation'},n*.5,may_press=True,events=[],send=self.fail,
                helm_ack_frame=n,budget=6))


class StalledHelmTests(TestCase):
    def setUp(self):
        self.fb=ParallelHelmFeedback()
        self.base=Controls(4,0)
        self.fb.submitted('w',Controls(3,0),self.base,111,170.)
        self.fb.acknowledge(self.base,112,170.5)
        self.io=Mock()
        self.io.raw.operator_control=None
        self.io.raw.backend.refresh_game_activation.return_value=dict(attempted=True)
        self.guard=Mock(return_value=True)
        self.camera=dict(observing=False,isAnimating=False,isTactical=False,observedShipId=8)
        self.own=NS(own=True,hp=30000.,alive=True)
        self.rt=NS(activation_guard=self.guard,training_gate=Mock(),allow_navigation=True,
            controller=NS(feedback=self.fb),_stall_recoveries=0,_stalled_at_ack=None,
            world=NS(ships=[self.own],sequence=177,jammed_axes=(),damaged_axes=(),age_seconds=.1),
            frame=dict(own_ship=dict(status=dict(vehicle_id=8)),components={'global':{'camera':[dict(data=self.camera)]}}),
            _operator_helm_only=False,_operator_return=None,input_handoff=None,_own_view=CombatRuntime._own_view,
            decision=dict(state='engage'),events=[],identity=('s',1,177),suspend_inputs=Mock())

    def cycle(self):
        return CombatRuntime._restore_stalled_controls(self.rt,self.io)

    def misses(self):
        # 51_GREECE, time starts at the actual observed q down receipts.
        for n,t in ((163,196.689),(170,200.184)):
            self.fb.submitted('q',self.base,Controls(4,-2),n,t)
            for i in range(1,7):
                for _ in range(2):self.fb.acknowledge(self.base,n+i,t+.51*i)
            self.assertEqual(self.fb.unanswered['rudder']['unchanged_frames'],6)
            if n==163:self.assertFalse(self.cycle())

    def test_guarded_reactivation_drops_old_lease_and_does_not_replay(self):
        self.misses()
        self.assertEqual(self.fb.last_helm_ack_frame,112)
        self.assertTrue(self.cycle())
        self.assertEqual(self.rt._discard_through_sequence,177)
        self.assertIsNone(self.rt.decision)
        self.rt.training_gate.discard_decision.assert_called_once_with()
        self.assertEqual(self.rt.events[0]['missed']['rudder']['misses'],2)
        self.rt.decision=dict(state='engage')
        self.assertFalse(self.cycle())
        self.io.raw.backend.refresh_game_activation.assert_called_once_with()
        self.io.helm_pulses.assert_not_called()

    def test_camera_guard_handoff_and_damage_are_not_implicit_consent(self):
        self.misses()
        for obj,name,value in ((self.rt,'input_handoff',{}),(self.rt,'_operator_helm_only',True),
                (self.rt,'_operator_return',177),(self.own,'alive',False),(self.rt.world,'age_seconds',2.),
                (self.rt.world,'jammed_axes',('rudder',)),(self.rt.world,'damaged_axes',('telegraph',)),
                (self.rt,'_stall_recoveries',2)):
            with patch.object(obj,name,value):
                self.assertFalse(self.cycle())
        for item in (dict(observing=True),dict(observedShipId=18),dict(isAnimating=True),dict(isTactical=True)):
            with patch.dict(self.camera,item):self.assertFalse(self.cycle())
        self.guard.return_value=False
        self.assertFalse(self.cycle())
        self.rt.suspend_inputs.assert_not_called()
        self.io.raw.backend.refresh_game_activation.assert_not_called()

    def test_operator_toggle_while_releasing_inputs_cancels_window_action(self):
        self.misses()
        control=self.io.raw.operator_control=Mock()
        self.io.raw.operator_epoch=4
        control.ownership.return_value=(False,5)
        self.assertFalse(self.cycle())
        control.ownership.side_effect=[(False,4),(True,5)]
        self.assertTrue(self.cycle())
        self.io.raw.backend.refresh_game_activation.assert_not_called()

    def test_no_two_misses_from_duplicate_or_jammed_observations(self):
        self.fb.submitted('s',self.base,Controls(2,0),163,196.)
        for _ in range(20):self.fb.acknowledge(self.base,164,196.5)
        self.fb.acknowledge(self.base,170,199.3)
        self.assertFalse(self.fb.unanswered)
        self.fb.submitted('s',self.base,Controls(2,0),171,200.)
        for i in range(1,10):self.fb.acknowledge(self.base,171+i,200.+i*.5,('telegraph',))
        self.assertFalse(self.fb.unanswered)
        self.assertEqual(self.fb.last_helm_ack_frame,112)

    def test_any_real_response_cancels_global_stall_without_confirming_other_axis(self):
        self.misses()
        self.fb.submitted('s',self.base,Controls(3,0),177,204.)
        self.fb.acknowledge(Controls(3,0),178,204.5)
        self.assertFalse(self.cycle())
        self.assertFalse(self.fb.unanswered)
        self.assertEqual(self.fb.last_helm_ack_frame,178)
        self.fb.forget_activation_evidence()
        self.assertEqual(self.fb.last_helm_ack_frame,-1)

    def test_late_change_or_gap_clears_misses(self):
        self.misses()
        self.fb.acknowledge(Controls(4,-1),177,204.)
        self.assertFalse(self.fb.unanswered)
        self.setUp();self.misses()
        self.fb.acknowledge(self.base,201,220.)
        self.assertFalse(self.fb.unanswered)
