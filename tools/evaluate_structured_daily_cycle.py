"""Synthetic own-port component values through the actual daily coordinator."""
import json,sys
from dataclasses import asdict
from datetime import datetime,timezone,timedelta
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from wows_autopilot.daily_ui import decode_daily_progress,decide_port_progress
from wows_autopilot.daily_cycle import DailyCycle,CaptureStamp


def main():
    schema=json.loads((ROOT/'assets/ui/13699633/daily-ui-schema.json').read_text())
    cycle=DailyCycle();base=datetime(2026,12,4,tzinfo=timezone.utc);rows=[];account_scope=None
    stages=[('port',36999,1800000000,True,'observe_again'),('port',36999,1800000000,True,'queue'),
            ('queue',None,None,True,'wait'),('battle',None,None,True,'wait'),('results',None,None,True,'return_port'),
            ('port',37000,1800000000,True,'observe_again'),('port',37000,1800000000,True,'stop'),
            ('port',0,1800086400,False,'observe_again'),('port',0,1800086400,False,'combat_not_ready')]
    for sequence,(phase,xp,boundary,ready,expected) in enumerate(stages,1):
        now=(base+timedelta(seconds=sequence)).timestamp()
        if phase=='port':
            frame={'game_version':'15,11,0,13699633','session':'synthetic-daily-ui','sequence':sequence,
                   'utc':(base+timedelta(seconds=sequence)).isoformat(),'battle_started':False,
                   'port_progress':{'lootbox_ui_entity_id':12,'account':{'dbId':123,'isSelfPlayer':True,'realm':'fixture','online':True,'inBattle':False},
                                    'storage':{'lootExp':xp,'boughtToday':0,'inStorage':99,'dropAt':boundary},
                                    'config':{'prices':[2000,12500,37000],'maxBought':3}}}
            observation=decode_daily_progress(frame,schema)
            account_scope=observation['capture_stamp'].account_scope
            intent=decide_port_progress(cycle,observation,{'phase':'port','ship':'Schlieffen','mode':'asymmetric'},sequence,now,ready)
        else:
            intent=cycle.decide({'phase':phase},CaptureStamp('synthetic-daily-ui',str(sequence),now,account_scope),now,ready)
        rows.append({'sequence':sequence,'phase':phase,'xp':xp,'reset_token_input':boundary,'combat_ready_fixture':ready,
                     'intent':asdict(intent),'expected':expected,'passed':intent.operation==expected})
        if intent.operation=='queue':cycle.queue_submitted()
    report={'synthetic_component_values_and_clocks':True,'schema_from_current_local_client':True,'game_inputs_sent':0,
            'live_verified':False,'passed':all(r['passed'] for r in rows),'steps':rows,
            'limitations':['no live port_progress samples have been captured',
                           'scene/ship/mode are fixtures; same-frame live binding still needed',
                           'combat_ready=True only tests coordinator behavior, not actual battle readiness',
                           'no queue button or match transition is executed']}
    (ROOT/'output/structured-daily-cycle-evaluation.json').write_text(json.dumps(report,indent=2))
    print(json.dumps(report,indent=2))


if __name__=='__main__':main()
