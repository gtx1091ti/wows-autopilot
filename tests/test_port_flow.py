"""Real UI heartbeat fixtures, deterministic clocks, no desktop input."""
from copy import deepcopy
from datetime import datetime, timezone
import json
import sys
from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from tests.menu_transport import deliver_menu_press
from unittest.mock import Mock, patch
from types import SimpleNamespace
from PIL import Image

from tools.queue_asymmetric_port import classify, locate_port_button, port_reader, process_port
from wows_autopilot.port_flow import PortFlow, WAIT
from wows_autopilot.port_button import header_region, measure_header


class FlowTests(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.source=Path(tmp.name)/'bin/13699633/res_mods/PnFMods/TelemetryProbe'
        self.source.mkdir(parents=True)
        self.assertIsNone(PortFlow.installed(self.source))
        self.root=self.source.parent
        for mod in ('AutoTask','PortObserver'):
            (self.root/mod).mkdir()
        (self.root/'PortObserver/Main.py').touch()
        self.sample=json.loads((Path(__file__).parent/'fixtures/port-observer-13699633.json').read_bytes())
        self.now=150.
        self.seq=300
        self.flow=PortFlow.installed(self.source,clock=lambda:self.now)
        self.io=Mock()
        self.io.click.side_effect=deliver_menu_press
        self.receipt=self.root/'attempt.json'
        self.visual=Mock(return_value=('queue',(960,30)))

    def test_hover_recheck_is_read_only_and_rejects_a_new_overlay(self):
        action=('queue',(960,30))
        self.publish()
        self.flow.observe(self.visual)
        self.publish()
        self.assertEqual(self.flow.observe(self.visual),action)
        self.flow.guard(action)
        self.flow.recheck(action)
        self.publish('hidden')
        with self.assertRaisesRegex(RuntimeError,'port state changed'):self.flow.recheck(action)

    def test_active_matchmaker_and_preview_routes_veto_visual_actions(self):
        for name in ('balancer','ship_preview','default_ship_preview','custom_ship_preview','collection_preview',
                     'research','management','exterior','profile','battle_type_chooser_show'):
            for _ in range(2):
                self.publish(routes=dict(state='observed',flags={name:True}))
                self.assertEqual(self.flow.observe(self.visual),WAIT)
        self.visual.assert_not_called()
        for _ in range(2):
            self.publish(routes=dict(state='observed',flags={'balancer':False,'port':True}))
            result=self.flow.observe(self.visual)
        self.assertEqual(result,('queue',(960,30)))
        self.visual.assert_called_once()
        self.publish(routes=dict(state='observed',flags={'balancer':True}))
        with self.assertRaises(RuntimeError):self.flow.recheck(result)

    def test_live_mode_switch_vetoes_geometry_and_ocr_until_closed(self):
        fixture=json.loads((Path(__file__).parent/'fixtures/port-mode-switch-13699633.json').read_bytes())
        header=Mock(return_value=(960,30))
        phases=[]
        held=None
        for seq,at,show,hide,mode,mode_id,windows in fixture['changes']:
            fields=deepcopy(fixture['fields'])
            fields['port_routes']['flags'].update(battle_type_chooser_show=show,battle_type_chooser_hide=hide)
            fields['battleType']['rows'][0].update(type=mode,battleTypeGameParamId=mode_id)
            fields['windowManager']['rows'][0]['windows']['count']=windows
            self.now=at
            sample=dict(schema=1,session=0.,at=at,seq=seq,in_battle=False,battle_serial=0,read_only=True,
                        changes=[dict(seq=seq,at=at,fields=fields)])
            def publish():
                self.flow.path.write_text(json.dumps(sample))
                self.flow.task.write_text(json.dumps(dict(schema=3,at=self.now,in_battle=False,
                    battle_seq=0,session='1970-01-01 00:00:00')))
            publish()
            if seq==668:
                with self.assertRaisesRegex(RuntimeError,'port state changed'):
                    self.flow.recheck(held)
            phases.append(self.flow.read()[1]['phase'])
            label=PortFlow.queue_label(self.source,json.loads(self.flow.task.read_bytes()),clock=lambda:self.now)
            self.assertEqual(label,'等待关闭模式选择页' if show else
                             '等待选择受支持的舰船和非对称战斗' if mode=='CooperativeBattle' else None)
            self.assertEqual(self.flow.observe(self.visual,staged_return=True,header=header),WAIT)
            if seq in (592,738):
                # Replay an independent heartbeat on the unchanged open dock.
                sample.update(seq=seq+1,at=at+.5)
                self.now=at+.5
                publish()
                held=self.flow.observe(self.visual,staged_return=True,header=header)
                self.assertEqual(held,('queue_header',(960,30)))
                self.flow.guard(held)
        self.assertEqual(phases,['overlay','port_candidate','overlay','overlay',
                                 'other_selection','overlay','overlay','port_candidate'])
        self.assertEqual(header.call_count,2)
        self.visual.assert_not_called()

    def test_incomplete_modes_and_subpages_cannot_use_the_header(self):
        header=Mock(return_value=(960,30))
        for bad in (dict(main=False),dict(battle_type_chooser_hide=False),
                    dict(battle_type_chooser_hide=True,battle_type_chooser_show=True),
                    dict(battle_type_chooser_show=None),dict(management=True),dict(exterior=True)):
            for _ in range(2):
                self.solo_port(**bad)
                self.assertEqual(self.flow.observe(self.visual,staged_return=True,header=header),WAIT)
        self.visual.assert_not_called()
        for _ in range(2):
            data=self.solo_port()
            flags=data['changes'][-1]['fields']['port_routes']['flags']
            del flags['battle_type_chooser_hide'],flags['battle_type_chooser_show'],flags['main']
            self.flow.path.write_text(json.dumps(data))
            action=self.flow.observe(self.visual,staged_return=True,header=header)
        header.assert_not_called()
        self.assertEqual(action,('queue',(960,30)))

    def test_disconnect_invalidates_previous_click_and_reconnect_needs_fresh_reads(self):
        header=Mock(return_value=(960,30))
        def observe():
            return self.flow.observe(self.visual,staged_return=True,header=header)
        self.solo_port()
        self.assertEqual(observe(),WAIT)
        self.solo_port()
        action=observe()
        self.assertEqual(action,('queue_header',(960,30)))
        data=self.solo_port()
        data['changes'][-1]['fields']['loginProgress']['rows'][0].update(isConnected=False,doneLoading=False)
        self.flow.path.write_text(json.dumps(data))
        with self.assertRaises(RuntimeError):self.flow.recheck(action)
        self.assertEqual(observe(),WAIT)
        self.assertEqual(PortFlow.queue_label(self.source,json.loads(self.flow.task.read_bytes()),clock=lambda:self.now),
                         '等待重新连接')
        self.solo_port()
        self.assertEqual(observe(),WAIT)
        self.assertIsNone(observe())
        self.solo_port()
        self.assertEqual(observe(),action)
        self.assertEqual(header.call_count,2)
        self.visual.assert_not_called()

    def test_uncertain_route_flags_do_not_issue_commands(self):
        for route in (dict(state='ambiguous'),dict(state='overflow'),
                      dict(state='observed',flags={'balancer':1}),dict(state='observed',flags=None)):
            for _ in range(2):
                self.publish(routes=route)
                self.assertEqual(self.flow.observe(self.visual),WAIT)
        self.visual.assert_not_called()

    def test_live_route_sequence_never_reopens_the_port_before_loading(self):
        # 13699633, 2026-12-14 guest. The top layer did not change at
        # either edge of the matchmaking interval.
        for seq,balancer,port in [(136,True,False),(137,True,False),(184,False,False),(185,False,False)]:
            self.publish(change=dict(seq=seq),routes=dict(state='observed',flags=dict(
                port=port,balancer=balancer)))
            self.assertEqual(self.flow.observe(self.visual),WAIT)
            state=json.loads(self.flow.task.read_bytes())
            self.assertEqual(PortFlow.queue_label(self.source,state,clock=lambda:self.now),
                             '正在匹配' if balancer else '等待页面切换')
            for invalid in (dict(in_battle=True),dict(session='bad'),dict(battle_seq=1)):
                self.assertIsNone(PortFlow.queue_label(self.source,dict(state,**invalid),clock=lambda:self.now))
            self.assertIsNone(PortFlow.queue_label(self.source,state,clock=lambda:self.now+2))
        self.visual.assert_not_called()

    def publish(self,phase='port', *,session=0,age=0,change=None,routes=None):
        self.seq+=1
        rows=deepcopy(self.sample['changes'][:1 if phase=='daily' else 2])
        if change is not None:rows[-1].update(change)
        fields=rows[-1]['fields']
        if routes is not None:fields['port_routes']=routes
        if phase=='loading':fields['loginProgress']['rows'][0]['doneLoading']=False
        if phase=='wrong':fields['shipSelection']['rows'][0]['currentShipId']=123
        if phase=='denied':fields['battleType']['rows'][0]['denials']['count']=1
        if phase=='hidden':fields['windowManager']['rows'][0]['windows']['top']='OtherPanel'
        if phase=='survey':fields['surveyData']=dict(state='observed',count=1,rows=[{}])
        snapshot=dict(schema=1,session=session,at=self.now-age,seq=self.seq,in_battle=False,
                      changes=rows,read_only=True)
        self.flow.path.write_text(json.dumps(snapshot))
        self.flow.task.write_text(json.dumps(dict(schema=3,at=self.now,in_battle=False,
            session=str(datetime.fromtimestamp(session,timezone.utc).replace(tzinfo=None)),
            **getattr(self,'controls',{}))))

    def test_idle_return_never_starts_ocr_or_queues(self):
        self.publish()
        def advance(_):
            self.now+=.5
            self.publish()
        with patch('tools.queue_asymmetric_port.time.sleep',side_effect=advance):
            process_port(None,None,self.io,Mock(),Mock(),self.visual,flow=self.flow,return_only=True)
        self.visual.assert_not_called()
        self.io.click.assert_not_called()

    def test_auto_queue_requires_distinct_heartbeats_and_visual_confirmation(self):
        self.publish('loading')
        def advance(_):
            self.now+=.5
            if self.seq>306:raise AssertionError('poll loop')
            self.publish()
        with patch('tools.queue_asymmetric_port.time.sleep',side_effect=advance):
            process_port('test',self.receipt,self.io,Mock(),Mock(),self.visual,flow=self.flow)
        self.assertEqual(self.visual.call_count,2)
        self.assertEqual(self.io.click.call_count,1)
        self.assertEqual(json.loads(self.receipt.read_bytes())['state'],'reserved')
        self.assertEqual(json.loads(self.receipt.read_bytes())['detector'],'ocr')

    def test_daily_to_port_requires_receipt_and_cannot_send_twice(self):
        self.publish('daily')
        def advance(_):
            self.now+=.5
            if self.seq>310:raise AssertionError('poll loop')
            if self.io.click.called:
                self.publish(change=dict(seq=304,at=151.5))
            else:self.publish('daily')
        self.visual.side_effect=lambda phase:('daily_return',(42,90)) if phase=='daily_rewards' else ('queue',(900,30))
        with patch('tools.queue_asymmetric_port.time.sleep',side_effect=advance):
            process_port('test',self.receipt,self.io,Mock(),Mock(),self.visual,flow=self.flow)
        self.assertEqual([c.args[0] for c in self.io.click.call_args_list],[(42,90),(900,30)])
        self.assertTrue(self.flow.returned)
        self.assertIsNone(self.flow.pending)

    def publish_dock(self,phase='daily',*,serial=0,change=None,**flags):
        routes=dict(port=True,balancer=False,ship_preview=False,default_ship_preview=False,
                    collection_preview=False,research=False,battle_type_chooser_show=False,
                    battle_type_chooser_hide=True,main=True)
        self.publish(phase,routes=dict(state='observed',flags=dict(routes,**flags)),change=change)
        for path,key in ((self.flow.path,'battle_serial'),(self.flow.task,'battle_seq')):
            path.write_text(json.dumps(dict(json.loads(path.read_bytes()),**{key:serial})))

    def test_verified_daily_escape_does_not_require_ocr_for_idle_return(self):
        self.publish_dock()
        returned=Mock(side_effect=lambda before:before())
        def advance(_):
            self.now+=.5
            if returned.called:self.publish_dock('port',change=dict(seq=304,at=151.5))
            else:self.publish_dock()
        with patch('tools.queue_asymmetric_port.time.sleep',side_effect=advance):
            process_port(None,None,self.io,Mock(),Mock(),self.visual,flow=self.flow,
                         return_only=True,close_results=returned)
        returned.assert_called_once()
        self.visual.assert_not_called()
        self.io.click.assert_not_called()
        self.assertIsNone(self.flow.pending)

    def solo_port(self,*,division='empty',width=1920,height=1080,scale=1,**routes):
        self.publish_dock('port',**routes)
        sample=json.loads(self.flow.path.read_bytes())
        stage=dict(width=round(width/scale),height=round(height/scale),scale=scale,
                   widthNotScaled=width,heightNotScaled=height)
        sample['changes'][-1]['fields'].update(division=division,stage=dict(
            state='observed',count=1,rows=[stage]))
        self.flow.path.write_text(json.dumps(sample))
        return sample

    def test_solo_dock_requires_two_geometry_observations_and_no_ocr(self):
        self.solo_port()
        header=Mock(return_value=(960,30))
        def advance(_):
            self.now+=.5
            self.solo_port()
        with patch('tools.queue_asymmetric_port.time.sleep',side_effect=advance):
            process_port('trial',self.receipt,self.io,Mock(),Mock(),self.visual,
                         flow=self.flow,staged_return=True,header=header)
        self.assertEqual(header.call_count,2)
        self.visual.assert_not_called()
        self.io.click.assert_called_once()
        info=json.loads(self.receipt.read_bytes())
        self.assertEqual(info['point'],[960,30])
        self.assertEqual(info['detector'],'solo_header')
        self.assertIs(type(info['ocr_loaded']),bool)

    @unittest.skipUnless(find_spec('cv2'), 'requires vision packages')
    def test_staged_worker_handles_measured_dock_without_importing_ocr(self):
        from tools import queue_asymmetric_port as worker
        from wows_autopilot.windows_input import WindowBinding
        from dataclasses import asdict
        root=self.root/'runtime'
        trial=root/'evidence/telemetry/trials/abc'
        trial.mkdir(parents=True)
        (root/'output').mkdir()
        def write(path,**kw):
            path.write_text(json.dumps(kw))
        digest='a'*64
        from tests.controls_fixture import table
        from wows_autopilot.battle_keys import preflight
        session='1970-01-01 00:00:00'
        self.controls=dict(toggle_vk=45,battle_controls=table())
        control=preflight(dict(session=session,**self.controls),[dict(mode=1,ship_choice=0)])
        write(root/'output/asymmetric-battle-staged-plan.json',capture_id='abc',deployed=True,
              source_sha256=digest,control_preflight=control)
        write(self.source/'paused-status.json',session=session,state='paused',event_rearm_protocol=1,
              loaded_source_sha256=digest,sampling_callback_registered=False)
        write(self.source/'fields.json',revision='abc',enable_event_rearm=True,capture_limits={'id':'abc'},
              arm_next_battle=dict(previous_session=session,previous_capture_id=None,capture_id='abc'))
        binding=WindowBinding(1,2,'WorldOfWarships64.exe',1440,900,96,'physical_client_pixels')
        write(root/'evidence/live-window.json',**asdict(binding))
        self.solo_port(width=1440,height=900)
        def advance(_):
            self.now+=.5
            if self.seq>308:raise AssertionError('unexpected retries')
            self.solo_port(width=1440,height=900)
        def grab(_,rect):
            self.assertEqual(rect.box,(600,0,840,72))
            tile=Image.new('RGB',(240,72))
            tile.paste((180,60,0),(46,7,195,54))
            for x in (72,97,122,147):
                tile.paste('white',(x,19,x+6,41))
                tile.paste('white',(x,19,x+20,23))
            return tile
        with patch.object(worker,'ROOT',root),patch.object(worker,'read_client',side_effect=grab) as capture, \
                patch.object(worker.PortFlow,'installed',return_value=self.flow), \
                patch('wows_autopilot.windows_input.Win32Backend') as backend, \
                patch('wows_autopilot.windows_input.MenuInput',return_value=self.io), \
                patch('time.sleep',side_effect=advance),patch('time.time',side_effect=lambda:self.now), \
                patch('wows_autopilot.battle_keys.time',side_effect=lambda:self.now), \
                patch.dict(sys.modules):
            sys.modules.pop('rapidocr_onnxruntime',None)
            backend.return_value.after_client_reload.return_value.binding=binding
            worker.run('abc',self.source)
            self.assertNotIn('rapidocr_onnxruntime',sys.modules)
        self.assertEqual(capture.call_count,2)
        self.io.click.assert_called_once()
        record=json.loads((trial/'port-queue-attempt.json').read_bytes())
        self.assertEqual(record.pop('origin'),dict(session=0,serial=0,seq=303,issued_at=self.now))
        self.assertEqual(record,dict(state='reserved',point=[720,30],detector='solo_header',
                                     ocr_loaded=False,capture_id='abc'))

    def test_group_unknown_and_route_conflict_cannot_authorize_geometry(self):
        header=Mock(return_value=(960,30))
        for division in ('unknown','present',None):
            for _ in range(2):
                self.solo_port(division=division)
                self.assertNotEqual(self.flow.observe(self.visual,staged_return=True,header=header)[0],'queue_header')
        for _ in range(2):
            self.solo_port(balancer=True)
            self.assertEqual(self.flow.observe(self.visual,staged_return=True,header=header),WAIT)
        header.assert_not_called()
        for _ in range(2):
            self.solo_port()
            action=self.flow.observe(self.visual,staged_return=True,header=header)
        self.assertEqual(action,('queue_header',(960,30)))
        self.solo_port(division='present')
        with self.assertRaises(RuntimeError):self.flow.recheck(action)

    def test_header_and_ocr_cannot_be_combined_to_make_a_pair(self):
        self.solo_port()
        header=Mock(side_effect=[(960,30),None,None])
        def advance(_):
            self.now+=.5
            self.solo_port()
        with patch('tools.queue_asymmetric_port.time.sleep',side_effect=advance):
            process_port('trial',self.receipt,self.io,Mock(),Mock(),self.visual,flow=self.flow,
                         staged_return=True,header=header)
        self.assertEqual(self.visual.call_count,2)
        self.assertEqual(header.call_count,3)
        self.io.click.assert_called_once()

    @unittest.skipUnless(find_spec('cv2'), 'requires vision packages')
    def test_header_is_centered_in_ui_units_not_a_fraction_of_the_screen(self):
        tile=Image.new('RGB',(240,72))
        tile.paste((180,60,0),(46,7,195,54))
        for x in (72,97,122,147):
            tile.paste('white',(x,19,x+6,41))
            tile.paste('white',(x,19,x+20,23))
        from tests.test_viewport_matrix import SIZES,SCALES,DPIS
        layouts=[(w,h,k,dpi) for w,h in SIZES for k in SCALES for dpi in DPIS]
        layouts.extend([(2880,1620,1.5,96),(7680,4320,4,96)])
        for width,height,scale,dpi in layouts:
            with self.subTest(client=(width,height,scale,dpi)):
                s=self.solo_port(width=width,height=height,scale=scale)
                b=SimpleNamespace(width=width,height=height,dpi=dpi,coordinate_space='physical_client_pixels')
                rect=header_region(s,b,now=self.now,build='13699633')
                measured=measure_header(tile.resize((rect.width,rect.height)),rect)
                self.assertIsNotNone(measured)
                x,y=measured['center_px']
                self.assertLessEqual(abs(x-width/2),scale+1)
                self.assertLessEqual(abs(y-30*scale),scale+1)
                b.width+=10
                self.assertIsNone(header_region(s,b,now=self.now,build='13699633'))

    @unittest.skipUnless(find_spec('cv2'), 'requires vision packages')
    def test_color_or_stale_stage_alone_cannot_supply_a_position(self):
        s=self.solo_port()
        b=SimpleNamespace(width=1920,height=1080,dpi=96,coordinate_space='physical_client_pixels')
        rect=header_region(s,b,now=self.now,build='13699633')
        self.assertIsNone(header_region(s,b,now=self.now+3,build='13699633'))
        for box in ((46,7,195,54),(46,7,142,38),(5,7,154,54)):
            im=Image.new('RGB',(240,72))
            im.paste((180,60,0),box)
            self.assertIsNone(measure_header(im,rect))
        self.assertIsNone(measure_header(Image.new('RGB',(240,70)),rect))

    def test_auto_queue_first_closes_daily_then_rechecks_dock_and_queue(self):
        self.publish_dock()
        self.io.key_pulse.side_effect=lambda key,**kw:kw['before_press']()
        def advance(_):
            self.now+=.5
            if self.io.key_pulse.called:self.publish_dock('port',change=dict(seq=304,at=151.5))
            else:self.publish_dock()
        with patch('tools.queue_asymmetric_port.time.sleep',side_effect=advance):
            process_port('trial',self.receipt,self.io,Mock(),Mock(),self.visual,flow=self.flow,
                         staged_return=True)
        self.assertEqual([c.args[0] for c in self.io.key_pulse.call_args_list],['escape'])
        self.assertEqual([c.args[0] for c in self.visual.call_args_list],['port_candidate']*2)
        self.io.click.assert_called_once()
        self.assertEqual(json.loads(self.receipt.read_bytes())['capture_id'],'trial')

    def test_daily_return_rejects_routes_or_serial_change_and_never_retries(self):
        for _ in range(2):
            self.publish_dock()
            action=self.flow.observe(self.visual,staged_return=True)
        self.assertEqual(action,('close_daily',None))
        self.flow.guard(action)
        self.now+=.5
        self.publish_dock(balancer=True)
        with self.assertRaises(RuntimeError):self.flow.recheck(action)
        with self.assertRaisesRegex(RuntimeError,'context_changed'):
            self.flow.observe(self.visual,staged_return=True)
        self.visual.assert_not_called()
        self.flow=PortFlow.installed(self.source,clock=lambda:self.now)
        for _ in range(2):
            self.publish_dock()
            action=self.flow.observe(self.visual,staged_return=True)
        self.publish_dock(serial=1)
        with self.assertRaises(RuntimeError):self.flow.guard(action)

    def test_daily_does_not_assume_active_port_after_escape(self):
        for _ in range(2):
            self.publish_dock()
            action=self.flow.observe(self.visual,staged_return=True)
        self.flow.guard(action)
        for _ in range(3):
            self.now+=.5
            self.publish_dock('port',change=dict(seq=303,at=150.5),port=False)
            self.assertEqual(self.flow.observe(self.visual,staged_return=True),WAIT)
        self.assertIsNotNone(self.flow.pending)
        self.visual.assert_not_called()

    def test_persistent_daily_overlay_never_repeats(self):
        self.publish('daily')
        self.visual.return_value=('daily_return',(21,70))
        def advance(_):
            self.now+=1
            self.publish('daily')
        with patch('tools.queue_asymmetric_port.time.sleep',side_effect=advance):
            with self.assertRaisesRegex(RuntimeError,'expired'):
                process_port('test',self.receipt,self.io,Mock(),Mock(),self.visual,flow=self.flow)
        self.assertEqual(self.io.click.call_count,1)
        self.assertFalse(self.receipt.exists())

    def test_no_queue_from_unready_or_ambiguous_data(self):
        for phase in ('loading','daily','wrong','denied','survey','hidden'):
            for _ in range(3):
                self.publish(phase)
                self.assertEqual(self.flow.observe(self.visual),WAIT)
        self.flow.path.write_text('{')
        self.assertEqual(self.flow.observe(self.visual),WAIT)
        self.publish(age=2)
        self.assertEqual(self.flow.observe(self.visual),WAIT)
        self.publish()
        self.assertEqual(self.flow.observe(self.visual),WAIT)
        self.assertIsNone(self.flow.observe(self.visual))
        self.publish()
        action=self.flow.observe(self.visual)
        self.assertEqual(action[0],'queue')
        self.publish('daily')
        with self.assertRaises(RuntimeError):self.flow.guard(action)
        self.publish(session=1)
        with self.assertRaisesRegex(RuntimeError,'session changed'):self.flow.observe(self.visual)

    def test_daily_arrow_artifact_is_limited_to_verified_overlay(self):
        image=Image.new('RGB',(1920,1080))
        def label(text,x,y):return ([[x,y]]*4,text,.99)
        back=label('个返回港口',112,62)
        title=label('每日奖励',1400,108)
        for lines,expected in [([back,title],('daily_return',(84,46))),([back],WAIT),
                               ([back,title,back],WAIT),([title,label('返回港口',1200,62)],WAIT)]:
            self.assertEqual(classify(image,Mock(return_value=(lines,None)),phase='daily_rewards'),expected)

    def test_survey_owns_the_screen_even_if_ship_selection_is_changing(self):
        header=Mock()
        for mode in ('visible','top_only','unreadable','inconsistent_ship'):
            for candidate in ('queue','clear_hover','return','daily_return','close_results','queue_header'):
                self.visual.return_value=(candidate,(950,710))
                for _ in range(2):
                    data=self.solo_port()
                    fields=data['changes'][-1]['fields']
                    if mode=='top_only':
                        fields['windowManager']['rows'][0]['windows']['top']='InGameSurveyWindow'
                    elif mode=='unreadable':
                        fields['surveyData']=dict(state='read_failed')
                    else:
                        fields['surveyData']=dict(state='observed',count=1,rows=[dict(answered=False)])
                    if mode=='inconsistent_ship':fields['active_ship']=0
                    self.flow.path.write_text(json.dumps(data))
                    self.assertEqual(self.flow.observe(self.visual,staged_return=True,header=header),WAIT)
                self.visual.assert_called_with('survey')
        header.assert_not_called()
        self.assertIsNone(self.flow.accepted)

    def test_survey_recheck_rejects_dismissal_if_the_modal_disappears(self):
        self.visual.return_value=('dismiss_survey',(965,710))
        for _ in range(2):
            self.publish('survey')
            action=self.flow.observe(self.visual)
        self.assertEqual(action,self.visual.return_value)
        self.flow.guard(action)
        self.publish()
        with self.assertRaisesRegex(RuntimeError,'state changed'):self.flow.recheck(action)

    def test_survey_panel_scan_never_uses_underlying_buttons_or_submission(self):
        image=Image.new('RGB',(1920,1080))
        def row(t,y):return ([[768,y]]*4,t,.99)
        question=row('您对刚刚进行的这场战斗满意度如何？',100)
        close=row('关闭',600)
        for lines in ([row('返回港口',650)],[row('加入战斗',100)],[question,row('提交',600)],
                      [close],[question,close,close]):
            engine=Mock(return_value=(lines,None))
            self.assertEqual(classify(image,engine,phase='survey'),WAIT)
            engine.assert_called_once()
        engine=Mock(return_value=([question,close],None))
        self.assertEqual(classify(image,engine,phase='survey'),('dismiss_survey',(960,720)))
        engine.assert_called_once()

    def test_survey_weak_duplicate_still_blocks_both_port_paths(self):
        image=Image.new('RGB',(1280,960))
        rows=[([[576,y]]*4,t,score) for t,y,score in (
            ('您对刚刚进行的这场战斗满意度如何？',100,.99),('关闭',600,.66),('关闭',820,.54))]
        for phase in ('survey','port_candidate'):
            engine=Mock(side_effect=([([],None)]*3 if phase!='survey' else [])+[(rows,None)])
            self.assertEqual(classify(image,engine,phase=phase),WAIT)
            self.assertEqual(engine.call_count,1 if phase=='survey' else 4)

    def test_survey_native_retry_needs_complete_unique_matching_pair(self):
        image=Image.new('RGB',(1280,960))
        def row(t,x,y,s=.99):return ([[x,y]]*4,t,s)
        question='您对刚刚进行的这场战斗满意度如何？'
        scaled=[row(question,576,100),row('关闭',576,600,.595)]
        question_native=row(question,384,67)
        close=row('关闭',384,400)
        for raw,expected in (([question_native,close],('dismiss_survey',(640,640))),
                             ([close],WAIT),([question_native,row('关闭',300,400)],WAIT),
                             ([question_native,close,row('关闭',384,500,.54)],WAIT),
                             ([question_native,row('关闭',384,400,.595)],WAIT)):
            engine=Mock(side_effect=[(scaled,None),(raw,None)])
            self.assertEqual(classify(image,engine,phase='survey'),expected)
            self.assertEqual(engine.call_count,2)

    def test_persistent_survey_only_closes_once_and_suppresses_the_port_behind_it(self):
        self.publish('survey')
        def advance(_):
            self.now+=.5
            if self.seq>318:raise AssertionError('unexpected loop')
            self.publish('survey' if self.seq<309 else 'port')
        self.visual.side_effect=lambda phase: ('dismiss_survey',(950,710)) if phase=='survey' else ('queue',(960,30))
        with patch('tools.queue_asymmetric_port.time.sleep',side_effect=advance):
            process_port('trial',self.receipt,self.io,Mock(),Mock(),self.visual,flow=self.flow,staged_return=True)
        self.assertEqual([call.args[0] for call in self.io.click.call_args_list],[(950,710),(960,30)])
        self.assertEqual([c.args[0] for c in self.visual.call_args_list].count('survey'),2)

    def test_unreadable_survey_after_close_cannot_expose_header_or_reuse_request(self):
        self.visual.return_value=('dismiss_survey',(950,710))
        for _ in range(2):
            self.publish('survey')
            action=self.flow.observe(self.visual)
        self.flow.guard(action)
        self.flow.recheck(action)
        self.visual.reset_mock()
        header=Mock()
        for _ in range(3):
            self.publish()
            sample=json.loads(self.flow.path.read_bytes())
            sample['changes'][-1]['fields']['surveyData']=dict(state='read_failed')
            self.flow.path.write_text(json.dumps(sample))
            self.assertEqual(self.flow.observe(self.visual,staged_return=True,header=header),WAIT)
        self.visual.assert_not_called()
        header.assert_not_called()
        self.publish()
        sample=json.loads(self.flow.path.read_bytes())
        sample['last_disconnect_seq']=sample['seq']-1
        self.flow.path.write_text(json.dumps(sample))
        with self.assertRaisesRegex(RuntimeError,'context changed'):
            self.flow.observe(self.visual,staged_return=True,header=header)
        header.assert_not_called()

    def test_terminal_observation_requires_matching_task_context(self):
        self.publish()
        s=json.loads(self.flow.path.read_bytes())
        s.update(in_battle=True,battle_serial=1)
        s['changes'][-1]['fields']=dict(battle=True,own=dict(alive=False,respawn=0),ended=False)
        self.flow.path.write_text(json.dumps(s))
        self.assertIsNone(self.flow.read(terminal=True))
        auto=json.loads(self.flow.task.read_bytes())
        self.flow.task.write_text(json.dumps(dict(auto,in_battle=True)))
        self.assertIsNone(self.flow.read(terminal=True))
        self.flow.task.write_text(json.dumps(dict(auto,in_battle=True,battle_seq=1)))
        self.assertIsNone(self.flow.read())
        self.assertEqual(self.flow.read(terminal=True)[1]['phase'],'sunk')
        self.now+=2
        self.assertIsNone(self.flow.read(terminal=True))

    @unittest.skipUnless(find_spec('cv2'), 'requires the packaged OCR environment')
    def test_port_button_checks_label_and_shape_independently(self):
        image=Image.new('RGB',(1920,1080))
        engine=Mock()
        self.assertIsNone(locate_port_button(image,engine))
        engine.assert_not_called()
        image.paste((180,60,0),(886,7,1034,54))
        def label(text,x=288,confidence=.99):
            return ([[x,30]]*4,text,confidence*len(text)/(len(text)+1))
        button=label('加入战斗')
        for lines,expected in [
                ([button],('queue',(960,30))),([label('加 入战斗')],('queue',(960,30))),
                ([button,button],WAIT),
                ([button,label('训练战斗')],WAIT),([label('加入战斗',185)],WAIT),
                ([label('加入战斗',confidence=.88)],None),([label('提交')],None)]:
            engine.return_value=lines,None
            self.assertEqual(locate_port_button(image,engine),expected)

    def test_fast_path_only_runs_after_port_confirmation(self):
        marker=Mock()
        backend=Mock()
        with patch.dict('sys.modules',{'rapidocr_onnxruntime':Mock()}), \
             patch('tools.queue_asymmetric_port.read_client',return_value=Image.new('RGB',(1920,1080))), \
             patch('tools.queue_asymmetric_port.locate_port_button',return_value=('queue',(960,30))) as narrow, \
             patch('tools.queue_asymmetric_port.classify',return_value=WAIT) as full:
            reader=port_reader(backend,Mock(),marker)
            for label in ('loading','daily','wrong','denied','survey','hidden','port'):
                self.publish(label)
                self.flow.observe(reader)
                if label!='port':
                    self.publish(label)
                    self.flow.observe(reader)
            narrow.assert_not_called()
            self.assertTrue(full.called)
            self.publish()
            self.assertEqual(self.flow.observe(reader),('queue',(960,30)))
            narrow.assert_called_once()
            self.publish('survey')
            with self.assertRaises(RuntimeError):self.flow.guard(('queue',(960,30)))

    def test_native_strip_only_after_confirmed_state_and_matching_names(self):
        image=Image.new('RGB',(2880,1620),'gray')
        def item(text,x,y):return ([[x,y]]*4,text,.99)
        local=[item('非对称战斗',734,28)]
        ship=[item('X施里芬',274,66)]
        header=[item('非对称战斗',1528,28),item('X施里芬',2219,152)]
        native=[item('非对称战斗',826,31),item('加入战斗',548,45)]
        def test(phase,top,strip):
            read=Mock(side_effect=[(a,None) for a in [local,ship,[],top,strip]])
            return classify(image,read,phase=phase)
        self.assertEqual(test('port_candidate',header,native),('queue',(1440,45)))
        self.assertEqual(test(None,header,native),WAIT)
        self.assertEqual(test('port_candidate',header[:1],native),WAIT)
        self.assertEqual(test('port_candidate',header,native+[native[1]]),WAIT)

    def test_install_includes_observer_and_preserves_live_snapshot(self):
        import solver
        game=self.source.parents[4]
        (self.source.parents[2]/'bin64').mkdir()
        (self.source.parents[2]/'bin64/WorldOfWarships64.exe').touch()
        self.publish()
        before=self.flow.path.read_bytes()
        with patch.object(solver,'ROOT',game/'pkg'):
            import shutil
            for mod in ('TelemetryProbe','PortObserver','AutoTask'):
                shutil.copytree(Path(__file__).parents[1]/'sandbox'/mod,solver.ROOT/'sandbox'/mod)
            solver.configure_mods(game)
            solver.configure_mods(game)
            self.assertEqual((self.flow.path.parent/'Main.py').read_bytes(),
                             (solver.ROOT/'sandbox/PortObserver/Main.py').read_bytes())
            self.assertEqual(self.flow.path.read_bytes(),before)

    def publish_result(self,n,*,screen=323,port=False,balancer=False,warning=0,serial=1):
        d=json.loads((Path(__file__).parent/'fixtures/port-results-13699633.json').read_bytes())
        change=next(c for c in d['changes'] if c['seq']==screen)
        self.now=change['at']+(n-screen)*.5
        flags=dict(balancer=balancer,port=port,ship_preview=False,default_ship_preview=False,
                   collection_preview=False,research=False)
        change['fields']['port_routes']=dict(state='observed',flags=flags)
        change['fields']['continuousBattleEnter']['rows'][0]['warningReasons']=warning
        self.flow.path.write_text(json.dumps(dict(d,battle_serial=serial,seq=n,at=self.now,changes=[change])))
        self.flow.task.write_text(json.dumps(dict(schema=3,at=self.now,in_battle=False,
            battle_seq=serial,session='1970-01-01 00:00:00')))

    def test_idle_result_close_is_once_and_needs_two_real_port_heartbeats(self):
        self.publish_result(323)
        actions=[]
        def close(check):
            check()
            actions.append('escape')
        sequence=iter([324,325,326,335,340,341,342])
        def advance(delay):
            n=next(sequence)
            if n<335:self.publish_result(n)
            else:self.publish_result(n,screen=335 if n==335 else 340,port=n>=340)
        with patch('tools.queue_asymmetric_port.time.sleep',side_effect=advance):
            process_port(None,None,self.io,Mock(),Mock(),self.visual,flow=self.flow,
                         return_only=True,close_results=close)
        self.assertEqual(actions,['escape'])
        self.assertIsNone(self.flow.pending)
        self.visual.assert_not_called()
        self.io.click.assert_not_called()

    def test_staged_result_return_uses_key_then_verifies_port_button_separately(self):
        self.publish_result(323)
        self.io.key_pulse.side_effect=lambda key,**kw:kw['before_press']()
        sequence=iter([324,325,326,335,340,341,342,343,344,345])
        def advance(_):
            n=next(sequence)
            if n<335:self.publish_result(n)
            else:self.publish_result(n,screen=335 if n==335 else 340,port=n>=340)
        with patch('tools.queue_asymmetric_port.time.sleep',side_effect=advance):
            process_port('test',self.receipt,self.io,Mock(),Mock(),self.visual,flow=self.flow,staged_return=True)
        self.assertEqual([c.args[0] for c in self.io.key_pulse.call_args_list],['escape'])
        self.assertEqual([c.args[0] for c in self.visual.call_args_list],['port_candidate']*2)
        self.io.click.assert_called_once()
        self.assertIsNone(self.flow.pending)

    def publish_interposed_survey(self,n,*,known=True,serial=1):
        self.publish_result(n,serial=serial)
        data=json.loads(self.flow.path.read_bytes())
        change=data['changes'][-1]
        change.update(seq=326,at=change['at']+1.5)
        fields=change['fields']
        fields['windowManager']['rows'][0]['windows']['top']='InGameSurveyWindow'
        fields['surveyData']=dict(state='observed',count=1,rows=[
            dict(answered=False,satisfaction_prompt=known)])
        self.flow.path.write_text(json.dumps(data))

    def test_survey_arriving_during_return_keeps_the_original_receipt(self):
        self.publish_result(323)
        sequence=iter([324,325,326,327,328,329,335,340,341,342,343])
        calls=[]
        def advance(_):
            n=next(sequence)
            if 326<=n<335:self.publish_interposed_survey(n)
            elif n<335:self.publish_result(n)
            else:self.publish_result(n,screen=335 if n==335 else 340,port=n>=340)
        def key(k,**kw):
            kw['before_press']()
            calls.append((k,self.flow.pending.before['seq']))
        self.io.key_pulse.side_effect=key
        with patch('tools.queue_asymmetric_port.time.sleep',side_effect=advance):
            process_port('test',self.receipt,self.io,Mock(),Mock(),self.visual,flow=self.flow,staged_return=True)
        self.assertEqual(calls,[('escape',325),('escape',325)])
        self.assertEqual([c.args[0] for c in self.visual.call_args_list],['port_candidate']*2)
        self.io.click.assert_called_once()
        self.assertIsNone(self.flow.pending)

    def test_ambiguous_survey_during_return_allows_only_the_close_label(self):
        def observe():
            return self.flow.observe(self.visual,return_only=True,idle_close=True)
        self.publish_result(323)
        observe()
        self.publish_result(324)
        self.flow.guard(observe())
        original=self.flow.pending
        self.visual.return_value=('queue',(960,30))
        for n in (326,327):
            self.publish_interposed_survey(n,known=False)
            self.assertEqual(observe(),WAIT)
        self.visual.assert_called_once_with('survey')
        self.visual.return_value=('dismiss_survey',(940,689))
        self.publish_interposed_survey(328,known=False)
        self.assertEqual(observe(),self.visual.return_value)
        self.assertIs(self.flow.pending,original)
        self.publish_interposed_survey(329,known=False,serial=2)
        with self.assertRaisesRegex(RuntimeError,'context_changed'):observe()

    def test_survey_close_cannot_extend_the_return_deadline(self):
        def observe():
            return self.flow.observe(self.visual,return_only=True,idle_close=True)
        self.publish_result(323)
        observe()
        self.publish_result(324)
        self.flow.guard(observe())
        self.publish_interposed_survey(326)
        observe()
        self.publish_interposed_survey(327)
        action=observe()
        self.assertEqual(action,('close_survey',None))
        self.flow.guard(action)
        self.publish_interposed_survey(345)
        with self.assertRaisesRegex(RuntimeError,'expired'):self.flow.recheck(action)
        self.visual.assert_not_called()

    def test_port_return_does_not_accept_matchmaking_as_success(self):
        for n in (323,324):
            self.publish_result(n)
            action=self.flow.observe(self.visual,return_only=True,idle_close=True)
        self.assertEqual(action,('close_results',None))
        self.flow.guard(action)
        self.publish_result(325,balancer=True)
        with self.assertRaisesRegex(RuntimeError,'context_changed'):
            self.flow.observe(self.visual,return_only=True,idle_close=True)
        self.visual.assert_not_called()

    def test_no_idle_shortcut_during_queue_or_when_routes_not_verified(self):
        self.visual.return_value=('return',(960,1000))
        for index,(idle,flags) in enumerate(((False,{}),(True,dict(port=True)),(True,dict(warning=4)))):
            for n in (323+2*index,324+2*index):
                self.publish_result(n,**flags)
                action=self.flow.observe(self.visual,return_only=idle,idle_close=True)
            self.assertEqual(action,('return',(960,1000)))

    def test_live_results_to_port_does_not_require_result_deletion(self):
        data=json.loads((Path(__file__).parent/'fixtures/port-results-13699633.json').read_bytes())
        history=data['changes']
        def load(seq):
            change=next(c for c in history if c['seq']==seq)
            self.now=change['at']
            self.flow.path.write_text(json.dumps(dict(data,seq=seq,at=self.now,changes=[change])))
            self.flow.task.write_text(json.dumps(dict(schema=3,at=self.now,in_battle=False,
                battle_seq=1,session='1970-01-01 00:00:00')))
            return self.flow.read()[1]
        self.assertEqual(load(321)['phase'],'review')
        self.assertEqual(load(323)['phase'],'results')
        self.assertEqual(self.flow.observe(self.visual),WAIT)
        row=load(335)
        self.assertTrue(row['previous_result_retained'])
        self.assertEqual(self.flow.observe(self.visual),WAIT)
        self.assertEqual(load(340)['phase'],'port_candidate')
        self.assertEqual(self.flow.observe(self.visual),WAIT)
        self.now+=.5
        self.flow.path.write_text(json.dumps(dict(data,seq=341,at=self.now)))
        self.assertEqual(self.flow.observe(self.visual),('queue',(960,30)))
