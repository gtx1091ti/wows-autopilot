"""Public minimap-only observations used for search, not as invented contacts."""
from pathlib import Path
import json
from types import SimpleNamespace as NS
from tempfile import TemporaryDirectory
import unittest
from tests import test_telemetry_probe as fixtures
from tests.test_fast_weapon_probe import Entity
from wows_autopilot.carrier_search import CarrierSearch
from wows_autopilot.director_training_bridge import DirectorTrainingBridge
from tests.test_director_training_bridge import observation, public_map

ROOT=Path(__file__).resolve().parents[1]


class AirMarkerTests(unittest.TestCase):
    def test_observed_enemy_markers_only(self):
        with TemporaryDirectory() as d:
            names=('squadron','plane','visibility','mapPosition')
            cc=NS(**{k:k for k in names})
            def group(i,owner=9,visible=True,consumable=False,fighter=False,support=False,kind=2):
                return Entity(i,visibility=NS(mapVisible=visible),squadron=NS(id=i,owner=NS(ref=NS(id=owner)),isFighter=fighter),
                              plane=NS(planeType=kind,isConsumable=consumable,isAirSupport=support),
                              mapPosition=NS(position=NS(x=.4,y=.3)))
            rows=[group(1),group(2,owner=1),group(3,owner=5),group(4,visible=False),
                  group(5,consumable=True),group(6,fighter=True),group(7,support=True),group(8,kind=5)]
            del rows[3]['mapPosition']  # non-visible position must never be read
            hub=NS(getEntityCollections=lambda k:rows if k=='squadron' else [])
            env=fixtures.TelemetryProbeTests().load(d,NS(isBattleStarted=lambda:True),hub,cc)
            result=env['visible_air_groups']({'teamId':1},[dict(ui_id=1,team_id=1),dict(ui_id=9,team_id=2)])
            self.assertEqual(result['groups'],[dict(owner=9,marker=1,squadron=1,kind=2,x=.4,y=.3)])
            self.assertEqual(result['skipped'],0)


class FlightSearchTests(unittest.TestCase):
    def setUp(self):
        self.model=CarrierSearch()
        self.catalog={'77':{'kind':'AirCarrier'},'88':{'kind':'Battleship'}}
        self.own=NS(entity_id=1,team_id=1,own=True)
        self.world=NS(map_name='m',map_width_km=40,map_height_km=30,source_session='session',battle_serial=1,ships=(self.own,))
        self.roster=[dict(ui_id=i,team_id=t,binding=dict(parameter_id=p)) for i,t,p in ((9,2,77),(7,2,88),(8,1,77))]

    def sample(self,t,group=None,x=.7,y=.2,owner=9):
        self.world.game_clock=t
        frame={'roster_parameters':self.roster,'minimap_aircraft':{'state':'observed',
            'groups':[] if group is None else [dict(owner=owner,squadron=group,kind=2,x=x,y=y)]}}
        return self.model.observe(self.world,frame,self.catalog)

    def test_each_sortie_has_one_vote_and_crossing_tracks_reduce_uncertainty(self):
        self.assertIsNone(self.sample(10,2))
        a=self.sample(11,2,y=.22)
        self.assertTrue(a['searchOnly'])
        self.assertGreater(a['n'],9)
        self.assertAlmostEqual(a['x'],8)
        self.assertEqual(a,self.sample(12,2,x=.72,y=.2))
        self.sample(20,3,x=.6,y=.1)
        b=self.sample(21,3,x=.58,y=.1)
        self.assertEqual(b['waves'],2)
        self.assertLess(b['radiusKm'],a['radiusKm'])
        self.assertAlmostEqual(b['x'],8,delta=1)
        self.assertAlmostEqual(b['n'],12,delta=1)
        self.assertIsNone(self.sample(202))

    def test_spotting_supersedes_old_hints_and_death_blocks_new_ones(self):
        self.sample(10,1)
        self.assertIsNotNone(self.sample(11,1,y=.22))
        enemy=NS(entity_id=9,team_id=2,own=False,alive=True,hp=20000,map_xy=(.1,.2))
        self.world.ships=(self.own,enemy)
        self.assertIsNone(self.sample(12))
        self.world.ships=(self.own,)
        self.sample(30,2)
        self.assertIsNone(self.sample(31,2,y=.22))
        self.assertIsNotNone(self.sample(58))
        enemy.alive=False
        self.world.ships=(self.own,enemy)
        self.assertIsNone(self.sample(59))
        self.world.ships=(self.own,)
        self.sample(105,3)
        self.assertIsNone(self.sample(106,3,y=.22))

    def test_invalid_tracks_cannot_drive_search(self):
        for i in (7,8,42):
            self.sample(10+i,i,owner=i)
            self.assertIsNone(self.sample(11+i,i,y=.22,owner=i))
        self.sample(70,11)
        self.assertIsNone(self.sample(71,11,x=.2))
        self.sample(80,12)
        self.assertIsNone(self.sample(85,12,y=.22))
        self.sample(90,13)
        self.world.battle_serial+=1
        self.assertIsNone(self.sample(91,13,y=.22))

    def test_real_bridge_publishes_only_a_search_objective(self):
        bridge=DirectorTrainingBridge(ROOT, public_map())
        self.addCleanup(bridge.close)
        for seq in range(1,5):
            args=observation(seq,100+seq*.5)
            frame=args[1]
            frame['components']['global']['battleInfo']=[dict(data={'battleTypeGameParamsId':4266503088})]
            frame['roster_parameters']=[dict(ui_id=9,team_id=2,binding=dict(parameter_id=4181702096))]
            frame['minimap_aircraft']=dict(state='observed',groups=[dict(owner=9,squadron=2,kind=2,x=.6,y=.3+.01*seq)])
            result=bridge.observe(*args)
        self.assertIsNone(result['focus_id'])
        proposal=result['proposal']
        line=proposal['strategy']['engagementLine']
        self.assertEqual(line['goal'],'search_carrier_flights')
        self.assertEqual(line['carrierSearch']['owner'],'9')
        self.assertEqual(line['fireCandidates'],[])
        self.assertIsNone(proposal['execution']['fireTarget'])
        self.assertFalse(proposal['weaponReleaseAuthorized'])
