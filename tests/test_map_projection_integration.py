"""Verified map geometry reaches observation builders without becoming an input permit."""
import copy
import json
from datetime import datetime,timezone
from pathlib import Path
from types import SimpleNamespace as NS
import unittest
from tests import test_map_projection_calibration as fixtures
from wows_autopilot.combat_runtime import CombatRuntime
from wows_autopilot.map_projection_calibration import MapProjectionCalibrator
from wows_autopilot.moving_aim_request import ProjectionExchange
from wows_autopilot.world_state import WorldBuilder

ROOT=Path(__file__).resolve().parents[1]

class MapProjectionIntegrationTests(unittest.TestCase):
    def runtime(self,declared_width=48):
        source=fixtures.MapProjectionCalibrationTests();f=source.fixture()
        r=object.__new__(CombatRuntime);accepted=[];controller_accepted=[]
        r.require_viewport_binding=False
        r.exchange=ProjectionExchange('map-capture');r.map_calibrator=MapProjectionCalibrator('map-capture')
        r.map_calibration=None;r._pending_map_proof=None;r.events=[];r.world=f.world;r.frame=f.frame
        r.builder=NS(accept_map_projection_calibration=accepted.append)
        r.controller=NS(arena={'width_km':declared_width,'height_km':36},
            builder=NS(accept_map_projection_calibration=controller_accepted.append))
        return source,f,r,accepted,controller_accepted

    def accept(self,source,f,r,tick):
        r.exchange.pending={'request':copy.deepcopy(f.request),'context':('map-test',1,7),
            'issued_at':100.,'decision':{'target_id':7,'include_target_reference':False}}
        packet=source.packet(f,tick)
        return r._accept_projection(packet,packet['game_clock']+.02)

    def test_three_packets_cache_once_and_defer_worker_builder_mutation(self):
        source,f,r,accepted,controller_accepted=self.runtime()
        for tick in (1,2,3):self.assertIsNotNone(self.accept(source,f,r,tick))
        self.assertEqual(len(accepted),1);self.assertEqual(controller_accepted,[])
        self.assertTrue(r._pending_map_proof['verified'])
        self.assertFalse(r._pending_map_proof['weapon_release_authorized'])
        self.accept(source,f,r,4)
        self.assertEqual(len(accepted),1);self.assertEqual(len(r.events),1)

    def test_contradicting_reviewed_arena_is_not_silently_applied(self):
        source,f,r,accepted,_=self.runtime(36)
        self.accept(source,f,r,1);self.accept(source,f,r,2)
        with self.assertRaisesRegex(ValueError,'contradicts declared'):self.accept(source,f,r,3)
        self.assertEqual(accepted,[]);self.assertIsNone(r.map_calibration)

    def test_builder_cache_is_context_bound_and_does_not_renew_source_clock(self):
        folder=ROOT/'evidence/telemetry/trials/director-training-20261205T133541Z'
        frame=json.loads((folder/'director-frames.jsonl').read_text(encoding='utf8').splitlines()[0])
        now=datetime.fromisoformat(frame['utc']).replace(tzinfo=timezone.utc)
        b=WorldBuilder();w=b.build(frame,now)
        proof={'state':'verified','verified':True,'method':'owned_projection_affine_axes','map_key':list(b.context),
            'capture_id':folder.name,'native_unit_km':w.native_unit_km,'width_km':36.,'height_km':36.,
            'source_packets':[{'projection_tick':1},{'projection_tick':2},{'projection_tick':3}],
            'observed_at':w.game_clock}
        bad=dict(proof,map_key=['foreign']*5)
        with self.assertRaises(ValueError):b.accept_map_projection_calibration(bad)
        b.accept_map_projection_calibration(proof);frame['sequence']+=1;frame['game_clock']+=.5
        result=b.build(frame,now)
        self.assertEqual(result.map_calibration['method'],'owned_projection_affine_axes')
        self.assertEqual(result.map_calibration['observed_at'],proof['observed_at'])
        frame['battle_serial']+=1;frame['sequence']=1
        self.assertNotEqual(b.build(frame,now).map_calibration['method'],'owned_projection_affine_axes')

if __name__=='__main__':unittest.main()
