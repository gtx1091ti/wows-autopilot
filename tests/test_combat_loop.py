import copy,json,unittest
from pathlib import Path
from datetime import datetime,timezone
from types import SimpleNamespace
from wows_autopilot.combat_loop import CombatLoop
from wows_autopilot.windows_input import WindowBinding

ROOT=Path(__file__).resolve().parents[1]
class FakeInput:
    def __init__(self):self.actions=[]
    def check(self):pass
    def key_pulse(self,key):self.actions.append(('key',key))
    def click(self,point,**kwargs):self.actions.append(('click',point))

class CombatLoopTests(unittest.TestCase):
    def setUp(self):
        # Synthetic stopped variant of a real visible-target record. This tests
        # arbitration only; it is not a claim of real battle completion.
        self.f=json.loads((ROOT/'evidence/telemetry/v2-visible-enemy.json').read_text(encoding='utf-8'))
        entities=self.f['components']['visible_entities']
        own_xy=entities[str(self.f['own_ship']['uiId'])]['mapPosition']['position']
        for ship in self.f['visible_ships']:
            if ship['uiId']==self.f['own_ship']['uiId']:continue
            e=entities[str(ship['uiId'])]
            for axis in ('x','y'):e['mapPosition']['position'][axis]=own_xy[axis]+.9*(e['mapPosition']['position'][axis]-own_xy[axis])
            for key in ('distanceToShip','distanceToShipBW'):e['distance'][key]*=.9
        for row in self.f['components']['global']['cruise']:
            if row['data']['type'] in (0,1):row['data']['state']=0;row['data']['value']=0
        self.now=datetime.fromisoformat(self.f['utc']).replace(tzinfo=timezone.utc)
        arena={'map':'IDS_SPACES/00_CO_OCEAN','scenario':'domination_3point','build':'13699633','width_km':36,'height_km':36}
        self.c=CombatLoop(json.loads((ROOT/'output/live-motion-profile.json').read_text()),arena,
            ROOT/'assets/parameters/13699633',SimpleNamespace(width=2560,height=1440),lambda x,n:False,verify_loadout=False)

    def test_schlieffen_accepts_loadout_variants_and_missing_metadata(self):
        self.c.verify_loadout = True
        own = self.f['own_ship']
        profile = self.c.profile
        own['parameter_binding'] = {'parameter_id': profile['ship_parameter_id']}
        equipment = profile['resolved_equipment']
        reference = {
            'modernizations': [{'iconPath': item['source']} for item in reversed(equipment)
                               if item['kind'] == 'modernization'],
            'signals': [{'id': item['id']} for item in reversed(equipment) if item['kind'] == 'signal'],
            'commander_skills': [[{'name': name, 'isLearned': True} for name in profile['learned_skills']]],
        }
        cases = [
            (reference, ('same', 'same', 'same')),
            (dict(reference, signals=[None, {'id': 123}]), ('same', 'different', 'same')),
            (dict(reference, modernizations=[None, {'iconPath': 'new'}]), ('different', 'same', 'same')),
            (dict(reference, commander_skills=[[{'name':'other','isLearned':True}]]), ('same', 'same', 'different')),
            (dict.fromkeys(reference, []), ('different',)*3),
            ({'signals':[{}], 'commander_skills':[None]}, ('unknown',)*3),
            (None, ('unknown',)*3),
        ]
        for i, (loadout, expected) in enumerate(cases):
            with self.subTest(case=i):
                if loadout is None:
                    own.pop('loadout', None)
                else:
                    own['loadout'] = loadout
                self.f['sequence'] += 1
                self.f['game_clock'] += .5
                decision = self.c.prepare(self.f, i*.5, self.now)
                self.assertIn('navigation', decision)
                self.assertEqual(tuple(self.c.loadout_status[k] for k in reference), expected)

    def test_zuckerhoff_model_is_shared_but_distinct_ship_cannot_replace_it_mid_battle(self):
        from wows_autopilot.ship_identity import VON_ZUCKERHOFF, SCHLIEFFEN, profile_matches
        self.c.verify_loadout=True
        for ship in [self.f['own_ship']]+[s for s in self.f['visible_ships'] if s['uiId']==self.f['own_ship']['uiId']]:
            ship['parameter_binding']={'parameter_id':VON_ZUCKERHOFF}
        decision=self.c.prepare(self.f,0,self.now)
        self.assertEqual(next(s for s in decision['world'].ships if s.own).parameter_id,VON_ZUCKERHOFF)
        self.assertEqual(self.c.loadout_status['ship_parameter_id'],VON_ZUCKERHOFF)
        self.assertEqual(self.c.loadout_status['profile_parameter_id'],SCHLIEFFEN)
        self.f['own_ship']['parameter_binding']['parameter_id']=SCHLIEFFEN
        self.f['sequence']+=1
        self.f['game_clock']+=.5
        with self.assertRaisesRegex(ValueError,'identity changed'):
            self.c.prepare(self.f,.5,self.now)
        self.assertFalse(profile_matches(3330225968,SCHLIEFFEN,'13699633'))
        self.assertFalse(profile_matches(VON_ZUCKERHOFF,SCHLIEFFEN,'unreviewed'))
        self.assertFalse(profile_matches(float(VON_ZUCKERHOFF),SCHLIEFFEN,'13699633'))

    def test_wrong_or_unidentified_ship_is_still_rejected(self):
        self.c.verify_loadout = True
        for binding in ({'parameter_id': 123}, {}):
            self.f['own_ship']['parameter_binding'] = binding
            self.f['sequence'] += 1
            self.f['game_clock'] += .5
            with self.assertRaisesRegex(ValueError, 'wrong ship'):
                self.c.prepare(self.f, 0, self.now)

    def test_visible_target_lock_consumes_frame_and_requires_ack(self):
        d=self.c.prepare(self.f,0,self.now);self.assertEqual(d['auxiliary']['kind'],'secondary_lock')
        io=FakeInput();self.c.execute(d,io,0)
        self.assertEqual(len(io.actions),1)
        with self.assertRaises(ValueError):self.c.execute(d,io,.1)
        target=d['auxiliary']['target_id'];self.f['sequence']+=1;self.f['game_clock']+=.5
        self.f['components']['visible_entities'][str(target)]['target']['atbaPriorityTarget']=True
        after=self.c.prepare(self.f,.5,self.now)
        self.assertTrue(after['acknowledgments'][0]['confirmed'])
        self.assertIsNone(after['auxiliary'])

    def test_secondary_only_phase_excludes_consumables_without_losing_target_lock(self):
        self.c.support.allowed_kinds=frozenset({'secondary_lock'})
        self.f['own_ship']['status']={'flooding':True}
        decision=self.c.prepare(self.f,0,self.now)
        self.assertEqual(decision['auxiliary']['kind'],'secondary_lock')

    def test_only_fresh_retry_after_two_explicit_negatives_extends_hold(self):
        io=FakeInput()
        io.click=lambda point,ctrl,duration:io.actions.append((ctrl,duration))
        first=self.c.prepare(self.f,0,self.now)
        self.c.execute(first,io,0)
        target=first['auxiliary']['target_id']
        self.f['components']['visible_entities'][str(target)]['target']['atbaPriorityTarget']=False
        for now in (.5,1.,1.5):
            self.f['sequence']+=1
            self.f['game_clock']+=.5
            decision=self.c.prepare(self.f,now,self.now)
            if now<1.5:
                self.assertIsNone(decision['auxiliary'])
        self.assertEqual(decision['auxiliary']['target_id'],target)
        self.c.execute(decision,io,1.5)
        self.assertEqual(io.actions,[(True,.04),(True,.125)])
        self.assertIsNone(self.c.support.last_marker_miss)

    def test_unconfirmed_consumable_is_not_repeated_or_reported_as_success(self):
        self.f['own_ship']['status']={'flooding':True}
        self.f['own_ship']['parameter_binding']={'parameter_id':4074714928}
        slot=next(r['data'] for r in self.f['components']['global']['battleConsumable'] if r['data']['type']==0)
        slot.update(cmd_name='CMD_CONSUMABLE_0', command_binding={'state':'observed','command_id':100,
                    'keys':[dict(key='u',code=22,index=0,entity_id=15,mods=0,context='watercraft')]})
        d=self.c.prepare(self.f,0,self.now);self.assertEqual(d['auxiliary']['name'],'damage_control')
        self.assertEqual(d['auxiliary']['key'],'u')
        io=FakeInput();self.c.execute(d,io,0)
        self.f['sequence']+=1;self.f['game_clock']+=.5
        after=self.c.prepare(self.f,3.1,self.now)
        self.assertFalse(after['acknowledgments'][0]['confirmed'])
        self.assertNotEqual((after['auxiliary'] or {}).get('name'),'damage_control')

    def test_unseen_or_friendly_targets_do_not_get_locked(self):
        team=self.f['own_ship']['teamId']
        for s in self.f['visible_ships']:s['teamId']=team
        d=self.c.prepare(self.f,0,self.now)
        self.assertEqual(d['contacts'],[]);self.assertIsNone(d['auxiliary'])

    def test_lost_enemy_remains_navigation_threat_but_not_weapon_focus(self):
        visible=self.c.prepare(self.f,0,self.now)
        enemy=visible['focus_id'];self.assertIsNotNone(enemy)
        self.f['sequence']+=1;self.f['game_clock']+=.5
        self.f['visible_ships']=[s for s in self.f['visible_ships'] if s['uiId']!=enemy]
        self.f['components']['visible_entities'].pop(str(enemy),None)
        lost=self.c.prepare(self.f,.5,self.now)
        self.assertIsNone(lost['focus_id']);self.assertIsNone(lost['auxiliary'])
        self.assertIsNone(lost['view_action'])
        self.assertIn(enemy,lost['tactical_intent']['remembered_threat_ids'])
        self.assertNotIn(enemy,lost['tactical_intent']['observed_enemy_ids'])
        self.assertFalse(lost['contacts'][0]['can_target'])

    def test_slow_decision_cannot_execute_after_observation_expires(self):
        d=self.c.prepare(self.f,0,self.now);io=FakeInput()
        with self.assertRaises(ValueError):self.c.execute(d,io,3)
        self.assertEqual(io.actions,[])

    def test_camera_changes_do_not_change_navigation_or_target_selection(self):
        visible=self.c.prepare(self.f,0,self.now)
        altered=copy.deepcopy(self.f)
        for row in altered['components']['global']['camera']:
            row['data']['yaw']=0;row['data']['isBinocular']=True
        for entity in altered['components']['visible_entities'].values():
            if 'screenPosition' in entity:
                entity['screenPosition']['behindCamera']=True
                entity['screenPosition']['position']={'x':-5000,'y':9000}
        other=CombatLoop(self.c.profile,self.c.arena,ROOT/'assets/parameters/13699633',
                         self.c.binding,self.c.blocked,verify_loadout=False)
        offscreen=other.prepare(altered,0,self.now)
        self.assertEqual(visible['contacts'],offscreen['contacts'])
        self.assertEqual(visible['focus_id'],offscreen['focus_id'])
        self.assertEqual(visible['motion'],offscreen['motion'])
        self.assertEqual(visible['navigation'],offscreen['navigation'])
        self.assertEqual(visible['tactical_intent'],offscreen['tactical_intent'])
        self.assertEqual(visible['auxiliary']['kind'],'secondary_lock')
        self.assertIsNone(offscreen['auxiliary'])
        self.assertEqual(offscreen['view_action']['kind'],'camera_track')

    def test_background_planning_never_calls_shared_aim_or_actuator(self):
        from unittest.mock import Mock
        schema=json.loads((ROOT/'assets/ui/13699633/weapon-ui-schema.json').read_text())
        self.c.weapons=SimpleNamespace(ui_schema=schema,prepare=Mock(side_effect=AssertionError('aim touched by planner')))
        self.c.main_executor=SimpleNamespace(synchronize=Mock(side_effect=AssertionError('actor touched by planner')),
                                            interrupt=Mock(side_effect=AssertionError('actor touched by planner')))
        result=self.c.prepare(self.f,0,self.now,planning_only=True)
        self.assertIn('orders',result['weapon_preparation'])
        self.assertIsNone(result['view_action'])
        self.c.weapons.prepare.assert_not_called()
