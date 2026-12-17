"""Replay staged preflight without a desktop, OCR service or game."""
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock,patch
from tests.menu_transport import deliver_menu_press

from tools.queue_asymmetric_port import process_port
from tools.queue_asymmetric_port import classify
from wows_autopilot.port_flow import PortFlow, WAIT
from wows_autopilot.port_preparation import choice_point
from wows_autopilot.ship_identity import SCHLIEFFEN,VON_ZUCKERHOFF,supported_ship


class PreparePortTests(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.now=120.
        self.seq=10
        self.flow=PortFlow(self.root/'13699633/res_mods/PnFMods/TelemetryProbe',clock=lambda:self.now,prepare=True)
        self.flow.path.parent.mkdir(parents=True)
        self.flow.task.parent.mkdir(parents=True)
        self.fields=json.loads((Path(__file__).parent/'fixtures/port-mode-switch-13699633.json').read_bytes())['fields']
        self.flags=self.fields['port_routes']['flags']
        self.flags.update(battle_type_chooser_show=False,battle_type_chooser_hide=True)
        self.mode=self.fields['battleType']['rows'][0]
        self.points={'open_modes':(1150,41),'choose_asymmetric':(1440,657),'choose_ship':(1304,941)}
        self.visual=Mock(side_effect=lambda phase:(phase,self.points[phase],VON_ZUCKERHOFF)
                         if phase=='choose_ship' else (phase,self.points[phase]))
        self.head=Mock(return_value=(960,30))
        self.publish()

    def publish(self,change=True):
        self.seq+=1
        self.now+=.55
        if change:self.change=dict(seq=self.seq,at=self.now,fields=deepcopy(self.fields))
        sample=dict(session=0.,schema=1,read_only=True,in_battle=False,battle_serial=0,seq=self.seq,
                    at=self.now,changes=[self.change])
        self.flow.path.write_text(json.dumps(sample))
        self.flow.task.write_text(json.dumps(dict(schema=3,at=self.now,in_battle=False,
            battle_seq=0,session='1970-01-01 00:00:00')))

    def ship(self,value):
        self.fields['shipSelection']['rows'][0]['currentShipId']=value
        self.fields['active_ship']=value

    def test_changes_are_independent_and_require_fresh_native_state(self):
        self.ship(123)
        self.mode.update(type='CooperativeBattle',battleTypeGameParamId=0)
        self.publish()
        clicked=[]
        pending=[]
        def click(point,**checks):
            deliver_menu_press(point,**checks)
            clicked.append(point)
            pending.append(point)
        def advance(_):
            if self.seq>42:raise AssertionError('no progress')
            if not pending:return self.publish(False)
            point=pending.pop()
            if point==self.points['open_modes']:
                self.flags.update(battle_type_chooser_show=True,battle_type_chooser_hide=False)
            elif point==self.points['choose_asymmetric']:
                self.flags.update(battle_type_chooser_show=False,battle_type_chooser_hide=True)
                self.mode.update(type='EventBattle',battleTypeGameParamId=4266503088)
            elif point==self.points['choose_ship']:
                self.ship(VON_ZUCKERHOFF)
            self.publish()
        receipt=self.root/'attempt.json'
        io=Mock()
        io.click.side_effect=click
        with patch('tools.queue_asymmetric_port.time.sleep',side_effect=advance):
            process_port('capture',receipt,io,Mock(),Mock(),self.visual,flow=self.flow,
                         staged_return=True,header=self.head)
        self.assertEqual(clicked,[*self.points.values(),(960,30)])
        self.assertTrue(receipt.exists())
        self.assertEqual(json.loads(receipt.read_bytes())['selected_ship_id'],VON_ZUCKERHOFF)
        self.assertEqual(self.head.call_count,2)

    def observe(self):
        return self.flow.observe(self.visual,staged_return=True,header=self.head)

    def test_unowned_chooser_or_wrong_context_never_changes_selection(self):
        self.ship(123)
        for key in ('chooser','party','mismatch','preview','loading'):
            with self.subTest(key=key):
                with patch.dict(self.fields),patch.dict(self.flags):
                    if key=='chooser':self.flags.update(battle_type_chooser_show=True,battle_type_chooser_hide=False)
                    if key=='party':self.fields['division']='present'
                    if key=='mismatch':self.fields['active_ship']=777
                    if key=='preview':self.flags['research']=True
                    if key=='loading':self.fields['preparing_for_battle']=True
                    self.publish()
                    self.assertEqual(self.observe(),WAIT)
                    self.publish(False)
                    self.visual.side_effect=None
                    self.visual.return_value=WAIT
                    self.assertEqual(self.observe(),WAIT)
        self.assertFalse(self.flow.prepared)
        self.head.assert_not_called()

    def test_no_second_attempt_on_same_card_and_no_background_actions(self):
        self.ship(123)
        self.publish()
        self.observe()
        self.publish(False)
        action=self.observe()
        self.assertEqual(action[0],'choose_ship')
        self.flow.guard(action)
        self.publish(False)
        self.assertEqual(self.observe(),WAIT)
        self.publish(False)
        self.assertEqual(self.observe(),WAIT)
        self.head.assert_not_called()

    def test_other_supported_ship_cannot_acknowledge_selection(self):
        self.ship(123)
        self.publish()
        self.observe()
        self.publish(False)
        action=self.observe()
        self.assertEqual(action[2],VON_ZUCKERHOFF)
        self.flow.guard(action)
        self.flow.recheck(action)
        self.ship(SCHLIEFFEN)
        self.publish()
        self.assertEqual(self.observe(),WAIT)
        self.publish(False)
        self.assertEqual(self.observe(),WAIT)
        self.head.assert_not_called()
        self.ship(VON_ZUCKERHOFF)
        self.publish()
        self.assertEqual(self.observe(),WAIT)
        self.publish(False)
        self.assertEqual(self.observe(),('queue_header',(960,30)))

    def test_card_needs_stable_name_even_if_pixel_position_is_unchanged(self):
        self.ship(123)
        self.publish()
        self.assertEqual(self.observe(),WAIT)
        point=self.points['choose_ship']
        self.visual.side_effect=[('choose_ship',point),('choose_ship',point,SCHLIEFFEN),
                                 ('choose_ship',point,VON_ZUCKERHOFF)]
        self.publish(False)
        self.assertEqual(self.observe(),WAIT)
        self.publish(False)
        first=self.observe()
        self.publish(False)
        second=self.observe()
        self.assertNotEqual(first,second)
        with self.assertRaises(RuntimeError):self.flow.guard(first)
        self.assertIsNone(self.flow.requested_ship)

    def test_alias_identity_and_unique_visible_labels(self):
        self.assertTrue(supported_ship(SCHLIEFFEN))
        self.assertTrue(supported_ship(VON_ZUCKERHOFF))
        for bad in (3330225968,None,'3319740208',float(SCHLIEFFEN)):
            self.assertFalse(supported_ship(bad))
        def choose(*rows):return choice_point('choose_ship',rows,1920,1080)
        a=('施里芬',(700,910)); b=('冯·祖克霍夫',(500,890))
        self.assertEqual(choose(b),b[1])
        self.assertEqual(choose(b,a),a[1])
        self.assertIsNone(choose(a,a))
        self.assertIsNone(choose(('施里芬',(900,74))))
        self.assertIsNone(choose(('购买施里芬',(710,920))))

    def test_preparation_regions_and_native_header_retry(self):
        from PIL import Image
        im=Image.new('RGB',(1920,1080),(40,70,90))
        def labels(text,x,y):
            return [([[x,y]]*4,text,.99)],None
        original=Mock(side_effect=[([],None),labels('更改战斗模式',120,40)])
        self.assertEqual(classify(im,original,phase='open_modes'),('open_modes',(1137,40)))
        for phase,text,x,y in [('choose_ship','施里芬',750,190),('choose_ship','冯·祖克霍夫',750,190),
                                ('choose_asymmetric','非对称战斗',1400,450)]:
            with self.subTest(text=text):
                hit=labels(text,x,y)
                engine=Mock(return_value=hit)
                action=classify(im,engine,phase=phase)
                self.assertEqual(action[0],phase)
                if phase=='choose_ship':
                    self.assertEqual(action[2],SCHLIEFFEN if text=='施里芬' else VON_ZUCKERHOFF)
                engine.return_value=(hit[0]*2,None)
                self.assertEqual(classify(im,engine,phase=phase),WAIT)

    def test_duplicate_name_veto_includes_low_score_cards(self):
        from PIL import Image
        image=Image.new('RGB',(1440,900),(40,70,90))
        rows=[([[x,175]]*4,t,s) for x,t,s in ((510,'施里芬',.74),
              (1100,'冯·祖克霍夫',.84),(1800,'施里芬',.64))]
        engine=Mock(return_value=(rows,None))
        self.assertEqual(classify(image,engine,phase='choose_ship'),WAIT)
        engine.assert_called_once()

    def test_weak_card_only_accepts_same_ship_and_point_on_local_read(self):
        from PIL import Image
        image=Image.new('RGB',(1280,720),(40,70,90))
        def row(x,name='冯·祖克霍夫',score=.84):
            return ([[x,52]]*4,name,score)
        first=[([[1320,190]]*4,'冯·祖克霍夫',.744)]
        for second,expected in (([row(164)],('choose_ship',(660,642),VON_ZUCKERHOFF)),
                                ([row(164,'施里芬')],WAIT),([row(190)],WAIT),
                                ([row(164,score=.744)],WAIT),
                                ([row(164),row(220,score=.744)],WAIT),([],WAIT)):
            engine=Mock(side_effect=[(first,None),(second,None)])
            self.assertEqual(classify(image,engine,phase='choose_ship'),expected)
            self.assertEqual(engine.call_args.args[0].shape[:2],(104,328))

    def test_matching_survey_closes_then_queue_without_loading_ocr(self):
        top=self.fields['windowManager']['rows'][0]['windows']
        top['top']='InGameSurveyWindow'
        self.fields['surveyData']=dict(count=1,state='observed',rows=[dict(answered=False,satisfaction_prompt=True)])
        self.publish()
        events=[]
        def key(k,*,duration,before_press):
            before_press()
            events.append(k)
        def advance(_):
            if self.seq>28:raise AssertionError('no progress')
            if events and top['top']=='InGameSurveyWindow':
                top['top']='ChatNotificationsPanel'
                self.fields['surveyData']=dict(count=0,state='empty')
                self.publish()
            else:self.publish(False)
        io=Mock()
        io.key_pulse.side_effect=key
        io.click.side_effect=lambda point,**checks:(deliver_menu_press(point,**checks),events.append(point))
        with patch('tools.queue_asymmetric_port.time.sleep',side_effect=advance):
            process_port('capture',self.root/'attempt.json',io,Mock(),Mock(),self.visual,flow=self.flow,
                         staged_return=True,header=self.head)
        self.assertEqual(events,['escape',(960,30)])
        self.visual.assert_not_called()

    def test_known_survey_escape_only_once_then_footer_ocr_fallback(self):
        self.fields['windowManager']['rows'][0]['windows']['top']='InGameSurveyWindow'
        self.fields['surveyData']=dict(count=1,state='observed',
                                      rows=[dict(answered=False,satisfaction_prompt=True)])
        self.publish()
        self.assertEqual(self.observe(),WAIT)
        self.publish(False)
        action=self.observe()
        self.assertEqual(action,('close_survey',None))
        self.flow.guard(action)
        self.flow.recheck(action)
        self.visual.assert_not_called()
        self.visual.side_effect=None
        self.visual.return_value=('dismiss_survey',(960,702))
        for _ in range(3):
            self.publish(False)
            self.assertEqual(self.observe(),WAIT)
        self.visual.assert_not_called()
        self.publish(False)
        self.observe()
        self.publish(False)
        self.assertEqual(self.observe(),self.visual.return_value)
        self.head.assert_not_called()
