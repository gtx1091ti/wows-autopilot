"""Cross-mode duty tests use replay fixtures, stubbed input and temporary files."""
from contextlib import ExitStack
from copy import deepcopy
from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
from unittest import TestCase
from unittest.mock import Mock, patch

from tests import test_asymmetric_host as host, test_external_tasks as external
from tests import test_port_preparation as dock, test_fleet_runtime as fleet
from tests.menu_transport import deliver_menu_press
from tools import auto_task_daemon as daemon
from tools.prepare_asymmetric_battle import staged_hud
from tools.queue_asymmetric_port import process_port
from wows_autopilot import asymmetric_battle_plan as battle
from wows_autopilot.duty_plan import (allowed_ship,
    ASYM, COOP, COOP_SOURCE, MODE_IDS, MODE_TYPES, freeze_plan, step_at,
    requires_switch, task_step, validate_step, step_matches)
from wows_autopilot.port_flow import PortFlow, PortPreparationBlocked
from wows_autopilot.ship_identity import SHIP_CHOICES,DUTY_CHOICES,KNIFE_SHIPS,DUTY_DESTROYERS
from wows_autopilot.training_scope import validate_asymmetric_battle_binding


def card(mode, ship, count=1):
    return dict(mode=mode, ship_choice=ship, count=count)


def mode_row(mode):
    return dict(type=MODE_TYPES[mode],battleTypeGameParamId=MODE_IDS[mode],status=0,
                **({'event':'PCVE027'} if mode==ASYM else {}))


PLAN=[card(COOP,4,2),card(COOP,6,1),card(ASYM,3,1),card(ASYM,0,2)]


class PlanTests(TestCase):
    def test_order_legacy_and_invalid(self):
        self.assertEqual(freeze_plan({'count':0,'ship_choice':2}),[card(ASYM,2)])
        for bad in [None, [], 'damaged', [{}], [card(3,1)], [card(True,1)],
                    [card(COOP,len(SHIP_CHOICES))], [card(ASYM,8)], [card(COOP,True)], [card(ASYM,0,0)],
                    [card(COOP,0,1000)], [card(COOP,3)]*2]:
            with self.subTest(value=bad),self.assertRaises(ValueError):
                freeze_plan(dict(daily_plan=bad,count=3))
        plan=freeze_plan(dict(daily_plan=PLAN))
        for n, p in enumerate([(2,4,0),(2,4,1),(2,6,0),(1,3,0),(1,0,0),(1,0,1)]):
            item=step_at(plan,n)
            self.assertEqual((item['mode'],item['ship_choice'],item['offset']),p)
            self.assertTrue(step_matches(dict(daily_plan=PLAN),item))
            self.assertEqual(requires_switch(dict(daily_plan=plan,completed=n,count=6)),n in (2,3,4))
        self.assertIsNone(step_at(plan,6))
        with self.assertRaises(ValueError):validate_step(dict(step_at(plan,1),offset=2))
        with self.assertRaises(ValueError):step_at(plan,7)
        self.assertFalse(step_matches(dict(daily_plan=PLAN[::-1]),step_at(plan,0)))

    def test_native_plan_order_and_external_transfer(self):
        e=external.ExternalTasks()
        e.setUp();self.addCleanup(e.doCleanups)
        mod=e.load()
        parse=mod.read_prefs.__globals__['daily_schedule']
        choices=mod.read_prefs.__globals__['SHIP_CHOICES']
        self.assertEqual(choices, SHIP_CHOICES)
        for mode in (ASYM, COOP):
            cells={'gtxap_plan_first':mode, f'gtxap_plan_c{mode}18':1003,
                   f'gtxap_plan_c{mode}16':2002, f'gtxap_plan_c{mode}17':3001}
            self.assertEqual(parse(cells,0,1),[card(mode,17,3),card(mode,15,2),card(mode,16,1)])
        self.assertEqual(parse({'gtxap_plan_first':1,'gtxap_plan_c13':1001,
                                'gtxap_plan_c23':1002},1,1),[card(ASYM,0,1),card(COOP,0,2)])
        self.assertEqual(parse({'gtxap_plan_first':1,'gtxap_plan_c19':1001},0,1),[])
        data={'gtxap_plan_first':2,'gtxap_plan_c27':2001,'gtxap_plan_c25':1002,
              'gtxap_plan_c13':2002,'gtxap_plan_c14':1001}
        self.assertEqual(parse(data,2,7),PLAN)
        self.assertEqual(parse(dict(data,gtxap_plan_c27=1003),2,7),[])
        self.assertEqual(parse({'gtxap_plan_first':1},2,7),[])
        self.assertEqual(parse({},1,3),[card(ASYM,1,3)])
        request=dict(schema=1,ship_choice=4,count=2,guard=True,login_start=True,
                     exit_when_done=False,daily_plan=PLAN)
        (e.folder/'external-task.json').write_text(json.dumps(request))
        mod.read_prefs()
        state=json.loads((e.folder/'auto-task.json').read_bytes())
        self.assertEqual(freeze_plan(state),PLAN)
        # Editing the order while count, legacy ship and run token stay the same must publish.
        request['daily_plan']=PLAN[::-1]
        (e.folder/'external-task.json').write_text(json.dumps(request))
        mod.read_prefs()
        self.assertEqual(json.loads((e.folder/'auto-task.json').read_bytes())['daily_plan'],PLAN[::-1])

    def test_external_roster_agrees_with_native_and_frozen_plans(self):
        import re
        from wows_autopilot.ship_identity import (PORT_SHIPS, DUTY_CHOICES, KLEBER_FAMILY,
                                                   MARCEAU, desired_ship)
        panel = (Path(__file__).resolve().parents[1]/'installer/TaskPanel.cs').read_text('utf-8')
        choices = [int(v) for v in re.search(r'Choices=\{([0-9,]+)\}',panel).group(1).split(',')]
        names = re.findall(r'"([^"]+)"',panel.split('ShipNames={',1)[1].split('};',1)[0])
        self.assertEqual(len(names),len(choices))
        self.assertEqual(set(choices),DUTY_CHOICES)
        self.assertEqual(desired_ship(20),MARCEAU)
        self.assertNotIn(7,DUTY_CHOICES)
        self.assertEqual([desired_ship(n) for n in choices[choices.index(8):]],list(KLEBER_FAMILY))
        for choice,label in zip(choices[1:],names[1:]):
            self.assertTrue(label.endswith(' '+PORT_SHIPS[desired_ship(choice)]))
        for old in ({'ship_choice':7}, {'daily_plan':[card(COOP,1),card(COOP,7)]}):
            with self.assertRaises(ValueError):
                freeze_plan(old)
        with self.assertRaises(ValueError):
            desired_ship(7)
        self.assertIsNone(desired_ship(0))

    def test_knife_modes_do_not_share_the_last_picker_card(self):
        e=external.ExternalTasks()
        e.setUp();self.addCleanup(e.doCleanups)
        mod=e.load()
        read=mod.read_prefs.__globals__['daily_schedule']
        raw={'gtxap_plan_first':2,'gtxap_plan_c29':1001,'gtxap_plan_c18':1002}
        self.assertEqual(read(raw,8,1),[])
        self.assertEqual(read({},7,1),[])
        self.assertEqual(read(dict(raw,gtxap_plan_c18=0),8,1),[card(COOP,8)])
        for choice in (7,8,18,19):
            slot=choice+1
            for mode in (COOP,ASYM):
                expected=[card(mode,choice)] if mode==COOP and choice!=7 else []
                self.assertEqual(read({'gtxap_plan_first':mode,f'gtxap_plan_c{mode}{slot}':1001},choice,1),expected)
                if not expected:
                    with self.assertRaises(ValueError):freeze_plan({'daily_plan':[card(mode,choice)]})
        self.assertEqual(read(dict(raw,gtxap_plan_c19=2001),8,1),[])
        self.assertEqual(read({},8,1),[])
        args=dict(schema=1,ship_choice=8,count=1,guard=True,login_start=True,exit_when_done=False)
        for mode in (COOP,ASYM):
            cards=[card(mode,8)]
            (e.folder/'external-task.json').write_text(json.dumps(dict(args,daily_plan=cards)))
            mod.read_prefs()
            self.assertEqual(mod.daily_plan,cards if mode==COOP else [])

    def test_native_dispatch_and_zero_parameter_separate_from_idle_or_random(self):
        e=external.ExternalTasks()
        e.setUp();self.addCleanup(e.doCleanups)
        mod=e.load()
        mod.daily_plan=deepcopy(PLAN)
        mod.ship_choice=1
        mod.allowed_selection.__globals__['dock']=NS(getActiveShipId=lambda:SHIP_CHOICES[1])
        types=('windowManager','gamefaceGlobalState','route','shipSelection','battleType','ship','ownShip','eventBattleState')
        mod.cc=NS(**{k:k for k in types})
        keys=('port','main','battle_type_chooser_hide','balancer','research','ship_preview',
              'default_ship_preview','collection_preview','custom_ship_preview','management','exterior','profile',
              'battle_type_chooser_show')
        coop=NS(selected=False,**mode_row(COOP))
        random=NS(selected=True,type='RandomBattle',battleTypeGameParamId=0,status=0)
        groups=dict(windowManager=[dict(windowManager=NS(windowQueue=['ChatNotificationsPanel']))],
          gamefaceGlobalState=[dict(gamefaceGlobalState=NS(gamefaceHasControl=False))],
          route=[dict(route=NS(name=n,isActive=n in keys[:3])) for n in keys],
          shipSelection=[dict(shipSelection=NS(currentShipId=SHIP_CHOICES[1]))],
          battleType=[dict(battleType=coop),dict(battleType=random)],
          ownShip=[dict(ship=NS(id=pid),ownShip=NS(isLocked=False)) for pid in SHIP_CHOICES[1:] if pid is not None])
        e.hub.getEntityCollections.side_effect=lambda name:groups.get(name,[])
        req=dict(step=step_at(PLAN,2),from_type='RandomBattle',from_mode=0,from_ship=SHIP_CHOICES[1],action='mode')
        self.assertEqual(mod.allowed_selection(req),dict(shipId=0,modeId=-1))
        mod.cc.surveyData='surveyData'
        groups['surveyData']=[dict(surveyData=NS(type='radio',answered=False))]
        self.assertIsNone(mod.allowed_selection(req))
        self.assertEqual(mod.allowed_selection(dict(req,closed_survey=True)),dict(shipId=0,modeId=-1))
        groups['windowManager'][0]['windowManager'].windowQueue.append('InGameSurveyWindow')
        self.assertIsNone(mod.allowed_selection(dict(req,closed_survey=True)))
        groups['windowManager'][0]['windowManager'].windowQueue.pop()
        groups.pop('surveyData')
        req.update(action='ship',ship=SHIP_CHOICES[6])
        self.assertIsNone(mod.allowed_selection(req))
        random.selected=False;coop.selected=True
        self.assertIsNone(mod.allowed_selection(req))
        req['from_type']='CooperativeBattle'
        self.assertEqual(mod.allowed_selection(req),dict(shipId=SHIP_CHOICES[6],modeId=0))
        self.assertIsNone(mod.allowed_selection(dict(req,ship=SHIP_CHOICES[4])))
        self.assertIsNone(mod.allowed_selection(dict(req,step=step_at(PLAN,3))))
        # A disabled mode only releases the planned ship, and only from an unsupported dock ship.
        coop.status=3
        self.assertIsNone(mod.allowed_selection(req))
        random.selected=True;coop.selected=False
        hill=3765319664
        groups['shipSelection'][0]['shipSelection'].currentShipId=hill
        mod.allowed_selection.__globals__['dock']=NS(getActiveShipId=lambda:hill)
        req.update(from_type='RandomBattle',from_ship=hill)
        self.assertEqual(mod.allowed_selection(req),dict(shipId=SHIP_CHOICES[6],modeId=0))
        self.assertIsNone(mod.allowed_selection(dict(req,ship=SHIP_CHOICES[4])))
        self.assertIsNone(mod.allowed_selection(dict(req,action='mode')))
        coop.status=0
        self.assertIsNone(mod.allowed_selection(req))
        self.assertEqual(mod.allowed_selection(dict(req,action='mode')),dict(shipId=0,modeId=-1))

    def test_full_capacity_is_not_clipped_to_one_card(self):
        plan=[card(m,s,999) for m in (2,1) for s in sorted(DUTY_CHOICES) if s==0 or allowed_ship(SHIP_CHOICES[s],m)]
        self.assertEqual(len(plan),47)  # 21 for both modes, three co-op only and two wildcards
        self.assertLess(len(json.dumps(dict(daily_plan=plan))),3000)
        self.assertEqual(step_at(freeze_plan(dict(daily_plan=plan)),len(plan)*999-1)['offset'],998)


class DockTests(TestCase):
    def setUp(self):
        self.t=t=dock.PreparePortTests()
        t.setUp();self.addCleanup(t.doCleanups)
        t.fields['inventory']=dict(ships=[dict(id=pid,locked=False) for pid in SHIP_CHOICES[1:] if pid is not None],
                                   modes=[mode_row(ASYM),mode_row(COOP),dict(type='RandomBattle',status=0,battleTypeGameParamId=0)])
        self.path=t.flow.task.with_name('port-request.json')
        self.cards=deepcopy(PLAN)

    def begin(self,n):
        t=self.t
        t.flow=PortFlow(t.root/'13699633/res_mods/PnFMods/TelemetryProbe',clock=lambda:t.now,
                        native=True,prepare=True,duty_step=step_at(self.cards,n))
        self.tick()

    def tick(self,change=True):
        t=self.t
        t.publish(change)
        state=json.loads(t.flow.task.read_bytes())
        state.update(native_selection=1,prefs_ready=True,ship_choice=self.cards[0]['ship_choice'],daily_plan=self.cards)
        t.flow.task.write_text(json.dumps(state))

    def submit(self,n):
        t=self.t;self.begin(n)
        actions=[];io=Mock()
        io.click.side_effect=deliver_menu_press
        receipt=t.root/('attempt%d.json'%n)
        def advance(_):
            if t.seq>180:raise AssertionError('could not confirm preparation')
            if not self.path.exists():return self.tick(False)
            req=json.loads(self.path.read_bytes())
            if req['action'] in actions:return self.tick(False)
            self.assertEqual(req['step'],step_at(self.cards,n))
            self.assertEqual(req['from_type'],t.mode['type'])
            actions.append(req['action'])
            if req['action']=='mode':t.mode.update(mode_row(req['step']['mode']))
            else:t.ship(req['ship'])
            self.tick()
        with patch('tools.queue_asymmetric_port.time.sleep',side_effect=advance):
            process_port('trial',receipt,io,Mock(),Mock(),Mock(side_effect=AssertionError('OCR')),
                         flow=t.flow,staged_return=True,header=t.head)
        io.click.assert_called_once()
        request=json.loads(receipt.read_bytes())
        self.assertEqual(request['origin']['duty_mode'],step_at(self.cards,n)['mode'])
        self.assertEqual(request['duty_step'],step_at(self.cards,n))
        self.assertEqual(request['selected_ship_id'],t.fields['active_ship'])
        return actions

    def test_knife_duty_dock_switches_and_never_falls_back_to_kleber_in_event(self):
        self.t.ship(SHIP_CHOICES[1])
        self.cards=[card(ASYM,3),card(COOP,8),card(ASYM,0)]
        for n,item in enumerate(self.cards):
            self.submit(n)
            self.assertEqual(self.t.fields['active_ship'],SHIP_CHOICES[item['ship_choice'] or 1])
        self.t.fields['inventory']['ships']=[dict(id=SHIP_CHOICES[8],locked=False)]
        self.t.ship(SHIP_CHOICES[8])
        self.begin(2)
        self.t.observe()
        self.t.now+=7
        self.tick(False)
        with self.assertRaisesRegex(PortPreparationBlocked,'wait_for_ship'):
            self.t.observe()

    def test_queue_order_same_mode_and_cross_mode_with_zero_id_collision(self):
        t=self.t;t.ship(SHIP_CHOICES[1])
        t.mode.update(type='RandomBattle',battleTypeGameParamId=0)
        self.assertEqual(self.submit(0),['mode','ship'])
        self.assertEqual((t.mode['type'],t.fields['active_ship']),('CooperativeBattle',SHIP_CHOICES[4]))
        self.assertEqual(self.submit(2),['ship'])
        self.assertEqual(t.fields['active_ship'],SHIP_CHOICES[6])
        self.assertEqual(self.submit(3),['mode','ship'])
        self.assertEqual((t.mode['type'],t.fields['active_ship']),('EventBattle',SHIP_CHOICES[3]))
        self.assertEqual(self.submit(4),[])

    def test_changed_order_before_selection_does_not_retarget(self):
        self.begin(0);self.cards.reverse();self.tick()
        with self.assertRaisesRegex(PortPreparationBlocked,'schedule_changed'):self.t.flow.read()

    def test_card_denials_never_choose_another_ship_or_another_mode(self):
        t=self.t
        for why in ('wait_for_mode','wait_for_ship'):
            t.fields['inventory']['modes'][1]['status']=1 if why=='wait_for_mode' else 0
            t.fields['inventory']['ships'][3]['locked']=why=='wait_for_ship'
            self.begin(0)
            t.observe()
            t.now+=7;self.tick(False)
            with self.assertRaisesRegex(PortPreparationBlocked,why):t.observe()
            self.assertFalse(self.path.exists())

    def test_return_only_accepts_coop_without_queuing(self):
        t=self.t;t.mode.update(mode_row(COOP))
        t.flow=PortFlow(t.root/'13699633/res_mods/PnFMods/TelemetryProbe',clock=lambda:t.now)
        self.tick()
        t.flow.observe(t.visual,return_only=True)
        self.tick(False)
        a=t.flow.observe(t.visual,return_only=True)
        self.assertEqual(a,('port_verified',None))
        t.flow.recheck(a)
        t.visual.assert_not_called()


class BindingTests(TestCase):
    @classmethod
    def setUpClass(cls):
        host.AsymmetricPlanTests.setUpClass()

    def fixture(self,kind,choice):
        h=host.AsymmetricPlanTests()
        f=h.fixture()
        info=f.frame['components']['global']['battleInfo'][0]['data']
        info.update(battleType=MODE_TYPES[kind],battleTypeGameParamsId=MODE_IDS[kind])
        if kind==COOP:info['scenario']='domination_3point'
        f.stage['duty_step']=step_at([card(kind,choice)],0)
        pid=SHIP_CHOICES[choice]
        if choice==1:return h,f
        own=f.frame['own_ship']
        # All three Pan-American tech-tree hulls have the native start boost.
        ship_parts=[fleet.STEER] if choice in (3,9,10) else [fleet.ENGINE]
        own['loadout']=fleet.frame(pid,ship_parts,[fleet.FLAG])['own_ship']['loadout']
        from wows_autopilot.ship_roles import role_for
        from wows_autopilot.fleet_weapons import battery
        from wows_autopilot.fleet_motion import catalogue
        from wows_autopilot.ship_identity import unlimited_damage_control,KHABAROVSK
        own['subtype']=role_for(pid).ship_class
        if battery(pid).get('hulls'):
            ids=catalogue()['ships'][str(pid)]['hull']['A_Hull']['units']
            own['loadout']['installed_modules']=dict(owner=own['uiId'],ship_id=pid,ids=ids)
        fleet.armed(f.frame,pid)
        own['weapon_ranges']['own_parameter_id']=pid
        f.hud['own_parameter_id']=pid
        if unlimited_damage_control(pid):
            for c in own['consumables']:
                if 'CrashCrew' in c['icon']:c['num']=-1
            ui_rows=f.frame['components']['global']['battleConsumable']
            for c in ui_rows:
                if c['data']['type']==0:c['data'].update(ident='consumable_PCY009_CrashCrewPremium',currentCharge=-1)
                if c['data']['type']==8 and pid==KHABAROVSK:
                    c['data'].update(ident='consumable_PCY010_RegenCrew_Eheal_Premium',workTime=20.)
            if choice!=6:
                own['consumables']=[c for c in own['consumables'] if 'Sonar' not in c['icon']]
                ui_rows[:]=[c for c in ui_rows if c['data']['type']!=10]
        f.world=replace(f.world,ships=tuple(replace(s,parameter_id=pid) if s.own else s for s in f.world.ships))
        if pid in DUTY_DESTROYERS:
            f.frame['components']['global'].pop('shipATBA',None)
            f.hud['secondary_not_applicable']=True
        return h,f

    def test_torpedo_role_bound_only_in_authorized_mode(self):
        from tools.run_director_training import combat_stack
        from wows_autopilot.knife_runtime import KnifeRuntime
        from wows_autopilot.fleet_motion import KnifeModels,replay_motion_model
        for mode,index in ((COOP,8),(COOP,18),(COOP,19)):
            h,f=self.fixture(mode,index)
            ready=staged_hud(f.stage,f.frame,f.window,f.now)
            self.assertTrue(ready['ready'],ready)
            self.assertTrue(ready['marker']['secondary_not_applicable'])
            plan=h.bind(f)
            args=h.args()
            with self.assertRaises(ValueError):battle.validate_bound_plan(plan,args)
            args.secondary=False
            battle.validate_bound_plan(plan,args)
            battle.validate_asymmetric_frame(f.frame,plan,now_utc=f.now)
            self.assertIs(combat_stack(plan,True)[2],KnifeRuntime)
            self.assertEqual(plan['max_main_fire_events'],args.shots)
            self.assertEqual(plan['max_main_fire_clicks'],2*args.shots)
            self.assertEqual(plan['combat_profile']['main_ammunition'],'HE')
            with self.assertRaises(ValueError):
                battle.validate_bound_plan(dict(plan,structured_fire_validation_authorized=False),args)
            with self.assertRaises(ValueError):
                battle.validate_bound_plan(dict(plan,max_main_fire_clicks=1),args)
            self.assertEqual(plan['max_secondary_locks'],0)
            model,_=KnifeModels(plan['motion_loadout']).for_world(f.world)
            self.assertEqual(replay_motion_model(model.replay_recipe).identity,model.identity)
        h,f=self.fixture(COOP,8)
        f.frame['components']['global']['battleInfo'][0]['data'].update(battleType=MODE_TYPES[ASYM],
            battleTypeGameParamsId=MODE_IDS[ASYM],scenario='asymm_3point_coop')
        f.stage['duty_step']=step_at([card(ASYM,0)],0)
        with self.assertRaisesRegex(ValueError,'eligible'):staged_hud(f.stage,f.frame,f.window,f.now)
        del f.stage['duty_step']
        with self.assertRaisesRegex(ValueError,'eligible'):staged_hud(f.stage,f.frame,f.window,f.now)

    def test_knife_speed_bonus_follows_observation_not_account(self):
        from wows_autopilot.fleet_motion import KnifeModels, replay_motion_model
        h,f=self.fixture(COOP,8)
        family=KnifeModels(h.bind(f)['motion_loadout'])
        for active in (False,True):
            for maximum in ((55.,59.4) if active else (46.2,50.6)):
                model,_=family.for_world(NS(mobility=(maximum,None,active)))
                self.assertAlmostEqual(model.parameters.propulsion.max_forward,maximum)
                self.assertEqual(bool(model.after_boost),active)
                self.assertEqual(replay_motion_model(model.replay_recipe).identity,model.identity)

    def test_knife_engine_boost_follows_equipped_slot_not_a_fixed_key(self):
        for mode,index in ((COOP,8),(COOP,18),(COOP,19)):
            h,f=self.fixture(mode,index)
            boost='PCY015_SpeedBoosterPremium'
            f.frame['own_ship']['consumables'].insert(1,dict(icon=boost,currentState=0,num=3))
            rows=f.frame['components']['global']['battleConsumable']
            rows.append(dict(entity_id=901,data=dict(index=3,ident='consumable_'+boost,
                id=4278362032,type=3,currentCharge=3,state=0,selectedActivationMode=1,
                isLocked=False,ownerSquadronId=-1,cmd_name='CMD_CONSUMABLE_3',
                command_binding=dict(state='observed',command_id=103,
                keys=[dict(index=0,entity_id=902,code=22,key='u',context='watercraft',mods=0)]))))
            f.world=replace(f.world,telegraph=4,speed_knots=12.)
            plan=h.bind(f)
            self.assertEqual(plan['consumable_limits']['engine_boost'],3)
            self.assertNotIn('auxiliary_boost',plan['consumable_limits'])
            obs=plan['initial_consumable_observations']['engine_boost']
            self.assertEqual(obs['key'],'u')
            self.assertTrue(obs['eligible'])
            for gear in (0,-1,2):
                f.world=replace(f.world,telegraph=gear,speed_knots=0.)
                self.assertTrue(h.bind(f)['initial_consumable_observations']['engine_boost']['eligible'])

    def test_both_modes_bind_all_registered_real_ids(self):
        from wows_autopilot.ship_identity import DUTY_CHOICES
        for choice in sorted(s for s in DUTY_CHOICES if s and SHIP_CHOICES[s] not in KNIFE_SHIPS):
            for kind in (ASYM,COOP):
                with self.subTest(mode=kind,ship=choice):
                    h,f=self.fixture(kind,choice)
                    ready=staged_hud(f.stage,f.frame,f.window,f.now)
                    self.assertTrue(ready['ready'],ready)
                    plan=h.bind(f)
                    args=h.args()
                    args.secondary=SHIP_CHOICES[choice] not in DUTY_DESTROYERS
                    battle.validate_bound_plan(plan,args)
                    self.assertEqual(plan['battle_identity']['own_parameter_id'],SHIP_CHOICES[choice])
                    self.assertEqual(plan['duty_step'],f.stage['duty_step'])
                    self.assertEqual(plan['battle_binding']['source']==COOP_SOURCE,kind==COOP)
                    battle.validate_asymmetric_frame(f.frame,plan,now_utc=f.now)
                    ui=battle.BoundAsymmetricWeaponUI(plan)
                    self.assertEqual(ui.plan['duty_step'],plan['duty_step'])
                    self.assertIsNot(ui.plan['duty_step'],plan['duty_step'])
                    battle.validate_asymmetric_frame(f.frame,ui.plan,now_utc=f.now)
                    changed=deepcopy(plan)
                    changed['duty_step']=step_at([card(3-kind,choice)],0)
                    with self.assertRaises(ValueError):battle.validate_bound_plan(changed,h.args())

    def test_coop_requires_explicit_plan_and_preserves_map_hud_and_ship_guards(self):
        h,f=self.fixture(COOP,1)
        plan=h.bind(f)
        b=plan['battle_binding']
        self.assertEqual(validate_asymmetric_battle_binding(b,build='13699633',map_name=b['mapName']),b)
        with self.assertRaises(ValueError):battle.observed_battle_binding(f.frame)
        for change in [dict(battleType='RandomBattle'),dict(battleType='TrainingBattle'),
                       dict(battleType='PVEBattle'),dict(battleTypeGameParamsId=False),dict(isReplayPlaying=True),
                       dict(mapName='IDS_SPACES/UNSUPPORTED'),dict(scenario='ST_Test'),
                       dict(battleTypeGameParamsId=4266503088),dict(scenario='asymm_3point_coop')]:
            altered=deepcopy(f.frame)
            altered['components']['global']['battleInfo'][0]['data'].update(change)
            with self.subTest(change=change),self.assertRaises(ValueError):
                battle.validate_asymmetric_frame(altered,plan,now_utc=f.now)
        f.stage['duty_step']=step_at([card(COOP,3)],0)
        with self.assertRaisesRegex(ValueError,'scheduled ship'):h.bind(f)


class ScheduleLifecycleTests(TestCase):
    def setUp(self):
        scope=ExitStack();self.addCleanup(scope.close)
        self.root=Path(scope.enter_context(TemporaryDirectory()))
        for name,path in [('WORK',self.root),('STOP',self.root/'stop')]:
            scope.enter_context(patch.object(daemon,name,path))
        for obj,attr in [(daemon.threading,'Thread'),(daemon,'OperatorInput'),(daemon,'game_window')]:
            scope.enter_context(patch.object(obj,attr))
        self.spawn=scope.enter_context(patch.object(daemon.subprocess,'Popen'))
        self.o=daemon.Daemon()
        self.o.note=Mock()
        self.o.session='owned'
        self.o.start_task(dict(daily_plan=deepcopy(PLAN),count=2),'login')
        self.assertEqual(self.o.task['count'],6)

    def reap(self,kind,n,record):
        o=self.o;o.child_kind=kind
        o.child=Mock(pid=12);o.child.poll.return_value=0
        o.child_log=self.root/'trial.log'
        o.child_log.write_text(json.dumps(record),encoding='utf8')
        o.reap(dict(session='owned',battle_seq=n,in_battle=kind!='final_port'))

    def test_contact_reentry_card_switch_receipt_and_final_return(self):
        o=self.o
        for number in range(1,7):
            kind='take_over' if number in (2,6) else 'next_battle'
            o.launch(kind)
            args=self.spawn.call_args
            step=json.loads(args.kwargs['env']['WOWS_DUTY_STEP'])
            self.assertEqual(step,step_at(PLAN,number-1))
            self.assertEqual('--auto-queue' in args.args[0],kind=='next_battle')
            o.battle_key=(o.session,number)
            self.reap(kind,number,dict(completion=daemon.BATTLE_DONE[number%2]))
            self.assertEqual(o.task['completed'],number)
            self.assertEqual(bool(o.task.get('switch_port')),number in (2,3,4))
            self.assertEqual(bool(o.task.get('final_port')),number in (2,3,4,6))
            if not o.task.get('final_port'):continue
            with self.assertRaises(RuntimeError):o.launch('next_battle')
            o.launch('final_port')
            args=self.spawn.call_args
            self.assertNotIn('WOWS_DUTY_STEP',args.kwargs['env'])
            self.assertIn('--final-port',args.args[0])
            self.assertNotIn('--auto-queue',args.args[0])
            self.reap('final_port',number,dict(verified_port=True,queue_clicks=0,battle_serial=number))
            if number<6:
                self.assertEqual(task_step(o.task),step_at(PLAN,number))
                self.assertIsNone(o.dead_exit)
                self.assertFalse(o.task.get('final_port'))
        self.assertIsNone(o.task)
        self.assertIn('已返回港口',o.result)

    def test_duplicate_done_and_stale_return_do_not_release_next_card(self):
        o=self.o;o.battle_key=(o.session,1)
        for k in range(2):
            self.reap('next_battle',1,dict(completion='own_ship_destroyed'))
        self.assertEqual(o.task['completed'],1)
        o.battle_key=(o.session,2)
        self.reap('take_over',2,dict(completion='own_ship_destroyed'))
        o.launch('final_port')
        self.reap('final_port',2,dict(verified_port=True,queue_clicks=0,battle_serial=1))
        self.assertIsNone(o.task)
        self.assertIn('未能确认回港',o.result)

    def test_operator_takeover_wins_at_switch_boundary(self):
        o=self.o;o.battle_key=(o.session,2)
        o.task.update(completed=1,stop_after_battle=True,stop_key='Home')
        self.reap('take_over',2,dict(completion='own_ship_destroyed'))
        self.assertIsNone(o.task)
        self.assertIn('Home',o.result)
        self.spawn.assert_not_called()
