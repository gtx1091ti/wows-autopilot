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

    def test_friendly_torpedoes_are_not_hostile_tracks(self):
        self.f['visible_torpedoes'][0]['ownerTeamId']=0
        self.assertEqual(self.tracker.update(self.w,self.f,50,30),[])

    def test_trajectory_intersection_is_scored(self):
        torp={'x':0,'north':1.5,'vx':0,'vn':-.15,'velocity_known':True,'uncertainty_km':.05}
        d=ControlRolloutPlanner().decide(MotionState(0,0,0,0,0,0),Controls(0,0),(0,10),
                                        control_domain=(Controls(0,0),),torpedoes=(torp,))
        self.assertGreater(d['risks']['torpedo'],0)
