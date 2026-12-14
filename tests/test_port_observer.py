import datetime
import json
from pathlib import Path
import runpy
import tempfile
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock
from wows_autopilot.port_observation import inspect_port, inspect_continuation, next_battle_observed, PortReturnReceipt
from tools.audit_port_bindings import inspect_markup


class ReceiptTests(unittest.TestCase):
    def setUp(self):
        sample=json.loads((Path(__file__).parent/'fixtures/port-observer-13699633.json').read_bytes())
        records=sample['changes']
        self.base=dict(read_only=True,session=0.,schema=1,in_battle=False)
        self.before=dict(self.base,changes=records[:1],**sample['heartbeats'][0])
        self.after=dict(self.base,changes=records,**sample['heartbeats'][1])
        self.first=dict(self.after,seq=records[-1]['seq'],at=records[-1]['at'])
        self.args=dict(session=0.,issued_at=self.before['at'],build=sample['build'])
        self.receipt=PortReturnReceipt(self.before,**self.args)

    def test_live_change_needs_independent_heartbeat(self):
        self.assertEqual(self.receipt.observe(self.first,now=self.first['at']),'pending')
        self.assertEqual(self.receipt.observe(self.first,now=self.first['at']),'pending')
        self.assertEqual(self.receipt.observe(self.after,now=self.after['at']),'port_observed')
        self.assertEqual(self.receipt.observe(self.after,now=self.after['at']+20),'port_observed')

    def test_skipped_disconnect_blocks_a_return_receipt(self):
        sample=dict(self.first,last_disconnect_seq=self.first['seq'])
        self.assertEqual(self.receipt.observe(sample,now=sample['at']),'context_changed')
        self.assertEqual(self.receipt.observe(self.after,now=self.after['at']),'context_changed')

    def test_old_receipt_is_never_reused_after_restart(self):
        self.assertEqual(self.receipt.observe(dict(self.first,session=1),now=self.first['at']),'session_changed')
        self.assertEqual(self.receipt.observe(self.after,now=self.after['at']),'session_changed')

    def test_result_entity_survives_closing_the_results_window(self):
        # Port cycle 1: rows 323 and 335 hold the same result. Only the
        # foreground window changed, and the quit event belongs to battle 1.
        s=self.after
        s.update(battle_serial=1,transitions=[dict(kind='quit',serial=1,at=140.)])
        f=s['changes'][-1]['fields']
        f['battleResultsStructured']=dict(state='observed',count=1,rows=[dict(shipId=4074714928)])
        def read():
            return inspect_port(s,session=0.,now=s['at'],build='13699633')
        self.assertEqual(read()['phase'],'port_candidate')
        self.assertTrue(read()['previous_result_retained'])
        window=f['windowManager']['rows'][0]['windows']
        window['top']='ResultsScreen'
        self.assertEqual(read()['phase'],'results')
        window['top']='OtherScreen'
        self.assertEqual(read()['phase'],'review')
        window['top']='ChatNotificationsPanel'
        s['transitions'][0]['serial']=2
        self.assertEqual(read()['phase'],'review')
        s['transitions'][0]['serial']=1
        f['battleResultsStructured']['rows'][0]['shipId']=42
        self.assertEqual(read()['phase'],'review')
        f['battleResultsStructured']['rows'][0]['shipId']=4074714928
        f['surveyData']=dict(state='observed',count=1,rows=[dict(answered=False)])
        self.assertEqual(read()['reason'],'surveyData')

    def test_disagreeing_selection_and_timeout(self):
        slow=PortReturnReceipt(self.before,**self.args)
        self.assertEqual(slow.observe(self.after,now=self.before['at']+11),'expired')
        self.after['changes'][-1]['fields']['active_ship']=0
        self.assertEqual(self.receipt.observe(self.after,now=self.after['at']),'context_changed')
        self.before['changes'][-1]['fields']['active_ship']=0
        with self.assertRaises(ValueError):
            PortReturnReceipt(self.before,**self.args)

    def test_same_label_in_wrong_owner_or_wrong_binding_is_not_evidence(self):
        node=b"""<block className="ResultsScreen"><bind name="instance"
            value="'DefaultButton'; {_label: 'IDS_AGAIN', _action: 'reenterBalancer'}"/></block>"""
        for data,expected in ((node,True),(node+node,False),(node.replace(b'_action',b'_request'),False),
                              (node.replace(b'ResultsScreen',b'Other'),False)):
            result=inspect_markup(b'<ui>'+data+b'</ui>',{'dock':['getActiveShipId']})
            self.assertEqual([r['control'] for r in result['controls'] if r['binding_verified']],
                             ['again_results'] if expected else [])
            self.assertFalse(any(r['execution_verified'] for r in result['controls']))


class PortObserverTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.file = Path(tmp.name)/'port-observation.json'
        self.clock = 0
        self.groups = {}
        self.hub = Mock(spec=['getEntityCollections','getSingleEntity'])
        self.hub.getEntityCollections.side_effect=lambda n:self.groups.get(n,[])
        self.cc = NS(shipSelection=1,battleType=2,windowManager=3,surveyData=4,loginProgress=5)
        self.env = dict(long=int,unicode=str,dataHub=self.hub,constants=NS(UiComponents=self.cc),
                        utils=NS(getModDir=lambda:tmp.name,jsonEncode=json.dumps,isFile=lambda p:True,
                                 timeNowUTC=lambda:datetime.datetime(2026,12,14)+datetime.timedelta(seconds=self.clock),
                                 getTimeFromGameStart=lambda:self.clock),
                        dock=NS(getActiveShipId=lambda:4074714928),
                        callbacks=Mock(spec=['perTick','cancel']),events=Mock(spec=['onBattleShown','onBattleEnd','onBattleQuit','onSFMEvent']))
        self.mod = runpy.run_path(str(Path(__file__).parents[1]/'sandbox/PortObserver/Main.py'),
                                 init_globals=self.env)
        self.instance = self.mod['instance']

    def read(self):
        self.instance.tick()
        return json.loads(self.file.read_bytes())

    def test_routes_are_bounded_and_only_whitelisted_flags_survive(self):
        self.cc.route=27
        self.groups['route']=[{27:NS(name=name,isActive=flag)} for name,flag in
                              [('main',True),('balancer',False),('port',True),('private',True)]]
        data=self.read()['changes'][-1]['fields']['port_routes']
        self.assertEqual(data,{'state':'observed','flags':{'main':True,'balancer':False,'port':True}})
        self.groups['route'].append({27:NS(name='balancer',isActive=True)})
        self.clock+=1.
        self.assertEqual(self.read()['changes'][-1]['fields']['port_routes']['state'],'ambiguous')
        self.groups['route']=[None]*513
        self.clock+=1.
        self.assertEqual(self.read()['changes'][-1]['fields']['port_routes']['state'],'overflow')

    def test_group_presence_never_exports_members_or_treats_missing_as_solo(self):
        read=self.mod['sample']
        self.assertEqual(read(self.hub,self.cc)['division'],'unknown')
        self.cc.division=29
        self.cc.preBattle=30
        self.groups.update(division=None,preBattle=[dict(private='not exported')])
        self.assertEqual(read(self.hub,self.cc)['division'],'unknown')
        self.groups['division']=[]
        self.assertEqual(read(self.hub,self.cc)['division'],'empty')
        terminal=read(self.hub,self.cc,True)
        self.assertEqual(terminal['preBattle'],'present')
        self.assertNotIn('division',terminal)
        self.assertNotIn('not exported',json.dumps(terminal))

    def test_matchmaker_only_reports_known_preparation_flags(self):
        read=self.mod['sample']
        self.cc.balancerInfo=31
        for rows,expected in ((None,None),([],None),([{}],None),
                              ([{31:NS(isPreparingForBattle=0)}],None),
                              ([{31:NS(isPreparingForBattle=True)}]*2,None),
                              ([{31:NS(isPreparingForBattle=True)}],True),
                              ([{31:NS(isPreparingForBattle=False,playersTotal=42)}],False)):
            self.groups['balancerInfo']=rows
            data=read(self.hub,self.cc)
            self.assertIs(data['preparing_for_battle'],expected)
            self.assertNotIn('playersTotal',str(data))
        self.assertNotIn('preparing_for_battle',read(self.hub,self.cc,True))

    def test_subscription_keeps_no_input_details_and_reads_the_documented_getter(self):
        callback=self.env['events'].onSFMEvent.call_args.args[0]
        callback('KeyDown',{'key':'private'})
        callback('DockWindowShown',{'account':'private'})
        record=self.read()
        self.assertTrue(record['sfm_subscribed'])
        self.assertEqual(record['public_methods']['dock'],['getActiveShipId'])
        self.assertIsNone(record['public_methods']['flash'])
        self.assertEqual(record['changes'][-1]['fields']['active_ship'],4074714928)
        self.assertNotIn('private',json.dumps(record))
        self.assertEqual([e['name'] for e in record['ui_events']],['DockWindowShown'])
        self.instance.enter()
        callback('BattleWindowShown',{})
        self.assertEqual(len(self.read()['ui_events']),1)

    def test_selection_is_current_and_payload_minimal(self):
        self.groups.update(shipSelection=[{1:NS(currentShipId=1,currentShipIdForResearch=99,isFitForBattleType=False)}],
                           battleType=[{2:NS(selected=False)}, {2:NS(selected=True,type=17,status=0,
                                battleTypeGameParamId=55,fightButtonReasons=['hidden'])}],
                           windowManager=[{3:NS(windowQueue=[2,8])}],
                           surveyData=[{4:NS(type=3,answered=False,answers=['hidden'])}])
        record=self.read()
        self.assertNotIn('hidden',json.dumps(record))
        fields=record['changes'][-1]['fields']
        self.assertEqual(fields['shipSelection']['rows'],[dict(currentShipId=1,isFitForBattleType=False)])
        self.assertEqual(fields['battleType']['rows'][0]['denials'],{'count':1})
        self.assertEqual(fields['windowManager']['rows'][0]['windows'],dict(top=8,count=2))
        self.assertEqual(fields['loginProgress']['state'],'empty')
        self.assertEqual(fields['stage']['state'],'component_unavailable')
        self.groups['shipSelection']=[]
        self.clock=1
        self.assertEqual(self.read()['changes'][-1]['fields']['shipSelection']['state'],'empty')

    def test_connection_changes_ignore_startup_gaps_and_survive_history_reset(self):
        def login(connected,ready):
            self.clock+=1
            self.groups['loginProgress']=[{5:NS(isConnected=connected,doneLoading=ready)}]
            return self.read()
        for state in ((False,False),(True,False),(False,False),(True,True),(0,False)):
            self.assertNotIn('ui_incidents',login(*state))
        lost=login(False,False)
        for state in ((False,False),(None,None),(True,False)):
            self.assertEqual(login(*state)['ui_incidents'],lost['ui_incidents'])
        restored=login(True,True)
        self.assertEqual([x['kind'] for x in restored['ui_incidents']],['connection_lost','connection_restored'])
        self.instance.enter()
        current=self.read()
        self.assertEqual(current['last_disconnect_seq'],lost['seq'])
        self.assertEqual(current['ui_incidents'],restored['ui_incidents'])
        self.assertEqual(len(current['changes']),1)

    def test_only_the_known_survey_boolean_leaves_the_client(self):
        for question,expected in [('您对刚刚进行的这场战斗满意度如何？',True),
                                  ('您对刚刚进行的这场战斗满意度如何？ 额外内容',False),
                                  ('private',False),(None,False)]:
            self.groups['surveyData']=[{4:NS(type=1,answered=False,question=question,answers=['private'])}]
            data=self.mod['sample'](self.hub,self.cc)
            self.assertIs(data['surveyData']['rows'][0]['satisfaction_prompt'],expected)
            self.assertNotIn('private',str(data))
            self.assertNotIn('满意度',str(data))

    def test_survey_entity_is_not_a_visible_window_or_proof_of_dismissal(self):
        def update(top,rows):
            self.clock+=1
            self.groups.update(windowManager=[{3:NS(windowQueue=[top])}],surveyData=rows)
            return self.read().get('ui_incidents',[])
        rows=[{4:NS(type=3,answered=False,answers=['private'])}]
        self.assertEqual(update('ChatNotificationsPanel',[]),[])
        update('ChatNotificationsPanel',rows)
        shown=update('InGameSurveyWindow',[])
        self.assertEqual(update('unrelated',None),shown)
        self.assertEqual(update(None,[]),shown)
        cleared=update('ChatNotificationsPanel',[])
        self.assertEqual([x['kind'] for x in cleared],['survey_entity_only','survey_window','survey_clear'])
        self.assertEqual(set(cleared[-1]),{'at','kind','seq','serial','in_battle'})
        for _ in range(10):
            update('InGameSurveyWindow',rows)
            seen=update('ChatNotificationsPanel',[])
        self.assertEqual(len(seen),8)
        self.assertEqual([p.name for p in self.file.parent.iterdir()],[self.file.name])

    def test_large_payload_drops_diagnostics_before_current_heartbeat(self):
        self.groups['windowManager']=[{3:NS(windowQueue=['InGameSurveyWindow'])}]
        self.read()
        self.clock+=1
        self.groups['windowManager']=[{3:NS(windowQueue=['ChatNotificationsPanel'])}]
        # Leave enough room for the latest fields by themselves.
        self.instance.methods={'dock':['a'*63700]}
        current=self.read()
        self.assertLessEqual(self.file.stat().st_size,65536)
        self.assertNotIn('ui_incidents',current)
        self.assertEqual(current['seq'],2)
        self.assertEqual(current['changes'][-1]['seq'],2)

    def test_heartbeat_bounded_history_and_battle_suspension(self):
        self.read()
        self.clock=1
        record=self.read()
        self.assertEqual((record['seq'],len(record['changes'])),(2,1))
        for i in range(2,13):
            self.clock=i
            self.groups['windowManager']=[{3:NS(windowQueue=[i])}]
            self.assertLessEqual(len(self.read()['changes']),8)
        self.instance.enter()
        self.hub.reset_mock()
        self.assertIs(self.read()['changes'][-1]['fields']['battle'],True)
        self.hub.getEntityCollections.assert_not_called()
        self.instance.leave()
        self.assertFalse(self.read()['in_battle'])
        self.mod['onDel']()
        self.assertFalse(self.instance.alive)

    def test_sunk_end_and_next_shown_are_distinct(self):
        self.cc.health=10
        self.cc.playerAvatar=11
        self.cc.continuousBattleEnter=12
        self.groups['continuousBattleEnter']=[{12:NS(warningReasons=3)}]
        self.hub.getSingleEntity.return_value={10:NS(isAlive=True),11:NS(timeToRespawn=0)}
        def phase(record):
            return inspect_continuation(record,session=self.instance.session,now=record['at'],build='13699633')
        self.instance.enter()
        self.instance.enter()
        self.assertEqual(phase(self.read())['phase'],'alive')
        self.assertEqual(self.instance.serial,1)
        self.clock=2
        self.hub.getSingleEntity.return_value={10:NS(isAlive=False),11:NS(timeToRespawn=10)}
        self.assertEqual(phase(self.read())['phase'],'respawning')
        self.clock=3
        self.hub.getSingleEntity.return_value[11].timeToRespawn=0
        sunk=self.read()
        self.assertEqual(phase(sunk)['phase'],'sunk')
        self.assertFalse(phase(sunk)['inputs_allowed'])
        self.assertEqual(phase(sunk)['warning_mask'],3)
        self.clock=4
        self.instance.finish()
        end=self.read()
        self.assertEqual(phase(end)['phase'],'battle_ended')
        self.clock=5
        self.instance.leave()
        left=self.read()
        self.instance.finish()
        self.clock=8
        self.instance.enter()
        shown=self.read()
        for before in (sunk,end):
            def verify(after):
                return next_battle_observed(before,after,requested_at=before['at'],now=after['at'],build='13699633')
            self.assertFalse(verify(left))
            self.assertFalse(verify(end))
            self.assertTrue(verify(shown))
            self.assertFalse(verify(dict(shown,transitions=[])))
            self.assertFalse(verify(dict(shown,session=232)))
            self.assertFalse(verify(dict(shown,battle_serial=7)))

    def test_unreadable_and_ambiguous_are_not_false(self):
        self.groups.update(battleType=[{}],surveyData=None,shipSelection=[{1:NS()}],windowManager=[{}]*9)
        fields=self.read()['changes'][-1]['fields']
        self.assertEqual(fields['battleType']['state'],'read_failed')
        self.assertEqual(fields['surveyData']['state'],'no_collection')
        self.assertEqual(fields['shipSelection']['rows'][0]['currentShipId'],{'unreadable':True})
        self.assertEqual(fields['windowManager']['state'],'overflow')

    def test_real_port_sequence_and_exclusions(self):
        self.cc.stage=6
        self.cc.gamefaceGlobalState=7
        self.cc.webBrowserGlobalState=8
        self.cc.battleResultsStructured=9
        self.groups.update(
            loginProgress=[{5:NS(isConnected=True,doneLoading=True)}],
            shipSelection=[{1:NS(currentShipId=4074714928,isFitForBattleType=True)}],
            battleType=[{2:NS(selected=True,type='EventBattle',status=0,
                             battleTypeGameParamId=4266503088,fightButtonReasons=[])}],
            windowManager=[{3:NS(windowQueue=['EmptyWindowWithHideBelow'])}],
            gamefaceGlobalState=[{7:NS(gamefaceHasControl=False)}],
            stage=[{6:NS(width=1920.,height=1080.,scale=1,widthNotScaled=1920.,heightNotScaled=1080.)}])
        def phase(s,age=0):
            result=inspect_port(s,session=self.instance.session,now=s['at']+age,build='13699633')
            self.assertFalse(result['inputs_allowed'])
            return result['phase']
        first=self.read()
        self.assertEqual(phase(first),'transition')
        self.assertEqual(first['changes'][-1]['fields']['stage']['rows'][0]['width'],1920.)
        self.clock=27
        self.groups['windowManager'][0][3].windowQueue=['ChatNotificationsPanel']
        ready=self.read()
        self.assertEqual(phase(ready),'port_candidate')
        self.assertEqual(phase(ready,2),'unknown')
        self.assertEqual(phase(dict(ready,session=0)),'unknown')
        self.clock=90
        self.assertEqual(phase(self.read()),'port_candidate')
        self.groups['surveyData']=[{4:NS(type=1,answered=False)}]
        self.clock=91
        self.assertEqual(phase(self.read()),'review')
        self.groups['surveyData']=[]
        self.groups['battleType'][0][2].fightButtonReasons=[0]
        self.clock=92
        self.assertEqual(phase(self.read()),'review')
        self.groups['battleType'][0][2].battleTypeGameParamId=123
        self.clock=93
        self.assertEqual(phase(self.read()),'other_selection')
        self.instance.enter()
        self.assertEqual(phase(self.read()),'battle')
