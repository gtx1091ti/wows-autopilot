import unittest
from types import SimpleNamespace as N
from wows_autopilot.enemy_hypotheses import EnemyBounds,predict
from wows_autopilot.exit_evaluation import evaluate_exit

class EnemyHypothesisTests(unittest.TestCase):
    def setUp(self):
        self.bounds=EnemyBounds(.1,.001,.002,2,.25,'explicit synthetic test bounds')
        self.enemy={'id':'e','kind':'Battleship','x':0,'north':15,'vx':0,'vn':-.05}
        self.own=[(i*.5,N(x=0,north=0,heading_deg=0,rudder_fraction=0,yaw_rate_deg_s=0)) for i in range(1,181)]

    def test_maintain_preserves_observed_velocity(self):
        path=predict(self.enemy,self.own,'maintain',self.bounds)
        self.assertAlmostEqual(path['path'][-1]['north'],10.5)
        self.assertIsNone(path['probability'])

    def test_closing_hypothesis_respects_speed_limit(self):
        path=predict(self.enemy,self.own,'close_distance',self.bounds)['path']
        self.assertTrue(all(p['speed_km_s']<=.1+1e-9 for p in path))

    def test_finite_exit_report_never_claims_global_safety(self):
        report=evaluate_exit(self.own,[self.enemy],{'e':self.bounds})
        self.assertFalse(report['guaranteed_safe']);self.assertFalse(report['exit_supported_in_tested_branches'])
        self.assertEqual(len(report['branches']),6)

    def test_unknown_heading_does_not_invent_turn_direction(self):
        with self.assertRaises(ValueError):predict(dict(self.enemy,vx=0,vn=0),self.own,'turn_port',self.bounds)
