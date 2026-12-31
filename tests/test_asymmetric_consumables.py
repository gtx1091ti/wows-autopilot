import copy
import unittest

from tests import test_consumable_training_execution as fixtures
from wows_autopilot.consumable_observation import decode_consumable_observation, acknowledge_consumable, VALID_STATE
from wows_autopilot.training_execution import TrainingExecutionGate
from wows_autopilot.training_profile import ASYMMETRIC, FULL, consumable_profile_limits
from wows_autopilot.training_scope import BoundedTrainingScope
from wows_autopilot.windows_input import InputPreconditionRejected


class AsymmetricConsumableTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixtures.ConsumableTrainingExecutionTests.setUpClass()

    def fixture(self, limits=None,parameter=4074714928):
        helper=fixtures.ConsumableTrainingExecutionTests()
        f=helper.fixture();f.fixture=helper
        f.frame['own_ship']['parameter_binding']['parameter_id']=parameter
        info=f.frame['components']['global']['battleInfo'][0]['data']
        info.update(battleType='observed-asymmetric-type',battleTypeGameParamsId=4266503088,
            scenario='asymm_2point_coop',mapName='IDS_SPACES/15_NE_NORTH',isReplayPlaying=False)
        f.frame['probe_sampling']['capture_limits'].update(purpose=ASYMMETRIC,wall_seconds=2100,samples=4200)
        f.world=helper.world(f.frame)
        f.scope=BoundedTrainingScope(capture_id='consumable-test',session=f.world.source_session,
            battle_serial=f.world.battle_serial,build='13699633',own_parameter_id=parameter,
            own_entity_id=f.world.own_id,map_name=f.world.map_name,start_monotonic=50.,duration_seconds=1800,
            allowed_actions=('camera','consumable'),consumable_limits=limits or consumable_profile_limits(ASYMMETRIC),
            profile=ASYMMETRIC,capture_purpose=ASYMMETRIC,battle_binding=info)
        f.gate=TrainingExecutionGate(f.scope,clock=lambda:f.clock.now)
        f.gate.observe(f.world,f.frame,100.,50.)
        f.decision['world']=f.world;f.gate.accept(f.decision);f.io=f.gate.wrap(f.raw)
        return f

    def test_enhanced_heal_hud_alias_still_requires_own_ship_and_matching_sources(self):
        # Live 13699633: the ability uses the usual API icon on both hulls.
        # On the enhanced heal the HUD ident changes, not its id or enum.
        from wows_autopilot.ship_identity import KHABAROVSK, DELNY
        normal='consumable_PCY010_RegenCrewPremium'
        enhanced='consumable_PCY010_RegenCrew_Eheal_Premium'
        for pid,expected,wrong in ((KHABAROVSK,enhanced,normal),(DELNY,normal,enhanced)):
            with self.subTest(pid=pid):
                f=self.fixture(parameter=pid,limits=consumable_profile_limits(ASYMMETRIC,pid))
                f.fixture.state(f.frame,'repair',0,4)
                row=next(x['data'] for x in f.frame['components']['global']['battleConsumable']
                         if x['data']['id']==4283604912)
                row['ident']=expected
                def current():
                    return decode_consumable_observation(f.world,f.frame,100.,'repair',
                                                         battle_binding=f.scope.battle_binding)
                observed=current()
                self.assertEqual(observed['state'],VALID_STATE,observed)
                self.assertEqual(observed['binding']['ident'],expected)
                self.assertEqual(observed['charges'],4)
                for field,value in (('ident',wrong),('id',0),('type',0),('currentCharge',3),
                                    ('ownerSquadronId',1),('selectedActivationMode',0)):
                    with self.subTest(field=field):
                        original=row[field]
                        row[field]=value
                        self.assertNotEqual(current()['state'],VALID_STATE)
                        row[field]=original

    def test_spare_heal_depends_on_equipped_charge_and_recoverable_pool(self):
        from types import SimpleNamespace as NS
        from wows_autopilot.ship_identity import KHABAROVSK, DELNY, LATOUCHE_TREVILLE
        from wows_autopilot.consumable_observation import consumable_trigger

        def check(pid,charges,amount,hp=21543):
            ship=NS(own=True,alive=True,parameter_id=pid,hp=hp,max_hp=26200)
            state=dict(health=dict(regenerationHealth=amount,regenPerUsage=4401.6),
                       consumables=[dict(icon='PCY010_RegenCrewPremium',num=charges)])
            return consumable_trigger(NS(ships=[ship]),dict(own_ship=state),'repair')['triggered']
        for pid in (DELNY,KHABAROVSK):
            self.assertTrue(check(pid,4,2328.48))
            self.assertFalse(check(pid,4,1164.24))
            self.assertFalse(check(pid,1,2328.48))
            self.assertFalse(check(pid,4,0))
            self.assertTrue(check(pid,1,1164.24,4000))
            self.assertFalse(check(pid,'4',2328.48))
        self.assertFalse(check(LATOUCHE_TREVILLE,4,2328.48))

    def ready_again(self,f,sequence,game_clock,charges):
        f.fixture.advance(f,sequence,game_clock,state=0,charges=charges)
        proposal=copy.deepcopy(f.proposal)
        proposal.update(sourceSequence=sequence,issuedAt=game_clock,expiresAt=game_clock+2)
        decision=copy.deepcopy(f.decision);decision.update(world=f.world,foundation={'proposal':proposal})
        decision['weapon_preparation']['orders'][0]['expires_at']=game_clock+2
        f.gate.accept(decision);f.proposal=proposal;f.decision=decision

    def test_unlimited_charge_requires_real_activation_before_another_cycle(self):
        from wows_autopilot.ship_identity import LIBERTAD
        f=self.fixture(parameter=LIBERTAD)
        f.frame['own_ship']['status']['burning']=1
        row=next(r['data'] for r in f.frame['components']['global']['battleConsumable'] if r['data']['type']==0)
        row.update(ident='consumable_PCY009_CrashCrewPremium')
        f.fixture.state(f.frame,'damage_control',0,-1)
        def press():
            f.gate.authorize_consumable(f.fixture.action('damage_control'),f.world,f.frame)
            f.io.key_pulse('r')
        press()
        with self.assertRaises(InputPreconditionRejected):press()
        f.fixture.advance(f,2,100.5,state=3,charges=-1,name='damage_control')
        self.assertTrue(f.gate.consumable_acknowledgments[-1]['confirmed'])
        f.fixture.state(f.frame,'damage_control',0,-1)
        self.ready_again(f,3,101.,4)
        press()
        self.assertEqual(f.scope.budget['consumable_reserved']['damage_control'],2)

    def test_formal_decode_requires_explicit_normalized_scope_binding(self):
        f=self.fixture()
        plain=decode_consumable_observation(f.world,f.frame,100.,'repair')
        self.assertNotEqual(plain['state'],VALID_STATE)
        raw=f.frame['components']['global']['battleInfo'][0]['data']
        self.assertFalse(decode_consumable_observation(f.world,f.frame,100.,'repair',battle_binding=raw)['eligible'])
        bound=decode_consumable_observation(f.world,f.frame,100.,'repair',battle_binding=f.scope.battle_binding)
        self.assertEqual(bound['state'],VALID_STATE);self.assertTrue(bound['eligible'])
        self.assertEqual(bound['binding']['battle_identity']['battleTypeGameParamsId'],4266503088)
        self.assertEqual(bound['binding']['battle_binding'],f.scope.battle_binding)

    def test_formal_ack_requires_current_mode_and_preserves_original_binding(self):
        f=self.fixture();binding=decode_consumable_observation(f.world,f.frame,100.,'repair',
            battle_binding=f.scope.battle_binding)['binding'];binding['input_game_clock']=100.
        f.fixture.advance(f,2,100.5,state=3,charges=3)
        self.assertFalse(acknowledge_consumable(binding,f.world,f.frame,100.5)['confirmed'])
        proof=acknowledge_consumable(binding,f.world,f.frame,100.5,battle_binding=f.scope.battle_binding)
        self.assertTrue(proof['confirmed']);self.assertEqual(proof['binding']['battle_binding'],f.scope.battle_binding)
        f.frame['components']['global']['battleInfo'][0]['data']['scenario']='asymm_3point_coop'
        proof=acknowledge_consumable(binding,f.world,f.frame,100.5,battle_binding=f.scope.battle_binding)
        self.assertFalse(proof['confirmed']);self.assertIn('battle_binding_mismatch',proof['reason'])

    def test_fake_normalized_provenance_or_changed_live_mode_cannot_decode(self):
        f=self.fixture()
        for key,value in (('catalog_sha256','0'*64),('mode_provider','TrainingBattles'),('build','0')):
            with self.subTest(key=key):
                bound=dict(f.scope.battle_binding,**{key:value})
                self.assertFalse(decode_consumable_observation(f.world,f.frame,100.,'repair',battle_binding=bound)['eligible'])
        f.frame['components']['global']['battleInfo'][0]['data']['battleTypeGameParamsId']=4273843120
        self.assertFalse(decode_consumable_observation(f.world,f.frame,100.,'repair',battle_binding=f.scope.battle_binding)['eligible'])

    def test_four_separate_repair_charge_epochs_fire_and_ack_without_budget_refund(self):
        f=self.fixture()
        for index in range(4):
            if index:self.ready_again(f,index*2+1,100.+index,4-index)
            f.gate.authorize_consumable(f.fixture.action(),f.world,f.frame)
            receipt=f.io.key_pulse('t')
            self.assertNotIn('activation_observed',receipt)
            f.fixture.advance(f,index*2+2,100.5+index,state=3,charges=3-index)
            self.assertTrue(receipt['activation_observed'])
            self.assertEqual(f.scope.budget['consumable_reserved']['repair'],index+1)
        self.assertEqual(f.backend.events,[('key_down','t'),('key_up','t')]*4)
        self.assertEqual(f.scope.budget['reserved']['physical_clicks'],0)
        self.assertEqual(len(f.gate.consumable_acknowledgments),4)
        self.ready_again(f,9,104.,1)
        with self.assertRaises(InputPreconditionRejected):f.gate.authorize_consumable(f.fixture.action(),f.world,f.frame)
        self.assertEqual(len(f.backend.events),8)

    def test_same_charge_cannot_repeat_even_if_active_state_was_acknowledged(self):
        f=self.fixture();f.gate.authorize_consumable(f.fixture.action(),f.world,f.frame);f.io.key_pulse('t')
        f.fixture.advance(f,2,100.5,state=3,charges=4)
        self.assertNotIn('repair',f.gate.consumable_pending)
        self.ready_again(f,3,101.,4)
        with self.assertRaises(InputPreconditionRejected):f.gate.authorize_consumable(f.fixture.action(),f.world,f.frame)
        self.assertEqual(f.scope.budget['consumable_reserved']['repair'],1)
        self.assertEqual(len(f.backend.events),2)

    def test_missing_ack_remains_pending_and_does_not_blindly_retry(self):
        f=self.fixture();f.gate.authorize_consumable(f.fixture.action(),f.world,f.frame);f.io.key_pulse('t')
        self.ready_again(f,2,104.,4)
        self.assertEqual(f.gate.consumable_pending['repair']['state'],'ack_timeout')
        with self.assertRaises(InputPreconditionRejected):f.gate.authorize_consumable(f.fixture.action(),f.world,f.frame)
        self.assertEqual(len(f.backend.events),2)

    def test_prepress_mode_change_blocks_key_before_budget_reservation(self):
        f=self.fixture();f.gate.authorize_consumable(f.fixture.action(),f.world,f.frame)
        f.frame['components']['global']['battleInfo'][0]['data']['battleType']='changed'
        with self.assertRaises(ValueError):f.io.key_pulse('t')
        self.assertEqual(f.backend.events,[])
        self.assertEqual(f.scope.budget['consumable_reserved']['repair'],0)

    def test_training_caps_unchanged_formal_caps_named_and_bounded(self):
        self.assertEqual(consumable_profile_limits(),dict(damage_control=1,repair=1,hydro=1))
        self.assertEqual(consumable_profile_limits(FULL),dict(damage_control=5,repair=4,hydro=3))
        self.assertEqual(consumable_profile_limits(ASYMMETRIC),dict(damage_control=5,repair=4,hydro=3))
        for name,value in (('damage_control',6),('repair',5),('hydro',4)):
            with self.subTest(name=name),self.assertRaises(ValueError):self.fixture({name:value})
        with self.assertRaises(ValueError):fixtures.ConsumableTrainingExecutionTests().fixture(limits={'repair':2})


if __name__=='__main__':unittest.main()
