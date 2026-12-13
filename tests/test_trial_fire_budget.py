import json,tempfile,unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock
from wows_autopilot.fire_budget import requested_clicks,reserved_clicks,validate_trial_fire_scope,reserve_profiled_shot
from wows_autopilot.training_profile import SHORT,FULL
from tools.run_final_stationary_lab import reserve_training_shot
from wows_autopilot.combat_runtime import CombatRuntime
from tests import test_combat_runtime as runtime_fixtures


class TrialFireBudgetTests(unittest.TestCase):
    def test_old_reservations_count_as_one_down_but_salvos_reserve_two(self):
        self.assertEqual(reserved_clicks({'reservations':[{'number':1},{'number':2,'fire_mode':'salvo','requested_clicks':2}]}),3)
        with self.assertRaises(ValueError):requested_clicks({'fire_mode':'salvo','requested_clicks':1})

    def test_old_single_scope_cannot_implicitly_authorize_double_clicks(self):
        p={'firing_allowed':True,'max_main_fire_clicks':3}
        self.assertEqual(validate_trial_fire_scope(p,3,'single',3)['requested_clicks'],3)
        with self.assertRaisesRegex(ValueError,'fire mode'):validate_trial_fire_scope(p,1,'salvo',3)

    def test_explicit_salvo_scope_limits_both_events_and_physical_clicks(self):
        p={'firing_allowed':True,'max_main_fire_clicks':6,'max_main_fire_events':3,'authorized_fire_modes':['salvo']}
        self.assertEqual(validate_trial_fire_scope(p,3,'salvo',3)['requested_clicks'],6)
        p['max_main_fire_clicks']=4
        with self.assertRaisesRegex(ValueError,'physical input'):validate_trial_fire_scope(p,3,'salvo',3)

    def test_pause_remains_a_block_even_for_a_valid_salvo_scope(self):
        p={'live_tests_paused_by_user':True,'firing_allowed':True,'max_main_fire_clicks':6,'authorized_fire_modes':['salvo']}
        with self.assertRaisesRegex(ValueError,'paused'):validate_trial_fire_scope(p,2,'salvo',3)

    def test_full_salvo_budget_requires_explicit_profile_authority_and_purpose(self):
        p={'training_profile':FULL,'full_battle_training_authorized':True,'firing_allowed':True,
           'max_main_fire_clicks':40,'max_main_fire_events':20,'authorized_fire_modes':['salvo'],
           'capture_limits':{'id':'full-test','purpose':FULL,'wall_seconds':900,'samples':1800}}
        with self.assertRaises(ValueError):validate_trial_fire_scope(p,20,'salvo',20)
        self.assertEqual(validate_trial_fire_scope(p,20,'salvo',20,profile=FULL)['requested_clicks'],40)
        p['capture_limits']['purpose']='moving_aim_lab'
        with self.assertRaises(ValueError):validate_trial_fire_scope(p,20,'salvo',20,profile=FULL)
        p['capture_limits']['purpose']=FULL;p['full_battle_training_authorized']=False
        with self.assertRaises(ValueError):validate_trial_fire_scope(p,20,'salvo',20,profile=FULL)

    def test_profiled_durable_ledger_keeps_original_capture_and_budget_after_partial_input(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'budget.json'
            reserve=lambda maximum=5,capture='full-test',profile=FULL:reserve_profiled_shot(path,
                {'fire_mode':'salvo','input_partial':True},maximum,maximum_clicks=10,capture_id=capture,profile=profile)
            with self.assertRaises(ValueError):reserve(profile=SHORT)
            reserve()
            with self.assertRaises(ValueError):reserve(maximum=6)
            with self.assertRaises(ValueError):reserve(capture='another-capture')
            for _ in range(4):reserve()
            with self.assertRaisesRegex(ValueError,'exhausted'):reserve()
            ledger=json.loads(path.read_text(encoding='utf8'))
            self.assertEqual(len(ledger['reservations']),5)
            self.assertEqual(reserved_clicks(ledger),10)

    def test_durable_ledger_does_not_refund_partial_salvo_or_overrun_click_cap(self):
        base=Path(__file__).resolve().parents[1]/'output'
        with tempfile.TemporaryDirectory(prefix='fire-budget-test-',dir=base) as folder:
            self.assertTrue(Path(folder).resolve().is_relative_to(base.resolve()))
            path=Path(folder)/'budget.json'
            reserve_training_shot(path,{'number':1,'fire_mode':'salvo','requested_clicks':2},3,maximum_clicks=4)
            reserve_training_shot(path,{'number':2,'fire_mode':'salvo','requested_clicks':2,'partial_input_confirmed':True},3,maximum_clicks=4)
            with self.assertRaisesRegex(ValueError,'physical click'):reserve_training_shot(path,{'number':3},3,maximum_clicks=4)
            ledger=json.loads(path.read_text());self.assertEqual(len(ledger['reservations']),2);self.assertEqual(reserved_clicks(ledger),4)

    def test_real_runtime_forwards_explicit_salvo_semantics(self):
        c=runtime_fixtures.Controller();c.main_executor.max_shots=1;c.main_executor.candidate={'synthetic_ready':True}
        c.commit_main=Mock();io=runtime_fixtures.Input()
        runtime=CombatRuntime(c,runtime_fixtures.Acquisition(),'runtime-test',lambda _:None,lambda _:None,allow_fire=True,fire_mode='salvo')
        runtime.worker.close()
        runtime.worker=NS(future=None,submit=lambda *a:False,close=lambda:None,poll=lambda:{'state':'engage','world':runtime.world,
          'weapon_preparation':{'view_task':{'weapon':'main','target_id':7},'orders':[{'weapon':'main','target_id':7,'expires_at':runtime.world.game_clock+1.5}]}})
        try:
            f,utc=runtime_fixtures.CombatRuntimeTests().frame(1);runtime.step(f,None,io,now_utc=utc)
            self.assertEqual(c.commit_main.call_args.kwargs,{'fire_mode':'salvo'})
        finally:runtime.close(io)


if __name__=='__main__':unittest.main()
