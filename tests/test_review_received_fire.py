import copy
import unittest

from diagnostics.review_received_fire import review
from wows_autopilot.fire_ledger import TERMINAL_LAG_S


def frames():
    projectile = dict(vehicle=11, sid=4, event='round', ammo=42, clock=8., role='main',
                      id='3', observed_age_s=.5, prediction=dict(kind='terrain',
                      clock=8.9, point_m=[50,20,0], possible_exposure=True,
                      if_clear=dict(point_m=[300,10,0],clock=10.45)))
    end = dict(event='end',vehicle=11,sid=4,spawn_clock=8.,clock=10.5+TERMINAL_LAG_S,
               point_m=[305,5,0])
    ship = dict(team='enemy',name='twin',kind='Battleship',id='3')
    receipt = dict(event='impact',sequence=27,source_vehicle=11,receipt_id=4,reported_damage=87)
    ledger = dict(events=[receipt,dict(event='damage',sequence=29,source_vehicle=11,item=0,damage=87)],
                  summary=dict(contacts=1,damage_items=1))
    a = dict(capture_id='x',source_frame=7,sandbox=dict(ships=[ship]),
             fire_watch=dict(clock=9.,own_native_m=[145,0],source_frame=7,events=[projectile]))
    b = dict(capture_id='x',source_frame=8,decision_source=dict(sourceSequence=7),
             fire_watch=dict(clock=10.,own_native_m=[245,0],source_frame=8,events=[]),
             salvo_observation=dict(shells=[dict(source='3',sourceVehicle=11,shotId=4,ammo=42)]),
             frame_timing=dict(planner=dict(source_frame=7,copy_ms=2,queue_ms=6,planning_ms=290,poll_ms=2)))
    c = dict(capture_id='x',source_frame=9,received_fire=ledger,
             fire_watch=dict(clock=11.,own_native_m=[345,0],source_frame=9,events=[end]))
    return a,b,c


class ReviewTests(unittest.TestCase):
    def test_two_branches_and_two_clocks_neither_chosen_by_outcome(self):
        a,b,c = frames()
        report = review([a,b,c,c])
        self.assertEqual(report['near_bb_main'], 1)
        self.assertEqual(len(report['contacts']), 1)
        self.assertEqual(len(report['damage_items']), 1)
        self.assertFalse(report['count_mismatches'])
        row, = report['trajectories']
        self.assertEqual(row['forecast_error']['horizontal_m'], 255)
        self.assertEqual(row['exposure_error']['horizontal_m'], 5)
        self.assertEqual(row['own_distance_m'], 10)
        self.assertAlmostEqual(row['source_lead_s'], 1.5)
        self.assertAlmostEqual(row['after_planner_s'], 1.2)
        self.assertAlmostEqual(row['observed_frame_lead_s'], .5)
        c['fire_watch']['events'][0]['point_m'] = [50,20,0]
        row, = review([a,b,c])['trajectories']
        self.assertEqual(row['forecast_error']['horizontal_m'], 0)
        self.assertEqual(row['exposure_error']['horizontal_m'], 250)
        self.assertTrue(row['used_alternate'])

    def test_gaps_and_late_delivery_cannot_manufacture_early_observation(self):
        a,b,c = frames()
        a['fire_watch']['events'][0]['terminal_on_arrival'] = True
        b['fire_watch'] = {}
        b['frame_timing']['planner']['source_frame'] = 8
        report = review([a,b,c])
        row, = report['trajectories']
        self.assertIsNone(row['forecast_error'])
        self.assertIsNone(row['first_observation_s'])
        self.assertIsNone(row['after_planner_s'])
        self.assertIsNone(row['observed_frame_lead_s'])
        self.assertIsNone(row['own_distance_m'])
        self.assertEqual(report['near_bb_main'],0)
        self.assertEqual(report['missing_own_pose'],1)

    def test_same_name_same_round_number_cannot_steal_vehicle_or_callback(self):
        a,b,c = frames()
        a['sandbox']['ships'].append(dict(a['sandbox']['ships'][0],id='7'))
        a['fire_watch']['events'].append(dict(a['fire_watch']['events'][0],id='7',vehicle=22))
        c['fire_watch']['events'].append(dict(c['fire_watch']['events'][0],vehicle=22))
        b['salvo_observation']['shells'][0].pop('sourceVehicle')
        report = review([a,b,c])
        first, second = report['trajectories']
        self.assertEqual(first['decision_source'],7)
        self.assertIsNone(second['decision_source'])
        self.assertEqual(len(report['contacts']),1)
        b['salvo_observation']['shells'][0]['sourceVehicle'] = 22
        self.assertTrue(all(t['decision_source'] is None for t in review([a,b,c])['trajectories']))

    def test_no_end_no_impact_assumption_and_no_mixed_battles(self):
        a,b,c = frames()
        self.assertEqual(review([a,b])['launches_without_end'],1)
        self.assertEqual(review([b,c])['ends_without_launch'],1)
        self.assertEqual(review([b,c])['contacts'][0]['receipt_id'],4)
        extra = copy.deepcopy(c)
        extra['received_fire']['events'][0]['reported_damage'] = 11
        with self.assertRaises(ValueError):
            review([a,b,c,extra])
        with self.assertRaises(ValueError):
            review([a,b,dict(c,capture_id='y')])
        with self.assertRaises(ValueError):
            review([],float('nan'))
        old = review([dict(capture_id='f',decision_source=dict(sourceSequence=4),
                           salvo_observation=dict(shells=[dict(source='3',ammo=42,group=0)]))])
        self.assertIsNone(old['received_summary'])
        self.assertEqual(old['near_bb_main'],0)
        a,b,c=frames()
        b['salvo_observation']['shells'][0].pop('shotId')
        self.assertIsNone(review([a,b,c])['trajectories'][0]['decision_source'])

    def test_delayed_confirmation_is_not_permission_to_backdate(self):
        a,b,c = frames()
        a['fire_watch']['events'][0].update(id=None, role='unbound')
        b.pop('salvo_observation')
        c['fire_watch']['events'].insert(0,dict(event='source_confirmed',vehicle=11,
                                              spawn_clock=8.,sid=4,id='3',role='main'))
        result = review([a,b,c])
        self.assertEqual(result['near_bb_main'],1)
        self.assertIsNone(result['trajectories'][0]['source_lead_s'])
        self.assertIsNone(result['trajectories'][0]['decision_source'])
