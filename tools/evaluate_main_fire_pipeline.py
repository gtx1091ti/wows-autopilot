"""Replay archived telemetry through world -> weapon orders -> main preparation.

Replay time is explicitly historical. No live snapshot, game process, input
backend or probe maintenance is accessed. No missing fire data is synthesized.
"""
import hashlib,json,sys,time
from collections import Counter
from datetime import datetime,timezone
from math import hypot
from pathlib import Path
from statistics import median
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from wows_autopilot.aim_feedback import FeedbackConfig
from wows_autopilot.weapon_coordinator import WeaponCoordinator
from wows_autopilot.weapon_orders import Target,Opportunity
from wows_autopilot.world_state import WorldBuilder


def main():
    source=ROOT/'evidence/telemetry/integrated-combat-frames.jsonl'
    schema=json.loads((ROOT/'assets/ui/13699633/weapon-ui-schema.json').read_text())
    builder=WorldBuilder();coordinator=WeaponCoordinator(FeedbackConfig(10,2,1,.5,.2),schema)
    missing=Counter();states=Counter();world_errors=Counter();target_counts=Counter()
    frame_count=0;prepared=0;elapsed_ms=[];examples=[];times=[];contexts=set();excluded_targets=0;ui_states=Counter();ui_ready=Counter()
    digest=hashlib.sha256()
    with source.open('rb') as stream:
        for line in stream:
            digest.update(line);f=json.loads(line);frame_count+=1
            replay_utc=datetime.fromisoformat(f['utc']).replace(tzinfo=timezone.utc)
            begin=time.perf_counter()
            try:world=builder.build(f,replay_utc)
            except ValueError as error:world_errors[str(error)]+=1;continue
            context=world.source_session+'/'+str(world.battle_serial);contexts.add(context)
            own=next((s for s in world.ships if s.own),None)
            targets=[]
            for s in world.ships:
                if own is None or s.own or s.team_id==own.team_id or not s.alive:continue
                distance=s.distance_km
                if distance is None and s.metric_xz_km and own.metric_xz_km:
                    distance=hypot(*(a-b for a,b in zip(s.metric_xz_km,own.metric_xz_km)))
                if distance is None or s.hp is None or not s.max_hp:
                    excluded_targets+=1;continue
                targets.append(Target(s.entity_id,s.kind,distance,s.hp/s.max_hp))
            target_counts.update(t.kind for t in targets)
            ammo=(f.get('own_ship') or {}).get('fire_control',{}).get('selected_ammo_ids',{}).get('main')
            # Preparation inventory only: no fabricated readiness, damage,
            # range modifiers, lock decoder or ballistic solution identity.
            opportunities=[Opportunity('main',t.id,world.sequence,context,world.game_clock+1,
                                       world.game_clock,'archived visible-target preparation inventory',ammo_id=ammo)
                           for t in targets]
            result=coordinator.prepare(world,f,targets,opportunities)
            observed=result['observed_main_ui'];ui_states[observed['state']]+=1
            ui_ready[len(observed.get('ready_ui_gun_ids',[]))]+=1
            prep=result['main_preparation'];prepared+=1;states[prep['state']]+=1
            missing.update(prep.get('missing',[]));elapsed_ms.append((time.perf_counter()-begin)*1000)
            for row in f.get('components',{}).get('global',{}).get('aimAssist',[]):
                value=row.get('data',{}).get('collisionTime')
                if isinstance(value,(int,float)) and not isinstance(value,bool) and value>0:times.append(value)
            assert not result['input_sent'] and not result['weapon_release_authorized']
            if len(examples)<3:examples.append({'sequence':world.sequence,'game_clock':world.game_clock,**result})
    report={'historical_replay_only':True,'source':str(source),'source_sha256':digest.hexdigest(),
            'frames_read':frame_count,'world_errors':dict(world_errors),'prepared_frames':prepared,
            'contexts':sorted(contexts),'target_kind_observations':dict(target_counts),
            'excluded_target_observations_missing_range_or_health':excluded_targets,
            'preparation_states':dict(states),'missing_field_frame_counts':dict(missing),
            'positive_flight_time_observations':len(times),
            'ui_observation_states':dict(ui_states),'ui_ready_gun_count_frames':dict(ui_ready),
            'observed_flight_time_range_s':[min(times),max(times)] if times else None,
            'offline_pipeline_time_ms':{'median':median(elapsed_ms) if elapsed_ms else None,
                                        'p95':sorted(elapsed_ms)[int(.95*(len(elapsed_ms)-1))] if elapsed_ms else None},
            'game_inputs_sent':0,'live_fire_verified':False,'examples':examples,
            'limitations':['archived query time/distance alone cannot locate predicted impact',
                           'no validated same-frame main-lock decoder or selected ammo in this archive',
                           'preparation inventory does not evaluate actual damage or firing readiness',
                           'offline timings exclude game API, probe serialization, disk IO and camera actuation']}
    (ROOT/'output/main-fire-pipeline-replay.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
    print(json.dumps({k:v for k,v in report.items() if k not in ('examples','source','contexts')},indent=2))


if __name__=='__main__':main()
