"""Daily XP claims are isolated from the queue and other port operations."""
import json
import os
import subprocess
from tempfile import TemporaryDirectory
import unittest
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

from tests import test_daily_duty, test_external_tasks
from tools import auto_task_daemon as daemon
from wows_autopilot.daily_containers import DailyCollection, DailyProgress, selected_type, TYPES
from wows_autopilot.port_observation import inspect_port

ROOT=Path(__file__).resolve().parents[1]
FLAGS=('balancer','research','ship_preview','default_ship_preview','collection_preview',
       'custom_ship_preview','management','exterior','profile','battle_type_chooser_show')


def prefs(**kw):
    return dict(dict(session='session',battle_seq=7,in_battle=False,control_mode='internal',
                     run_token=1,halt_token=0,prefs_ready=True,container_type=2,collect_containers=True,
                     daily_bridge=1),**kw)


def one(**kw):
    return dict(state='observed',count=1,rows=[kw])


def observe(seq, dock=True, earned=26936, count=0, busy=False, stamp=None, **extras):
    stamp=1000.+seq*.5 if stamp is None else stamp
    flags=dict.fromkeys(FLAGS,False)
    flags.update(port=dock,main=dock,barge=not dock,battle_type_chooser_hide=True)
    items=dict(state='observed',prices=[2000,12500,37000],maxBought=3,dropAt=1000000,
               boughtToday=count,lootExp=earned,inStorage=5,chosenBoxType=2 if count else 0,animation=dict(active=busy,open=False))
    items.update(extras)
    fields=dict(port_routes=dict(state='observed',flags=flags),daily_boxes=items,
                windowManager=one(windows=dict(top='ChatNotificationsPanel')),division='empty',
                loginProgress=one(isConnected=True,doneLoading=True),
                gamefaceGlobalState=one(gamefaceHasControl=False),webBrowserGlobalState=dict(state='empty',count=0),
                surveyData=dict(state='empty',count=0),battleResultsStructured=dict(state='empty',count=0),
                active_ship=4284429648,shipSelection=one(currentShipId=4284429648,isFitForBattleType=True),
                battleType=one(type='CooperativeBattle',selected=True,status=0,battleTypeGameParamId=0,
                               denials={'count':0}))
    change=dict(seq=seq,at=stamp,fields=fields)
    sample=dict(at=stamp,seq=seq,session=900.,schema=1,read_only=True,battle_serial=7,
                in_battle=False,changes=[change])
    return sample,inspect_port(sample,session=900.,now=stamp,build='13699633',duty_mode=None)


def feed(v,seq,*args,state=None,**kw):
    current=observe(seq,*args,**kw)
    v.tick(state or prefs(), current, current[0]['at'])
    return v.lease


def build_panel(root, image=None):
    exe=compile_panel(root,'ContainerSettings')
    subprocess.run([exe,Path(root)/'offline']+([image] if image else []),check=True,timeout=20)


def compile_panel(root, main):
    """One test program around the real window."""
    folder=Path(root)
    compiler=Path(os.environ['WINDIR'])/'Microsoft.NET/Framework64/v4.0.30319/csc.exe'
    source=ROOT/'installer'
    exe=folder/(main+'.exe')
    subprocess.run([compiler,'/nologo','/codepage:65001','/nowarn:0649','/main:'+main,'/out:'+str(exe),
        '/r:System.Web.Extensions.dll','/r:System.Windows.Forms.dll','/r:System.Drawing.dll',
        '/r:System.IO.Compression.dll','/r:System.IO.Compression.FileSystem.dll',
        source/'Setup.cs',source/'Channel.cs',source/'Delta.cs',source/'TaskPanel.cs',source/'ResearchPage.cs',
        ROOT/'tests/ContainerSettings.cs',ROOT/'tests/ResearchSettings.cs'],check=True,stdout=subprocess.DEVNULL)
    return exe



class DailyTests(unittest.TestCase):
    def test_old_and_invalid_settings_never_activate(self):
        for x in ({},prefs(collect_containers=1),prefs(container_type=0),
                  prefs(container_type=5),prefs(container_type=True),prefs(container_type='3')):
            self.assertEqual(selected_type(x),0)
        for code in TYPES:
            self.assertEqual(selected_type(prefs(container_type=code)),code)

    def test_boundaries_are_the_live_schedule_not_storage(self):
        for xp,want in [(0,0),(1999,0),(2000,1),(12499,1),(12500,2),(36999,2),(37000,3),(38200,3)]:
            for count in range(4):
                d=observe(1,earned=xp,count=count,inStorage=111)[0]['changes'][0]['fields']['daily_boxes']
                item=DailyProgress.from_fields(d)
                self.assertEqual(item.available if item else None,want-count if count<=want else None)
        for x in [dict(prices=[3,2,4]),dict(maxBought=4),dict(prices=[1,3,True]),
                  dict(lootExp=float('nan')),dict(dropAt=0),dict(boughtToday=1.25),dict(state='missing')]:
            self.assertIsNone(DailyProgress.from_fields(dict(d,**x)))
        self.assertEqual(DailyProgress.from_fields(dict(d,prices=[1.,2.,3.],boughtToday=0,lootExp=2)).available,2)

    def test_two_fresh_frames_per_action_and_animation(self):
        v=DailyCollection(prefs(),1000.)
        self.assertIsNone(feed(v,1))
        self.assertIsNone(feed(v,1))
        a=feed(v,2);self.assertEqual((a['op'],a['target']),('enter',2))
        for seq in range(3,15):
            self.assertIsNone(feed(v,seq,False,busy=True))
        self.assertEqual(feed(v,15,False)['op'],'enter')
        first=feed(v,16,False)
        self.assertEqual((first['op'],first['expected']),('claim',0))
        for i in range(17,26):self.assertEqual(feed(v,i,False),first)
        self.assertIsNone(feed(v,26,False,count=1,busy=True))
        self.assertIsNone(feed(v,27,False,count=1))
        second=feed(v,28,False,count=1)
        self.assertEqual((second['op'],second['expected']),('claim',1))
        self.assertEqual(second['visit'],first['visit'])
        self.assertIsNone(feed(v,29,False,count=2))
        self.assertEqual(feed(v,30,False,count=2)['op'],'back')
        self.assertFalse(v.safe_exit)
        for i in (31,32):self.assertIsNone(feed(v,i,count=2))
        self.assertEqual((v.reason,v.confirmed,v.safe_exit),('collected',2,True))

    def test_three_claims_require_matching_choice_and_idle_count_advances(self):
        for kind in TYPES:
            state=prefs(container_type=kind)
            flow=DailyCollection(state,1000.)
            issued=[]
            for seq,(port,done,active) in enumerate([
                    (True,0,False),(True,0,False),(False,0,False),(False,0,False),
                    (False,1,True),(False,1,False),(False,1,False),
                    (False,2,True),(False,2,False),(False,2,False),
                    (False,3,True),(False,3,False),(False,3,False),
                    (True,3,False),(True,3,False)],1):
                cmd=feed(flow,seq,port,40000,done,active,state=state,chosenBoxType=kind if done else 0)
                if cmd and cmd['op']=='claim':
                    self.assertEqual(cmd['kind'],kind)
                    self.assertFalse(active)
                    issued.append(cmd['expected'])
            self.assertEqual(issued,[0,1,2])
            self.assertEqual((flow.reason,flow.confirmed),('collected',3))
            self.assertIn('选择「'+TYPES[kind]+'」',flow.status())

        flow=DailyCollection(prefs(),1000.)
        for seq in (1,2):feed(flow,seq)
        for seq in (3,4):feed(flow,seq,False)
        for seq in (5,6):self.assertIsNone(feed(flow,seq,False,count=1,chosenBoxType=1))
        self.assertEqual(flow.reason,'unconfirmed_choice')
        self.assertFalse(flow.safe_exit)

    def test_closed_survey_evidence_cannot_be_reused_for_another_prompt(self):
        v=DailyCollection(prefs(),1000.)
        for seq in range(1,6):
            snapshot,review=observe(seq,dock=seq<3)
            fields=snapshot['changes'][-1]['fields']
            fields['surveyData']=one(type='radio',satisfaction_prompt=True,answered=False)
            if seq<3:review['closed_survey_retained']=True
            if seq==5:
                snapshot['ui_incidents']=[dict(kind='survey_window',seq=5,serial=7)]
                fields['windowManager']=one(windows=dict(top='InGameSurveyWindow'))
            v.tick(prefs(),(snapshot,review),1000+seq*.5)
            if seq==4:self.assertTrue(v.lease['closed_survey'])
        self.assertIsNone(v.lease)


    def test_zero_claims_skip_navigation_and_observe_reset(self):
        for earned,count in [(0,0),(12000,1),(29000,2),(40000,3)]:
            v=DailyCollection(prefs(),1000.)
            for seq in (1,2):self.assertIsNone(feed(v,seq,earned=earned,count=count))
            self.assertEqual((v.safe_exit,v.reason),(True,'none'))
        v=DailyCollection(prefs(),1000.)
        feed(v,1);feed(v,2);feed(v,3,False,dropAt=2000000)
        self.assertEqual((v.safe_exit,v.reason,v.lease),(False,'period_changed',None))

    def test_cannot_cross_session_operator_or_unconfirmed_claim(self):
        for diff in [dict(collect_containers=False),dict(session='new'),dict(run_token=2),dict(halt_token=1),
                     dict(container_type=4),dict(panel_open=True),dict(battle_seq=8),dict(in_battle=True)]:
            v=DailyCollection(prefs(),1000.)
            feed(v,1);feed(v,2);feed(v,3,False);feed(v,4,False)
            self.assertEqual(v.lease['op'],'claim')
            self.assertIsNone(feed(v,5,False,state=prefs(**diff)))
            self.assertTrue(v.done)
            self.assertFalse(v.safe_exit)
        for n,reason in [(2,'unexpected_count'),(0,'timeout_claim')]:
            v=DailyCollection(prefs(),1000.)
            feed(v,1);feed(v,2);feed(v,3,False);feed(v,4,False);feed(v,5,False,count=n)
            if not n:v.tick(prefs(),None,1043.)
            self.assertEqual((v.reason,v.lease,v.safe_exit),(reason,None,False))
            self.assertIsNone(feed(v,100,False,count=1))

    def test_overlay_disconnect_changed_inventory_and_no_bridge(self):
        for blocked in ('window','survey','login','route','foreground','loading','reconnect'):
            v=DailyCollection(prefs(),1000.)
            feed(v,1);sample=observe(2);f=sample[0]['changes'][0]['fields']
            if blocked=='window':f['windowManager']=one(windows=dict(top='InGameSurveyWindow'))
            if blocked=='survey':f['surveyData']=one(answered=False)
            if blocked=='login':f['loginProgress']=one(isConnected=False,doneLoading=True)
            if blocked=='route':f['port_routes']['flags']['ship_preview']=True
            if blocked=='loading':f['preparing_for_battle']=True
            if blocked=='reconnect':sample[0]['last_disconnect_seq']=2
            v.tick(prefs(),sample,1001.,foreground=blocked!='foreground')
            self.assertIsNone(v.lease)
        v=DailyCollection(prefs(),1000.)
        feed(v,1);feed(v,2,state=prefs(daily_bridge=0))
        self.assertEqual(v.reason,'missing_bridge')
        v=DailyCollection(prefs(),1000.,limit=1)
        feed(v,1);feed(v,2);feed(v,3,False)
        self.assertEqual(feed(v,4,False)['target'],1)
        feed(v,5,False,count=1,inStorage=6)
        self.assertEqual(feed(v,6,False,count=1,inStorage=6)['op'],'back')

    def test_disabled_or_failed_final_return_cannot_start_collection(self):
        for enabled,verified,switch,stop in [(False,True,False,False),(True,False,False,False),
                                               (True,True,True,False),(True,True,False,True),
                                               (True,True,False,False)]:
            fixture=test_daily_duty.ScheduleLifecycleTests()
            fixture.setUp()
            try:
                o=fixture.o
                state=prefs(session='owned',daily_plan=deepcopy(test_daily_duty.PLAN),collect_containers=enabled,
                            exit_when_done=True)
                o.run_seen=1;o.halt_seen=0
                o.start_task(state,'window')
                o.task.update(final_port=True,completed=2 if switch else 6,switch_port=switch,stop_after_battle=stop)
                o.battle_key=o.exit_origin=('owned',7)
                o.child_kind='final_port';o.child=Mock(pid=42);o.child.poll.return_value=0
                o.child_log=fixture.root/'exit.log'
                o.child_log.write_text(json.dumps(dict(verified_port=verified,battle_serial=7,queue_clicks=0)))
                with patch.object(daemon,'bound_game_window',return_value=False):o.reap(state)
                should=enabled and verified and not switch and not stop
                self.assertEqual(o.collection is not None,should)
                if should:
                    self.assertTrue(o.task['final_port'])
                    self.assertIsNone(o.closing)
                    with self.assertRaises(RuntimeError):o.launch('next_battle')
                    o.end_task('stop')
                    self.assertIsNone(o.collection)
            finally:fixture.doCleanups()

    def test_settings_bridge_and_day_order(self):
        e=test_external_tasks.ExternalTasks()
        e.setUp();self.addCleanup(e.doCleanups)
        mod=e.load()
        self.assertFalse(mod.collect_containers)
        self.assertEqual(mod.container_type,3)
        cmd=dict(schema=1,guard=True,login_start=False,exit_when_done=False,count=1,collect_containers=True)
        for code in (4,2,1,3,0,7,True,2.5):
            (e.folder/'external-task.json').write_text(json.dumps(dict(cmd,container_type=code)))
            mod.read_prefs()
            with (e.folder/'auto-task.json').open()as f:state=json.load(f)
            self.assertEqual(selected_type(state),code if type(code)is int and 1<=code<=4 else 0)
        mod.external=False;mod.cc.userPrefs=31
        e.hub.getSingleEntity.return_value={31:NS(userPrefs={'chatBoxWidth':dict(gtxap_plan_box=2,gtxap_plan_collect=1)})}
        mod.read_prefs()
        self.assertEqual(selected_type(json.loads((e.folder/'auto-task.json').read_bytes())),2)

    def daily_client(self):
        e=test_external_tasks.ExternalTasks()
        e.setUp();self.addCleanup(e.doCleanups)
        mod=e.load()
        mod.collect_containers=True
        mod.container_type=2
        mod.daily_bridge=True
        mod.battle_seq=7
        flags=dict.fromkeys(FLAGS,False)
        flags.update(port=True,main=True,barge=False,battle_type_chooser_hide=True)
        storage=NS(dropAt=1000000,lootExp=26936,boughtToday=0)
        keys=['loginProgress','windowManager','route','gamefaceGlobalState','lootboxStorageComponent',
              'lootboxConfigComponent','surveyData','mods_DataComponent']
        mod.cc=NS(**{key:key for key in keys})
        data={'loginProgress':[dict(loginProgress=NS(isConnected=True,doneLoading=True))],
              'windowManager':[dict(windowManager=NS(windowQueue=['ChatNotificationsPanel']))],
              'gamefaceGlobalState':[dict(gamefaceGlobalState=NS(gamefaceHasControl=False))],
              'lootboxConfigComponent':[dict(lootboxStorageComponent=storage,
                  lootboxConfigComponent=NS(maxBought=3, prices=[2000,12500,37000]))]}
        def lookup(name):
            if name=='route':return [dict(route=NS(name=k,isActive=v)) for k,v in flags.items()]
            return data.get(name,[])
        e.hub.getEntityCollections.side_effect=lookup
        return e,mod,flags,storage,data

    def test_native_recheck_uses_the_same_collection_and_one_navigation(self):
        e,mod,flags,storage,data=self.daily_client()
        mod.daily_command.__globals__['epoch']=lambda:1001
        order=dict(visit='0'*24,op='enter',serial=7,kind=2,issued=1000.,reset=1000000,target=2,expected=0,
                   mode='external',run=mod.prefs[4],halt=mod.prefs[5])
        card=dict(session=mod.session,at=1000.8,running=True,daily_collection=order)
        mod.read_daemon=lambda:card
        self.assertEqual(mod.daily_command()['openDaily'],1)
        self.assertIsNone(mod.daily_command())
        flags.update(main=False,port=False,barge=True)
        order.update(op='claim',issued=1000.9)
        self.assertEqual(mod.daily_command()['dailyKind'],2)
        for patch0 in [dict(kind=1), dict(mode='internal'),dict(reset=1000001),dict(serial=6),dict(halt=9),
                       dict(expected=1),dict(target=3),dict(target=0),dict(op='back'),dict(issued=1002.)]:
            with patch.dict(order,patch0):
                self.assertIsNone(mod.daily_command(),patch0)
        storage.boughtToday=1
        self.assertIsNone(mod.daily_command())
        order['expected']=1
        self.assertEqual(mod.daily_command()['dailyExpected'],1)
        storage.boughtToday=2
        order.update(op='back',expected=2)
        self.assertEqual(mod.daily_command()['dailyOp'],'back')
        for blocker in ['division','webBrowserGlobalState','surveyData']:
            with patch.dict(data,{blocker:[{}]}):
                self.assertIsNone(mod.daily_command(),blocker)
        with patch.dict(card,{'running':False}):self.assertIsNone(mod.daily_command())
        with patch.dict(card,{'at':990}):self.assertIsNone(mod.daily_command())

    def test_full_card_pipeline_then_close_after_return_only(self):
        for mode in ('internal','external'):
            e,mod,flags,storage,_=self.daily_client()
            mod.external=mode=='external'
            mod.session='owned'
            mod.prefs=(False, True, True, 1, 1, 0)
            # Use the actual on-disk service card and client decoder here.
            # A mock action receipt alone would hide a broken handoff.
            card=e.folder/'auto-task-daemon.json'
            posted=[]
            e.ui.addDataComponentWithId.side_effect=lambda k,name,row:posted.append(row.copy())
            e.ui.updateUiElementData.side_effect=lambda k,row:posted.append(row.copy())
            fixture=test_daily_duty.ScheduleLifecycleTests()
            fixture.setUp()
            try:
                o=fixture.o
                s=prefs(session='owned',control_mode=mode,daily_plan=deepcopy(test_daily_duty.PLAN),
                        exit_when_done=True)
                o.run_seen=1;o.halt_seen=0
                o.start_task(s,'window')
                o.task.update(final_port=True,completed=6)
                o.battle_key=o.exit_origin=('owned',7)
                o.child_kind='final_port';o.child=Mock(pid=42);o.child.poll.return_value=0
                o.child_log=fixture.root/'exit.log'
                o.child_log.write_text(json.dumps(dict(verified_port=True,battle_serial=7,queue_clicks=0)))
                with patch.object(daemon.time,'time',return_value=1000.),patch.object(daemon.PortFlow,'installed'):
                    o.reap(s)
                self.assertIsNotNone(o.collection)
                o.stop_keys.signal.clear()
                root=fixture.root
                with (patch.object(daemon,'CARD',card),patch.object(daemon,'STATUS',root/'status.json'),
                      patch.object(daemon,'bound_game_window',return_value=True),
                      patch.object(daemon.user,'GetForegroundWindow',return_value=777),
                      patch.object(daemon.user,'IsIconic',return_value=False),
                      patch.object(daemon.user,'PostMessageW') as exit_game):
                    for seq,(dock,count,op) in enumerate([(True,0,None),(True,0,'enter'),(False,0,'enter'),
                                (False,0,'claim'),(False,1,None),(False,1,'claim'),(False,2,None),
                                (False,2,'back'),(True,2,None),(True,2,None)],1):
                        o.collection_port.read.return_value=observe(seq,dock,count=count)
                        with patch.object(daemon.time,'time',return_value=1000+seq*.5):
                            o.daily_step(s,(777,99))
                            o.publish(s,(777,99))
                        present=json.loads(card.read_bytes())
                        self.assertEqual((present.get('daily_collection')or{}).get('op'),op)
                        self.assertEqual(exit_game.call_count,int(seq==10))
                        flags.update(port=dock,main=dock,barge=not dock)
                        storage.boughtToday=count
                        for i in range(3):
                            now=1000+seq*.5+i*.16
                            mod.daily_command.__globals__['epoch']=lambda:now
                            mod.port_selection(now)
                    self.assertEqual(sum(row.get('openDaily')==1 for row in posted),1)
                    self.assertEqual([(r['dailyOp'],r['dailyExpected']) for r in posted if r.get('dailyOp')],
                                     [('enter',0),('claim',0),('claim',1),('back',2)])
                    self.assertTrue(all(r['shipId']==r['modeId']==0 for r in posted))
                    self.assertNotIn('dailyOp',posted[-1])
                    self.assertIsNone(o.task)
                    self.assertIn('已领取 2',o.result)
                    self.assertFalse(present['running'])
            finally:fixture.doCleanups()

    def test_recorded_signals_claim_and_return_with_animation_and_duplicate_updates(self):
        # The VM changed stock and XP count together. Regular heartbeats
        # between changes are repeated with independent sequence numbers.
        raw=json.loads((ROOT/'tests/fixtures/daily-containers-13699633.json').read_bytes())
        rows=raw['changes']
        self.assertEqual([(r['boxes']['boughtToday'],r['boxes']['inStorage']) for r in rows],
                         [(0,5)]*4+[(1,6)]*2)
        self.assertEqual(rows[-1]['boxes']['chosenBoxType'],2)
        flow=DailyCollection(prefs(),1000.,limit=1)
        instructions=[]
        for n,idx in enumerate([0,0,1,1,2,2,3,4,4,4,5,5],1):
            row=rows[idx]
            snapshot,phase=observe(n,dock=row['isPort'])
            fields=snapshot['changes'][-1]['fields']
            fields['port_routes']['flags'].update(barge=row['barge'],main=row['isMain'])
            fields['windowManager']['rows'][0]['windows']['top']=row['top']
            fields['gamefaceGlobalState']['rows'][0]['gamefaceHasControl']=row['hasControl']
            fields['daily_boxes']=row['boxes']
            flow.tick(prefs(),(snapshot,phase),snapshot['at'])
            if flow.lease:
                key=(flow.lease['op'],flow.lease['expected'],flow.lease['kind'])
                if not instructions or instructions[-1]!=key:instructions.append(key)
        self.assertEqual(instructions,[('enter',0,2),('claim',0,2),('back',1,2)])
        self.assertTrue(flow.done and flow.safe_exit)
        self.assertEqual(flow.confirmed,1)

    def test_build_bound_page_preserves_foreign_ui(self):
        from wows_autopilot import container_page as page
        with TemporaryDirectory() as tmp:
            base=Path(tmp)/'res_mods'
            folder=base.parent/'idx';folder.mkdir()
            (folder/'gui.idx').touch()
            ext=base.parent/'ext.js';ext.write_bytes(b'/* first */')
            self.assertEqual(page.page_files(base.parent/'else'/'res_mods', ext),{})
            original=b'original from game'
            with patch.object(page.key_settings,'resources',return_value={page.PAGE:original}):
                missing=page.page_files(base,ext)
                self.assertNotIn(page.PAGE,missing)
                self.assertFalse(json.loads(missing[page.RECEIPT])['available'])
                with patch.object(page,'ORIGINAL',page.fingerprint(original)):
                    target=base/page.PAGE
                    record=base/page.RECEIPT
                    target.parent.mkdir(parents=True)
                    record.parent.mkdir(parents=True)
                    gen=page.page_files(base,ext)
                    target.write_bytes(gen[page.PAGE]);record.write_bytes(gen[page.RECEIPT])
                    self.assertEqual(gen,page.page_files(base,ext))
                    ext.write_bytes(b'/* second */')
                    self.assertEqual(page.page_files(base,ext)[page.PAGE],original+b'\n'+ext.read_bytes())
                    third=target.read_bytes()+b'/* appended elsewhere */'
                    target.write_bytes(third)
                    collision=page.page_files(base,ext)
                    self.assertNotIn(page.PAGE,collision)
                    self.assertEqual(json.loads(collision[page.RECEIPT])['reason'],'foreign_page')
                    self.assertEqual(target.read_bytes(),third)


    @unittest.skipUnless(os.name=='nt','Windows launcher')
    def test_actual_external_panel_options(self):
        with TemporaryDirectory() as root:
            build_panel(root)


    def test_native_page(self):
        p=subprocess.run(['node','--test','tests/daily_page.cjs'],cwd=ROOT,capture_output=True)
        self.assertEqual(p.returncode,0,(p.stdout+p.stderr).decode('utf8','replace')[-2000:])
