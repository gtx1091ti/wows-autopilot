"""Read-only terminal finalization on the archived pending third salvo."""
import copy
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

from tools import run_director_training as host
from wows_autopilot.main_weapon_executor import MainWeaponExecutor
from wows_autopilot.weapon_ui import decode_main_ui
from wows_autopilot.world_state import WorldBuilder


ROOT=Path(__file__).resolve().parents[1]


class TerminalShotFeedbackTests(unittest.TestCase):
    def fixture(self, *, missing_hp=False, later=False):
        folder=ROOT/'evidence/telemetry/trials/director-training-20261205T133541Z'
        read=lambda name:json.loads((folder/name).read_text(encoding='utf8'))
        summary=read('director-training-summary.json');frame=read('terminal-frame.json');terminal=read('terminal-receipts.json')
        shot=copy.deepcopy(summary['shots'][-1])
        self.assertNotIn('observed_hp_loss',shot)
        if missing_hp:
            for raw in frame['visible_ships']:
                if raw['uiId']==shot['target_id']:raw['health']={}
            frame['components']['visible_entities'][str(shot['target_id'])]['health'].pop('value',None)
        if later:
            frame['sequence']+=1;terminal['last_sequence']=frame['sequence'];frame['game_clock']+=10
            utc=datetime.fromisoformat(frame['utc'])+timedelta(seconds=10);frame['utc']=utc.isoformat(sep=' ')
            frame['ribbon_capture']['events'].append({'sequence':999,'ribbon_id':13,'game_clock':frame['game_clock']-.1,'raw_args':[13,1]})
        now=datetime.fromisoformat(frame['utc']).replace(tzinfo=timezone.utc)+timedelta(seconds=.4)
        world=WorldBuilder().build(frame,now)
        schema=json.loads((ROOT/'assets/ui/13699633/weapon-ui-schema.json').read_text(encoding='utf8'))
        actor=MainWeaponExecutor(NS(),max_shots=20,clock=lambda:0.)
        actor.context=(*shot['context'],shot['target_id']);actor.shots=[shot];actor.active_shot=shot
        return NS(actor=actor,shot=shot,frame=frame,world=world,terminal=terminal,now=now,
                  schema=schema,ui=decode_main_ui(frame,schema))

    def test_real_pending_salvo_collects_terminal_ribbons_and_explicit_zero_hp(self):
        f=self.fixture();before={e['sequence'] for e in f.shot['ribbon_events']}
        result=f.actor.finalize_terminal_observation(f.world,f.frame,f.ui,f.terminal)
        self.assertTrue(result['outcome_truncated_by_battle_end'])
        self.assertTrue(result['terminal_read_only']);self.assertTrue(result['terminal_target_death_observed'])
        self.assertEqual(result['terminal_target_hp'],0.)
        self.assertEqual(result['observed_hp_loss'],24904.)
        self.assertEqual(result['feedback_observed_game_clock'],f.world.game_clock)
        self.assertEqual(result['feedback_source_frame'],f.world.sequence)
        self.assertEqual({e['sequence'] for e in result['ribbon_events']}-before,{118,119})
        self.assertFalse(result['pure_main_damage_established'])
        self.assertIsNone(f.actor.active_shot)
        self.assertEqual(sum(e['kind']=='shot_outcome' for e in f.actor.events),1)

    def test_dead_flag_without_health_does_not_invent_zero_or_complete_damage(self):
        f=self.fixture(missing_hp=True)
        result=f.actor.finalize_terminal_observation(f.world,f.frame,f.ui,f.terminal)
        self.assertTrue(result['terminal_target_death_observed'])
        self.assertTrue(result['terminal_target_hp_unavailable']);self.assertIsNone(result['terminal_target_hp'])
        self.assertEqual(result['minimum_hp_after'],321.)
        self.assertEqual(result['observed_hp_loss'],24583.)
        self.assertTrue(result['hp_observation_incomplete']);self.assertTrue(result['observed_hp_loss_is_lower_bound'])

    def test_terminal_after_original_window_does_not_attribute_later_hp_or_ribbon(self):
        f=self.fixture(later=True)
        result=f.actor.finalize_terminal_observation(f.world,f.frame,f.ui,f.terminal)
        self.assertTrue(result['feedback_window_elapsed_at_terminal'])
        self.assertEqual(result['terminal_target_hp'],0.)
        self.assertEqual(result['minimum_hp_after'],321.)
        self.assertNotIn(999,[e['sequence'] for e in result['ribbon_events']])
        self.assertTrue(result['outcome_truncated_by_battle_end'])

    def test_stopped_actor_can_finalize_once_without_reactivating_or_duplicates(self):
        f=self.fixture();f.actor.stop()
        result=f.actor.finalize_terminal_observation(f.world,f.frame,f.ui,f.terminal)
        self.assertTrue(f.actor.stopped);self.assertIsNotNone(result)
        self.assertIsNone(f.actor.finalize_terminal_observation(f.world,f.frame,f.ui,f.terminal))
        self.assertEqual(sum(e['kind']=='shot_outcome' for e in f.actor.events),1)

    def test_unbound_terminal_does_not_close_or_mutate_pending_shot(self):
        for mutation in ('capture','sequence','context','recognized'):
            with self.subTest(mutation=mutation):
                f=self.fixture();before=copy.deepcopy(f.shot)
                if mutation=='capture':f.terminal['capture_id']='foreign'
                elif mutation=='sequence':f.terminal['last_sequence']-=1
                elif mutation=='context':f.terminal['context']=['foreign',1]
                else:f.terminal['recognized']=False
                with self.assertRaises(ValueError):f.actor.finalize_terminal_observation(f.world,f.frame,f.ui,f.terminal)
                self.assertEqual(f.shot,before);self.assertIs(f.actor.active_shot,f.shot)

    def test_host_reads_and_emits_terminal_feedback_without_input_backend(self):
        f=self.fixture();events=[]
        with patch.object(host,'datetime',NS(now=lambda tz:f.now)),\
             patch('wows_autopilot.windows_input.Win32Backend',side_effect=AssertionError('no native backend')):
            result=host.finalize_terminal_fire_feedback(f.actor,NS(ui_schema=f.schema),f.terminal,f.frame,events.append)
        self.assertEqual(result['state'],'terminal_shot_outcome_recorded')
        self.assertFalse(result['input_sent'])
        self.assertEqual(sum(e['kind']=='shot_outcome' for e in events),1)


if __name__=='__main__':unittest.main()
