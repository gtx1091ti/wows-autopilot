"""Accepted global orders reach the real actor policy through refresh_main, without IO."""
from datetime import datetime,timezone
import json
from pathlib import Path
import unittest
from unittest.mock import patch
from wows_autopilot.combat_loop import CombatLoop
from wows_autopilot.main_factory import load_main_pipeline
from wows_autopilot.world_state import WorldBuilder

ROOT=Path(__file__).resolve().parents[1]

class LiveFirePolicyIntegrationTests(unittest.TestCase):
    def test_recorded_order_refreshes_policy_before_fine_aim_without_authorizing_input(self):
        folder=ROOT/'evidence/telemetry/trials/director-training-20261205T133541Z'
        events=[json.loads(x) for x in (folder/'director-training.jsonl').read_text(encoding='utf8').splitlines()]
        proposal=next(e['proposal'] for e in events if e['kind']=='director_strategy')
        frame=next(json.loads(x) for x in (folder/'director-frames.jsonl').read_text(encoding='utf8').splitlines()
            if json.loads(x)['sequence']==proposal['sourceSequence'])
        world=WorldBuilder().build(frame,datetime.fromisoformat(frame['utc']).replace(tzinfo=timezone.utc))
        target=int(proposal['execution']['fireTarget']);clock=world.game_clock
        weapons,actor,_=load_main_pipeline(ROOT,max_shots=20,minimum_ready_guns=4)
        loop=object.__new__(CombatLoop);loop.weapons=weapons;loop.main_executor=actor
        loop.decision_provider=object();loop.ammunition_feedback=None
        loop._require_foundation_execution=lambda *a,**k:None
        order={'weapon':'main','target_id':target,'expires_at':clock+1.5,
            'ammo_id':frame['own_ship']['fire_control']['selected_ammo_ids']['main']}
        decision={'state':'engage','world':world,'foundation':{'proposal':proposal},
            'weapon_preparation':{'view_task':{'weapon':'main','target_id':target},'orders':[order]}}
        with patch.object(actor,'refresh_fire_policy',wraps=actor.refresh_fire_policy) as refresh:
            current=loop.refresh_main(decision,world,frame,None,clock,anchor_game=clock,anchor_monotonic=0.)
        self.assertEqual(refresh.call_count,1)
        self.assertEqual(refresh.call_args.kwargs['target_id'],target)
        self.assertEqual(refresh.call_args.kwargs['order_expires_at'],clock+1.5)
        self.assertIsNotNone(current['main_fire_policy'])
        self.assertIsNone(actor.candidate)
        self.assertEqual(actor.shots,[])

if __name__=='__main__':unittest.main()
