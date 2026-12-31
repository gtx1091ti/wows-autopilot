"""A READY sample is not a shot acknowledgement; a lost acknowledgement must not block a battle."""
import unittest
from types import SimpleNamespace as NS
from tests.test_main_fire_policy import ui_for, proposal
from wows_autopilot.main_weapon_executor import MainWeaponExecutor
from wows_autopilot.reload_view_cycle import ReloadViewCycle


def request(number=1, ids=(0, 256), at=100., balanced=True):
    return dict(number=number, context=('s',1), input_inserted=True, input_game_clock=at,
                last_input_game_clock=at+.08, flight_time_s=5., fire_mode='salvo',
                aimed_ready_guns_before=list(ids), loaded_guns_before=list(ids), check={'frame':5},
                gun_states_before={str(i):'READY' for i in ids},
                gun_reload_feedback={str(i):{'reload_transition_verified':False} for i in ids},
                input_progress=dict(mouse_downs_confirmed=2,mouse_ups_confirmed=2,completed_clicks=2,
                                    release_outcome_unverified=not balanced,transport_outcome_unverified=False))


class FireReceiptTests(unittest.TestCase):
    def setUp(self):
        self.actor=MainWeaponExecutor(None)
        self.actor.synchronize(('s',1,9),100.)
        self.shot=request()
        self.actor._register_inflight(self.shot)

    def observe(self, frame, now, loaded=(0,256), target=9):
        ui=ui_for(frame,now,loaded=loaded)
        world=NS(source_session='s', battle_serial=1, sequence=frame, game_clock=now, own_id=33)
        return self.actor.refresh_fire_policy(proposal(frame,now,target),world,ui,now,
                                              target_id=target,order_expires_at=now+1)

    def test_balanced_partial_input_and_independent_reload_can_free_unfired_mount(self):
        self.shot.update(input_partial=True,requested_clicks=2)
        self.shot['input_progress'].update(completed_clicks=1,mouse_downs_confirmed=1,mouse_ups_confirmed=1)
        self.observe(6,100.2,loaded=(256,))
        self.assertNotIn('ready_without_reload',self.shot)
        self.observe(7,100.6,loaded=(256,))
        self.assertEqual(set(self.shot['ready_without_reload']),{'256'})
        self.assertFalse(self.shot['gun_reload_feedback']['256']['reload_transition_verified'])
        self.assertFalse(self.actor._fire_observation_pending)
        self.assertIsNone(self.actor.candidate)

    def test_partial_progress_without_a_matching_reload_remains_blocked(self):
        self.shot.update(input_partial=True,requested_clicks=2)
        self.shot['input_progress'].update(completed_clicks=1,mouse_downs_confirmed=1,mouse_ups_confirmed=1)
        self.observe(6,100.2)
        self.observe(7,100.6)
        self.assertNotIn('ready_without_reload',self.shot)

    def test_steady_new_frames_after_no_edge_release_only_the_reservation(self):
        for i in range(4):
            self.assertFalse(self.observe(6+i,100.25+.5*i)['may_prepare_final'])
        self.assertEqual(self.observe(10,102.25,target=10)['ready_aligned_gun_ids'],[0,256])
        self.assertEqual(self.shot['ready_without_reload'].keys(),{'0','256'})
        self.assertFalse(self.actor._fire_observation_pending)
        self.assertEqual(self.actor.inflight_shots,(self.shot,))
        self.assertIsNone(self.actor.candidate)
        self.assertEqual(self.actor.checks,[])
        ui=ui_for(11,103.,loaded=())
        self.actor._observe_reload_feedback(self.shot,ui,NS(sequence=11,game_clock=103.))
        self.assertFalse(self.shot['reload_transition_verified'])

    def test_guns_wait_independently_and_spares_do_not_wait(self):
        self.assertEqual(self.observe(6,100.6,(256,512))['ready_aligned_gun_ids'],[512])
        self.assertEqual(self.actor._fire_observation_pending[1]['gun_ids'],{256})
        self.assertEqual(self.observe(7,101.,(512,))['ready_aligned_gun_ids'],[512])
        self.assertFalse(self.actor._fire_observation_pending)
        self.assertNotIn('ready_without_reload',self.shot)

    def test_unchanged_sample_gap_or_stale_feedback_does_not_clear(self):
        for j in range(10):
            self.actor._acknowledge_fired_guns(ui_for(6,100.6+.4*j),100.6+.4*j)
        self.assertFalse(self.observe(7,108.)['may_prepare_final'])
        self.actor._acknowledge_fired_guns(dict(ui_for(8,108.5),context='other/2'),108.5)
        self.actor._acknowledge_fired_guns(ui_for(9,109.),110.5)
        self.assertFalse(self.observe(10,111.)['may_prepare_final'])
        self.assertNotIn('ready_without_reload',self.shot)

    def test_rejected_input_release_does_not_get_timeout_recovery(self):
        shot=request(2,(512,),100.,balanced=False)
        self.actor._register_inflight(shot)
        for j in range(12):self.observe(6+j,100.5+.5*j,(0,256,512))
        self.assertEqual(self.actor._fire_observation_pending[2]['gun_ids'],{512})
        self.assertNotIn('ready_without_reload',shot)

    def test_second_unacknowledged_attempt_waits_longer_and_real_reload_resets(self):
        for j in range(5):self.observe(6+j,100.5+.5*j)
        self.assertFalse(self.actor._fire_observation_pending)
        self.actor._register_inflight(request(2,at=103.))
        for j in range(6):self.assertFalse(self.observe(20+j,103.5+.5*j)['may_prepare_final'])
        self.observe(27,106.6,())
        self.assertFalse(self.actor._fire_observation_pending)
        self.assertFalse(self.actor._unacknowledged_inputs)

    def test_camera_cycle_uses_unfired_receipt_without_bypassing_fire_policy(self):
        c=ReloadViewCycle(27.,7.)
        for j in range(5):
            n,t=6+j,100.25+.5*j
            world=NS(source_session='s',battle_serial=1,sequence=n,game_clock=t,own_id=1)
            self.observe(n,t)
            c.observe_shots([self.shot],world,t)
            view=c.observe(world,ui_for(n,t,loaded=(0,256)),t)
            self.assertEqual(j<4,view['wide_reload'])
            self.assertFalse(view['weapon_release_authorized'])
        self.assertEqual(view['reason'],'ready_without_reload')
        self.assertEqual(c.durations,[])
