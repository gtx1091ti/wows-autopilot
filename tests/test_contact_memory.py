import unittest
from math import isinf
from wows_autopilot.contact_memory import ContactMemory,contact_region,contact_geometry
from wows_autopilot.control_rollout import MotionState,Controls,ControlRolloutPlanner
from wows_autopilot.engagement import evaluate_trajectory,defensive_orientations


class ContactMemoryTests(unittest.TestCase):
    def setUp(self):
        self.memory=ContactMemory(.1,.05)
        self.contact={'id':7,'kind':'Battleship','x':0,'north':10,'vx':0,'vn':-.05,'velocity_known':True,
                      'line_of_fire_known_clear':True}
        self.memory.update('map-a',1,100,[self.contact])

    def test_lost_contact_stays_last_seen_and_radius_grows(self):
        lost=self.memory.update('map-a',2,110,[])[0]
        self.assertFalse(lost['currently_visible']);self.assertFalse(lost['can_target'])
        self.assertEqual((lost['x'],lost['north']),(0,10));self.assertAlmostEqual(lost['position_uncertainty_km'],1.05)
        self.assertEqual(lost['last_seen_at'],100);self.assertFalse(lost['line_of_fire_known_clear'])
        self.assertAlmostEqual(contact_region(lost,20)[2],3.05)
        self.assertAlmostEqual(self.memory.update('map-a',3,120,[])[0]['position_uncertainty_km'],2.05)

    def test_reacquisition_resets_uncertainty_and_refreshes_state(self):
        self.memory.update('map-a',2,110,[])
        fresh=self.memory.update('map-a',3,111,[dict(self.contact,x=1,north=9)])[0]
        self.assertTrue(fresh['currently_visible']);self.assertEqual(fresh['position_uncertainty_km'],.05)
        self.assertEqual(fresh['last_seen_at'],111)

    def test_death_friendly_identity_and_map_change_clear_memory(self):
        self.assertEqual(self.memory.update('map-a',2,110,[],retired_ids=[7]),[])
        self.memory.update('map-a',3,111,[self.contact])
        self.assertEqual(self.memory.update('map-b',1,0,[]),[])

    def test_missing_speed_bound_is_not_stationary_prediction(self):
        region=contact_region(dict(self.contact,velocity_known=False),20)
        self.assertTrue(isinf(region[2]))

    def test_observed_speed_cannot_exceed_assumed_cap_silently(self):
        fresh=self.memory.update('map-a',2,101,[dict(self.contact,vx=.2)])[0]
        self.assertGreaterEqual(fresh['max_assumed_speed_km_s'],.2)
        lost=self.memory.update('map-a',3,111,[])[0]
        self.assertGreaterEqual(lost['position_uncertainty_km'],2.05)

    def test_uncertain_region_near_ship_has_no_narrow_safe_heading(self):
        lost=self.memory.update('map-a',2,200,[])[0]
        own=MotionState(0,0,0,0,0,0)
        self.assertEqual(contact_geometry(own,lost)['nearest_possible_distance_km'],0)
        self.assertEqual(defensive_orientations(own,[lost]),[])

    def test_unseen_ship_never_earns_weapon_access_credit(self):
        class Envelope:
            def at(self,bearing):return {'main':1,'secondary':1}
        lost=self.memory.update('map-a',2,101,[])[0]
        lost['line_of_fire_known_clear']=True  # A stale positive must not win.
        result=evaluate_trajectory([(1,MotionState(0,0,0,0,0,0))],[lost],Envelope())
        self.assertEqual(result['secondary_nominal_access_fraction'],0)
        self.assertEqual(result['main_horizontal_access_fraction'],0)

    def test_last_seen_only_does_not_incentivize_closing_attack_range(self):
        lost=self.memory.update('map-a',2,101,[])[0]
        decision=ControlRolloutPlanner().decide(MotionState(0,0,0,0,0,0),Controls(0,0),(0,10),[lost])
        self.assertLessEqual(decision['control']['telegraph'],0)
        self.assertEqual(decision['remembered_threat_ids'],[7]);self.assertFalse(decision['execute'])
