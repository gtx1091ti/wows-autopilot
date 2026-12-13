import copy,json,math,unittest
from datetime import datetime,timezone
from pathlib import Path
from dataclasses import replace
from wows_autopilot.island_contact import hull_frame,ContactLatch,visual_contact
from wows_autopilot.world_state import WorldBuilder
from wows_autopilot.static_map_dimensions import load_default_static_maps

class IslandContactTests(unittest.TestCase):
    def setUp(self):
        folder=Path(__file__).resolve().parents[1]/'evidence/telemetry/trials/island-host-smoke-20261207T003815Z'
        with (folder/'probe-journal-full.jsonl').open(encoding='utf8') as handle:self.frame=json.loads(next(handle))
        self.world=WorldBuilder(static_maps=load_default_static_maps()).build(self.frame,datetime.fromisoformat(self.frame['utc']).replace(tzinfo=timezone.utc))
        self.map=json.loads((folder/'actual-map.json').read_bytes())['public_map']
    def test_separate_proxies_and_real_frame(self):
        r=hull_frame(self.world,self.frame,self.map)
        for k in ('review_approx','route_capsule'):
            p=r[k];self.assertAlmostEqual(p['bow']['n'],r['center']['n']-p['half_length_km'],places=6)
            self.assertAlmostEqual(p['stern']['n'],r['center']['n']+p['half_length_km'],places=6)
        self.assertIsNone(visual_contact(self.frame))
    def sample(self,latch,t,speed=22,gear=3,state=0,deadline=200,marker=None,n_points=5,estimate=None):
        f=copy.deepcopy(self.frame);seq=self.world.sequence+int(t*10)
        f.update(sequence=seq,game_clock=100+t);f['components']['global']['collisionDanger']=[{'data':{'state':state},'entity_id':-1}]
        w=replace(self.world,sequence=seq,game_clock=100+t,telegraph=gear,speed_knots=speed,rudder_command=2)
        from types import SimpleNamespace
        motion=SimpleNamespace(speed_knots=speed if estimate is None else estimate,n_points=n_points,
                               speed_source='five_point' if n_points==5 else 'short_fit' if n_points>=2 else 'hud_provisional')
        return latch.inspect(w,f,100+t,deadline,marker,motion=motion)
    def test_state_four_holds_with_no_new_pulse_or_centering(self):
        c=ContactLatch()
        c.note_decision(dict(sequence=0,terrain_guard={'eligibleForwardTurns':1},terrain_recovery=True,
                             desired={'telegraph':3,'rudder':2},estimated_speed_knots=22))
        for t,state in [(0,4),(.5,0),(1,4)]:
            action=self.sample(c,t,state=state);self.assertEqual(action,'hold')
            row=c.dispatch(action,lambda:self.fail('active pulse'),lambda:self.fail('premature recovery'))
            self.assertIsNone(row['input'])
        self.assertEqual(c.latch['current']['telegraph'],3);self.assertEqual(c.latch['current']['rudder_command'],2)
        self.assertEqual(c.latch['last_b'],0)
    def test_drop_confirms_at_one_second_but_not_across_downshift(self):
        c=ContactLatch();self.sample(c,0,state=4)
        self.sample(c,.5,speed=20.5)
        self.assertEqual(self.sample(c,1,speed=19),'recover')
        self.assertEqual(c.outcome['reason'],'position_drop_3kn_in_1s')
        c=ContactLatch();self.sample(c,0,state=4)
        self.sample(c,.5,speed=21,gear=2)
        self.assertEqual(self.sample(c,1,speed=19,gear=3),'hold')
        self.assertEqual(self.sample(c,2.1,speed=17,gear=3),'hold')
    def test_ten_seconds_and_earlier_active_deadline_use_normal_recovery(self):
        for t,deadline,why in [(10,200,'ten_seconds'),(1,101,'active_end')]:
            c=ContactLatch();self.sample(c,0,state=4)
            action=self.sample(c,t,deadline=deadline)
            self.assertEqual(action,'recover');self.assertEqual(c.outcome['kind'],'state4_no_contact_confirmed')
            self.assertEqual(c.outcome['reason'],why)
            self.assertEqual(c.dispatch(action,self.fail,lambda:'stop')['recovery'],'stop')
    def test_unqualified_fit_or_hud_drop_does_not_confirm_impact(self):
        c=ContactLatch();self.sample(c,0,state=4,speed=25,n_points=1)
        self.assertEqual(self.sample(c,.5,speed=20,n_points=2),'hold')
        self.assertEqual(self.sample(c,1,speed=17,estimate=20,n_points=3),'hold')
        self.assertEqual(self.sample(c,1.5,speed=10,estimate=20,n_points=4),'hold')
    def test_forward_under_two_knots_confirms_only_while_latched(self):
        c=ContactLatch();self.assertEqual(self.sample(c,0,speed=0,gear=1),'active')
        self.assertEqual(self.sample(c,.5,speed=2,gear=1,state=4),'recover')
        self.assertEqual(c.outcome['reason'],'forward_gear_low_speed')
    def test_states_one_two_three_do_not_latch_or_stop(self):
        c=ContactLatch()
        for i in (1,2,3):self.assertEqual(self.sample(c,i,state=i),'active')
        self.assertIsNone(c.latch)
    def test_visual_marker_is_context_bound(self):
        f=self.frame;m=dict(kind='shore_touch',evidence='visible shoreline contact',capture_id=f['probe_sampling']['capture_limits']['id'],session=f['session'],battle_serial=f['battle_serial'],sequence=f['sequence'])
        self.assertTrue(visual_contact(f,m)['shore_contact_verified'])
        with self.assertRaises(ValueError):visual_contact(f,dict(m,session='wrong'))
        c=ContactLatch();w=replace(self.world,sequence=f['sequence'])
        self.assertEqual(c.inspect(w,f,100.,200.,m),'recover')
        self.assertEqual(c.outcome['reason'],'visual')
