import unittest
from types import SimpleNamespace as N
from wows_autopilot.torpedo_tracking import TorpedoTracker
from wows_autopilot.control_rollout import ControlRolloutPlanner,MotionState,Controls

class TorpedoTests(unittest.TestCase):
    def setUp(self):
        self.tracker=TorpedoTracker()
        self.w=N(source_session='s',battle_serial=1,map_name='rectangular',native_unit_km=.03,game_clock=0,
                 ships=[N(own=True,team_id=0,native_xz=(10,20),map_xy=(.5,.5))])
        self.f={'game_version':'v','visible_torpedoes':[{'uiId':2,'shotId':3,'ownerTeamId':1,'position':{'x':20,'z':30}}]}

    def test_scale_velocity_and_loss(self):
        first=self.tracker.update(self.w,self.f,50,30)[0]
        self.assertAlmostEqual(first['x'],25.3);self.assertAlmostEqual(first['north'],15.3)
        self.assertFalse(first['velocity_known'])
        self.w.game_clock=1;self.f['visible_torpedoes'][0]['position']['x']=25
        second=self.tracker.update(self.w,self.f,50,30)[0]
        self.assertAlmostEqual(second['vx'],.15)
        self.f['visible_torpedoes']=[];self.w.game_clock=2
        self.assertEqual(self.tracker.update(self.w,self.f,50,30),[])
        self.assertEqual(self.tracker.history,{})

    def test_noisy_short_tick_remains_a_position_hazard_without_losing_the_other_tracks(self):
        # Same interval as Sea of Hope source 378. Positions are a
        # synthetic reproduction of the two different input envelopes.
        fast=self.f['visible_torpedoes'][0]
        fast['type']='normal'
        clean=dict(fast,uiId=4,position=dict(fast['position']))
        self.f['visible_torpedoes'].append(clean)
        self.tracker.update(self.w,self.f,50,30)
        self.w.game_clock=.2645
        fast['position']['x']+=4.2
        clean['position']['x']+=1.4
        spike,other=self.tracker.update(self.w,self.f,50,30)
        self.assertFalse(spike['velocity_known'])
        self.assertIsNone(spike['vx'])
        self.assertIsNone(spike['vn'])
        self.assertEqual(spike['observations'],1)
        self.assertAlmostEqual(spike['x'],25.426)
        self.assertGreaterEqual(spike['uncertainty_km'],.05)
        self.assertTrue(other['velocity_known'])
        self.assertAlmostEqual(other['vx'],.042/.2645)
        self.w.game_clock+=.5
        fast['position']['x']+=3
        clean['position']['x']+=2.65
        fixed,other=self.tracker.update(self.w,self.f,50,30)
        self.assertTrue(fixed['velocity_known'])
        self.assertAlmostEqual(fixed['vx'],.18)
        self.assertEqual(other['observations'],3)

    def test_frozen_contact_cannot_turn_into_a_decoy_at_one_third_speed(self):
        # Normal torpedo 119, 28_naval_mission, seq 845-849. Keep its
        # measured speed through two repeated impact positions.
        torp=self.f['visible_torpedoes'][0]
        torp['type']='normal'
        track=[]
        for i,(x,n) in enumerate([(9.0194,-15.2634),(9.0781,-15.3284),(9.1390,-15.3958),
                                  (9.1418,-15.3989),(9.1418,-15.3989)]):
            self.w.game_clock=i*.51
            torp['position']={'x':x/.03,'z':n/.03}
            track.append(self.tracker.update(self.w,self.f,50,30)[0])
        self.assertAlmostEqual(track[-1]['vx'],track[2]['vx'])
        self.assertAlmostEqual(track[-1]['vn'],track[2]['vn'])
        self.assertGreater(track[-1]['uncertainty_km'],track[2]['uncertainty_km'])
        self.assertAlmostEqual(track[-1]['x'],25.+9.1418-.3)
        self.w.game_clock=3
        self.f['visible_torpedoes']=[]
        self.assertEqual(self.tracker.update(self.w,self.f,50,30),[])
        self.assertFalse(self.tracker.history)

    def test_no_frozen_inference_for_a_new_or_resumed_track(self):
        torp=self.f['visible_torpedoes'][0]
        torp['type']='normal'
        for t,x in [(0,20),(.5,20),(1,20),(1.5,22.5),(2,25),(2.5,27.5),(3,30)]:
            self.w.game_clock=t
            torp['position']['x']=x
            result=self.tracker.update(self.w,self.f,50,30)[0]
            if t==0:self.assertFalse(result['velocity_known'])
            if t==1:self.assertEqual(result['vx'],0)
        self.assertAlmostEqual(result['vx'],.15)

    def test_friendly_torpedoes_are_not_hostile_tracks(self):
        self.f['visible_torpedoes'][0]['ownerTeamId']=0
        self.assertEqual(self.tracker.update(self.w,self.f,50,30),[])

    def test_trajectory_intersection_is_scored(self):
        torp={'x':0,'north':1.5,'vx':0,'vn':-.15,'velocity_known':True,'uncertainty_km':.05}
        d=ControlRolloutPlanner().decide(MotionState(0,0,0,0,0,0),Controls(0,0),(0,10),
                                        control_domain=(Controls(0,0),),torpedoes=(torp,))
        self.assertGreater(d['risks']['torpedo'],0)
