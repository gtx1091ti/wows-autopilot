"""Run the actual CombatLoop decision path on saved frames, without any input backend.

Recorded trajectories are not replaced by proposed actions. Two explicit
counterfactual branches fill missing death/point-blank-DD evidence, never edited
back into the original capture.
"""
import copy,hashlib,json,math,sys,time
from datetime import datetime,timezone
from pathlib import Path
from types import SimpleNamespace
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
if hasattr(sys.stdout,'reconfigure'):sys.stdout.reconfigure(encoding='utf-8')
from wows_autopilot.combat_loop import CombatLoop
from wows_autopilot.foundation_replay_bridge import FoundationReplayBridge
from wows_autopilot.world_state import component_rows


CASES=[
 ('single-contact','持续单目标接近与扇面保持','evidence/telemetry/integrated-combat-frames.jsonl',None),
 ('close-battleship','接近副炮战列舰时的距离控制','evidence/telemetry/trials/moving-aim-20261204T064907925535Z/frames.jsonl',None),
 ('moving-multitarget','航行中多目标取舍与调整时机','evidence/telemetry/trials/moving-aim-20261204T112732827431Z/frames.jsonl',None),
 ('three-class','大和／得梅因／岛风的真实出现与消失','evidence/telemetry/trials/moving-aim-20261204T122043193916Z/frames.jsonl',None),
 ('kills-to-transit','近敌连续确认移除后转向远处战场','evidence/telemetry/trials/moving-aim-20261204T111522159844Z/frames.jsonl','kills'),
 ('point-blank-dd','岛风首次出现即在1.8 km的紧急分支','evidence/telemetry/trials/moving-aim-20261204T122043193916Z/frames.jsonl','dd')]


def reposition(frame,ident,x,n,width=36,height=36):
    entities=frame['components']['visible_entities'];e=entities[str(ident)];o=entities[str(frame['own_ship']['uiId'])]['mapPosition']['position']
    ox,oz=o['x']*width,(1-o['y'])*height;d=math.hypot(x-ox,n-oz)
    e['mapPosition']['position']={'x':x/width,'y':1-n/height}
    e['distance']['distanceToShip']=d;e['distance']['distanceToShipBW']=d/.03
    if 'screenPosition' in e:e['screenPosition'].update(behindCamera=True,position={'x':-1.,'y':-1.})


def run_case(key,title,relative,branch):
    source=ROOT/relative;payload=source.read_bytes();frames=[json.loads(x) for x in payload.splitlines() if x]
    frames=[f for f in frames if f.get('battle_started')]
    info=component_rows(frames[0],'battleInfo')[0];arena={'map':info['mapName'],'scenario':info['scenario'],'build':'13699633','width_km':36.,'height_km':36.}
    provider=FoundationReplayBridge(ROOT)
    schema=json.loads((ROOT/'assets/ui/13699633/weapon-ui-schema.json').read_text())
    controller=CombatLoop(json.loads((ROOT/'output/live-motion-profile.json').read_text()),arena,ROOT/'assets/parameters/13699633',
        SimpleNamespace(width=3840,height=2160),lambda x,n:not 0<x<36 or not 0<n<36,
        weapon_coordinator=SimpleNamespace(ui_schema=schema),decision_provider=provider)
    initial=frames[0]['game_clock'];events=[];rows=[];dead=set();last_focus=None;far_id=None;next_kill=35.;kills=0;dd_reported=False;failure=None
    start=time.monotonic()
    try:
        for original in frames:
            frame=copy.deepcopy(original) if branch else original;elapsed=frame['game_clock']-initial
            own=frame['own_ship'];enemies=[s for s in frame['visible_ships'] if s['teamId']!=own['teamId']]
            if branch=='kills':
                if far_id is None:far_id=enemies[-1]['uiId'];events.append({'t':0,'kind':'counterfactual_layout','target':far_id,'description':'一艘敌舰从开头即放置在远处(2,2)km；其他观测保持原记录'})
                if any(s['uiId']==far_id and s.get('alive') for s in enemies):reposition(frame,far_id,2.,2.)
                if elapsed>=next_kill and kills<2:
                    target=last_focus
                    if target is not None and target!=far_id and target not in dead:
                        dead.add(target);events.append({'t':elapsed,'kind':'counterfactual_confirmed_removal','target':target});kills+=1;next_kill=elapsed+20
                for s in enemies:
                    if s['uiId'] in dead:
                        s['alive']=False;s.setdefault('health',{})['health']=0.
                        e=frame['components']['visible_entities'].get(str(s['uiId']),{})
                        e.setdefault('health',{}).update(isAlive=False,value=0.)
                        if 'target' in e:e['target']['flags']=0
            if branch=='dd':
                if dd_reported and not any(s['subtype']=='Destroyer' and s.get('alive') for s in enemies):
                    events.append({'t':elapsed,'kind':'counterfactual_window_end','description':'原记录中岛风不再可见；结束贴脸分支，不把其消失解释为近身隐蔽或击沉'})
                    break
                for s in enemies:
                    if s['subtype']!='Destroyer' or not s.get('alive'):continue
                    e=frame['components']['visible_entities'][str(s['uiId'])];o=frame['components']['visible_entities'][str(own['uiId'])]['mapPosition']['position']
                    old=e['mapPosition']['position'];dx=(old['x']-o['x'])*36;dn=-(old['y']-o['y'])*36;d=math.hypot(dx,dn)
                    reposition(frame,s['uiId'],o['x']*36+dx/d*1.8,(1-o['y'])*36+dn/d*1.8)
                    if not dd_reported:events.append({'t':elapsed,'kind':'counterfactual_distance','target':s['uiId'],'source_distance':d,'new_distance':1.8});dd_reported=True
            decision=controller.prepare(frame,frame['game_clock'],datetime.fromisoformat(frame['utc']).replace(tzinfo=timezone.utc),planning_only=True)
            if decision['state']=='dead':events.append({'t':elapsed,'kind':'observed_own_dead'});break
            f=decision['foundation'];last_focus=decision['focus_id'];proposal=f['proposal']
            main=next(o for o in decision['weapon_preparation']['orders'] if o['weapon']=='main')
            secondary=next(o for o in decision['weapon_preparation']['orders'] if o['weapon']=='secondary')
            assert main['target_id']==last_focus
            assert decision['view_action'] is None and proposal['execute'] is False
            assert not any(o['weapon_release_authorized'] for o in decision['weapon_preparation']['orders'])
            if any(last_focus==int(x) for x in f['confirmed_removed']):raise AssertionError('removed target retained')
            row={'t':elapsed,'game_clock':frame['game_clock'],'sequence':frame['sequence'],'refreshed':f['refreshed'],
                'focus':last_focus,'legacy_focus':f['legacy_focus_id'],'secondary_focus':secondary['target_id'],
                'strategy':proposal['strategy'],'tactical':proposal['tactical'],'suggested_controls':f['suggested_controls'],
                'recorded_controls':{'telegraph':decision['current'].telegraph,'rudder':decision['current'].rudder},
                'own':f['observed_own'],'enemies':f['observed_enemies'],'confirmed_removed':f['confirmed_removed'],
                'diagnostics':proposal['diagnostics'],'integration_vetoes':proposal['integrationVetoes'],
                'main_order':main,'secondary_order':secondary,'recorded_mount_states':f['recorded_mount_states']}
            if not rows or row['focus']!=rows[-1]['focus'] or row['strategy']['goal']!=rows[-1]['strategy']['goal'] or row['tactical']['side']!=rows[-1]['tactical']['side']:
                events.append({'t':elapsed,'kind':'decision_change','target':last_focus,'goal':row['strategy']['goal'],'phase':row['strategy'].get('phase'),'side':row['tactical']['side'],'controls':row['suggested_controls']})
            rows.append(row)
    except Exception as error:failure=str(error)
    finally:provider.close()
    report={'id':key,'title':title,'evidence_kind':'counterfactual_from_recorded_frames' if branch else 'recorded_frames',
        'source':relative,'source_sha256':hashlib.sha256(payload).hexdigest(),'rows':rows,'events':events,'failure':failure,
        'foundation_calls':provider.calls,'bank_audit':provider.bank_audit,'initial_sector':provider.initial_sector,
        'source_frames':len(frames),'processed_frames':len(rows),'elapsed_seconds':time.monotonic()-start,
        'client_inputs':0,'native_input_backend_created':False,
        'limits':['Open-loop replay: future own/enemy poses are historical, not consequences of proposed actions.',
            'Gun yaw/world-frame and UI-index/hardpoint binding is an offline interpretation; not live-verified.',
            'Reload duration and enemy effective loadout envelopes are explicit model assumptions.',
            'Counterfactual death/distance interventions are not historical events or successful kills.']}
    path=ROOT/'output/foundation-replay';path.mkdir(exist_ok=True)
    (path/(key+'.json')).write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps({k:v for k,v in report.items() if k not in ('rows','limits','source_sha256')},ensure_ascii=False),flush=True)
    return report


def main():
    selected=sys.argv[1:];reports=[run_case(*case) for case in CASES if not selected or case[0] in selected]
    summary=[{k:r[k] for k in ('id','title','evidence_kind','source','source_sha256','processed_frames','failure','foundation_calls','bank_audit','events')} for r in reports]
    (ROOT/'output/foundation-replay-summary.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding='utf-8')
    if any(r['failure'] for r in reports):raise SystemExit(1)


if __name__=='__main__':main()
