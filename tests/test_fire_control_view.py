import json,unittest
from pathlib import Path
from dataclasses import replace
from datetime import datetime,timezone
from wows_autopilot.world_state import WorldBuilder
from wows_autopilot.fire_control_view import FireControlView
ROOT=Path(__file__).resolve().parents[1]

class FireControlViewTests(unittest.TestCase):
    def setUp(self):
        self.f=json.loads((ROOT/'evidence/telemetry/v2-visible-enemy.json').read_text(encoding='utf-8'))
        self.w=WorldBuilder().build(self.f,datetime.fromisoformat(self.f['utc']).replace(tzinfo=timezone.utc))
        self.enemy=next(s for s in self.w.ships if not s.own);self.view=FireControlView()

    def target_at(self,x,y,locked=True):
        return replace(self.w,ships=tuple(replace(s,screen_xy=(x,y),secondary_priority=locked) if not s.own else s for s in self.w.ships))

    def test_follows_locked_target_even_inside_screen(self):
        action=self.view.propose(self.target_at(1500,520),self.f,self.enemy.entity_id,0)
        self.assertEqual(action['kind'],'camera_track')
        self.assertGreater(action['delta'][0],0)
        self.assertFalse(action['weapon_release_authorized'])

    def test_attention_region_prevents_small_corrections(self):
        self.assertIsNone(self.view.propose(self.target_at(980,520),self.f,self.enemy.entity_id,0))

    def test_above_view_target_raises_camera_and_stays_bounded(self):
        action=self.view.propose(self.target_at(960,-300),self.f,self.enemy.entity_id,0)
        self.assertEqual(action['delta'],[0,-60])

    def test_target_loss_does_not_track_cached_hidden_position(self):
        w=replace(self.w,ships=tuple(s for s in self.w.ships if s.own))
        self.assertIsNone(self.view.propose(w,self.f,self.enemy.entity_id,0))

    def test_current_weapon_reservation_preserves_lead_but_stale_reservation_does_not(self):
        w=self.target_at(1500,520)
        reservation={'purpose':'main_aim','context':w.source_session+'/'+str(w.battle_serial),
            'source_frame':w.sequence,'target_id':self.enemy.entity_id,'issued_at':w.game_clock,'expires_at':w.game_clock+1}
        self.assertIsNone(self.view.propose(w,self.f,self.enemy.entity_id,0,reservation=reservation))
        self.assertEqual(self.view.status,'reserved_for_main_aim')
        reservation['source_frame']-=1
        self.assertIsNotNone(self.view.propose(w,self.f,self.enemy.entity_id,0,reservation=reservation))

    def test_bad_response_temporarily_stops_mouse_corrections(self):
        w=self.target_at(1500,520)
        action=self.view.propose(w,self.f,self.enemy.entity_id,0)
        for i in range(1,4):
            self.view.submitted(action,w,(i-1)*.6)
            w=replace(self.target_at(1500+i*40,520),sequence=self.w.sequence+i)
            action=self.view.propose(w,self.f,self.enemy.entity_id,i*.6)
        self.assertIsNone(action)
        self.assertEqual(self.view.status,'tracking_not_converging')
