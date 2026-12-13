import datetime
import json
from pathlib import Path
import runpy
import tempfile
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock
from wows_autopilot.port_observation import inspect_port, PortReturnReceipt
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

    def test_old_receipt_is_never_reused_after_restart(self):
        self.assertEqual(self.receipt.observe(dict(self.first,session=1),now=self.first['at']),'session_changed')
        self.assertEqual(self.receipt.observe(self.after,now=self.after['at']),'session_changed')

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
        self.hub = Mock(spec=['getEntityCollections'])
        self.hub.getEntityCollections.side_effect=lambda n:self.groups.get(n,[])
        self.cc = NS(shipSelection=1,battleType=2,windowManager=3,surveyData=4,loginProgress=5)
        self.env = dict(long=int,unicode=str,dataHub=self.hub,constants=NS(UiComponents=self.cc),
                        utils=NS(getModDir=lambda:tmp.name,jsonEncode=json.dumps,
                                 timeNowUTC=lambda:datetime.datetime(2026,12,14)+datetime.timedelta(seconds=self.clock),
                                 getTimeFromGameStart=lambda:self.clock),
                        dock=NS(getActiveShipId=lambda:4074714928),
                        callbacks=Mock(spec=['perTick','cancel']),events=Mock(spec=['onBattleShown','onBattleQuit','onSFMEvent']))
        self.mod = runpy.run_path(str(Path(__file__).parents[1]/'sandbox/PortObserver/Main.py'),
                                 init_globals=self.env)
        self.instance = self.mod['instance']

    def read(self):
        self.instance.tick()
        return json.loads(self.file.read_bytes())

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
        self.assertEqual(self.read()['changes'][-1]['fields'],{'battle':True})
        self.hub.getEntityCollections.assert_not_called()
        self.instance.leave()
        self.assertFalse(self.read()['in_battle'])
        self.mod['onDel']()
        self.assertFalse(self.instance.alive)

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
