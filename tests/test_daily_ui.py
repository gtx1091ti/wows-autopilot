import copy,json,unittest
from datetime import datetime,timedelta,timezone
from pathlib import Path
from wows_autopilot.daily_ui import decode_daily_progress,join_port_scene,decide_port_progress
from wows_autopilot.daily_cycle import DailyCycle

ROOT=Path(__file__).resolve().parents[1]

def frame(sequence=1,xp=3240,boundary=1800000000,account=123):
    return {'game_version':'15,11,0,13699633','session':'synthetic-ui','sequence':sequence,
            'utc':(datetime(2026,12,4,tzinfo=timezone.utc)+timedelta(seconds=sequence)).isoformat(),
            'battle_started':False,'port_progress':{'lootbox_ui_entity_id':12,
                'account':{'dbId':account,'isSelfPlayer':True,'realm':'fixture','online':True,'inBattle':False},
                'storage':{'lootExp':xp,'boughtToday':0,'inStorage':99,'dropAt':boundary},
                'config':{'prices':[2000,12500,37000],'maxBought':3}}}


class DailyUITests(unittest.TestCase):
    def setUp(self):
        self.schema=json.loads((ROOT/'assets/ui/13699633/daily-ui-schema.json').read_text())
        self.cycle=DailyCycle()
    def send(self,f,ready=False):
        observation=decode_daily_progress(f,self.schema);self.assertTrue(observation['usable'],observation['missing'])
        parsed=join_port_scene(observation,{'phase':'port','ship':'Schlieffen','mode':'asymmetric'},f['sequence'])
        return self.cycle.decide(parsed,observation['capture_stamp'],observation['capture_stamp'].captured_at,combat_ready=ready)

    def test_inventory_and_claim_count_do_not_replace_daily_xp(self):
        result=decode_daily_progress(frame(),self.schema)
        self.assertFalse(result['third_box_xp_reached']);self.assertEqual(result['remaining_to_third_box'],33760)
        self.assertEqual(result['progress']['next_box_remaining'],9260)
        complete=frame(xp=37000);complete['port_progress']['storage']['inStorage']=0
        self.assertTrue(decode_daily_progress(complete,self.schema)['third_box_xp_reached'])

    def test_two_structured_port_frames_stop_at_third_threshold(self):
        self.assertEqual(self.send(frame(1,37000)).operation,'observe_again')
        self.assertEqual(self.send(frame(2,37000)).operation,'stop')

    def test_queue_is_blocked_until_combat_is_ready(self):
        self.send(frame(1))
        self.assertEqual(self.send(frame(2)).operation,'combat_not_ready')
        self.assertEqual(self.send(frame(3),ready=True).operation,'queue')

    def test_reset_boundary_and_account_switch_cannot_reuse_completion(self):
        for change in ({'boundary':1800086400},{'account':456}):
            self.cycle=DailyCycle();self.send(frame(1,37000));self.send(frame(2,37000))
            self.assertEqual(self.send(frame(3,0,**change),ready=True).operation,'observe_again')
            self.assertEqual(self.send(frame(4,0,**change),ready=True).operation,'queue')

    def test_duplicate_frame_cannot_confirm_progress(self):
        self.send(frame(1,37000))
        self.assertEqual(self.send(frame(1,37000)).operation,'hold')

    def test_dynamic_thresholds_are_not_hardcoded(self):
        for sequence in (1,2):
            f=frame(sequence,9000);f['port_progress']['config']['prices']=[1000,5000,9000]
            intent=self.send(f)
        self.assertEqual(intent.operation,'stop')

    def test_bad_context_values_and_partial_reset_are_rejected(self):
        variants=[]
        for key,value in (('lootExp',True),('dropAt',None),('boughtToday',3)):
            f=frame();f['port_progress']['storage'][key]=value;variants.append(f)
        f=frame();f['port_progress']['account']['isSelfPlayer']=False;variants.append(f)
        f=frame();f['battle_started']=True;variants.append(f)
        f=frame();f['port_progress']['config']['prices']=[2000,12500,12500];variants.append(f)
        for f in variants:self.assertFalse(decode_daily_progress(f,self.schema)['usable'])

    def test_scene_join_needs_same_frame_and_confirmed_port(self):
        observation=decode_daily_progress(frame(),self.schema)
        with self.assertRaises(ValueError):join_port_scene(observation,{'phase':'port'},2)
        with self.assertRaises(ValueError):join_port_scene(observation,{'phase':'queue'},1)

    def test_explicit_timezone_does_not_refresh_old_capture(self):
        a=frame();b=copy.deepcopy(a);b['utc']='2026-12-04T09:00:01+09:00'
        self.assertEqual(decode_daily_progress(a,self.schema)['capture_stamp'].captured_at,
                         decode_daily_progress(b,self.schema)['capture_stamp'].captured_at)

    def test_failed_structured_read_invalidates_an_existing_receipt(self):
        self.send(frame(1));self.send(frame(2));self.assertIsNotNone(self.cycle.receipt)
        bad=frame(3);bad['port_progress']['storage']['dropAt']=None
        intent=decide_port_progress(self.cycle,decode_daily_progress(bad,self.schema),
                                   {'phase':'port','ship':'Schlieffen','mode':'asymmetric'},3,0,True)
        self.assertEqual(intent.operation,'observe_again');self.assertIsNone(self.cycle.receipt)
        self.assertEqual(self.send(frame(4),ready=True).operation,'observe_again')
