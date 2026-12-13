"""Global target-ID schedule -> acquisition -> calibrated body placement -> return."""
import argparse,json,subprocess,sys,time
from math import atan2,pi
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from wows_autopilot.world_state import WorldBuilder,component_rows
from wows_autopilot.coarse_aim_points import PARTS
from tools.run_moving_aim_lab import read,SOURCE


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--run-prefix',default='multi-target');parser.add_argument('--fire-moving',action='store_true')
    parser.add_argument('--fire-aim-parts',nargs='+',choices=PARTS,default=['upper_belt']);parser.add_argument('--fire-armor-select',action='store_true');args=parser.parse_args();prefix=args.run_prefix
    if len(args.fire_aim_parts)>2:raise ValueError('at most two shot references required')
    if not prefix or any(c not in 'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_' for c in prefix):raise ValueError('safe prefix required')
    plan=read(ROOT/'output/fire-control-live-trial-plan.json');capture=plan['capture_id'];folder=ROOT/'evidence/telemetry/trials'/capture
    if (not plan.get('multi_target_validation_authorized') or not plan.get('projection_camera_validation_authorized') or
        not plan.get('camera_inputs_authorized') or plan.get('manual_restart_pending') or bool(plan.get('firing_allowed'))!=args.fire_moving or
        (args.fire_moving and not plan.get('structured_fire_validation_authorized'))):
        raise ValueError('current selected multi-target trial authorization required')
    if (folder/(prefix+'-summary.json')).exists():raise ValueError('trial prefix used')
    types={read(ROOT/'assets/parameters/13699633'/f'{name}.json')['parameter_id']:name for name in ('PGSB210_Schlieffen','PJSB018_Yamato_1944')}
    outcomes=[];selected=[];context=None;failure=None
    try:
        start=time.monotonic();builder=WorldBuilder();last=None
        while time.monotonic()-start<300:
            if (SOURCE/'pause.json').exists():raise ValueError('capture stopped')
            frame=read(SOURCE/'snapshot.json')
            if not frame or (frame.get('probe_sampling',{}).get('capture_limits') or {}).get('id')!=capture:time.sleep(.05);continue
            key=(frame['session'],frame['battle_serial'],frame['sequence'])
            if key==last:time.sleep(.05);continue
            world=builder.build(frame);last=key;own=next(s for s in world.ships if s.own)
            if component_rows(frame,'battleInfo')[0].get('battleType')!='TrainingBattle':raise ValueError('training required')
            enemies=[s for s in world.ships if s.alive and s.team_id!=own.team_id and s.parameter_id in types and s.metric_xz_km]
            if len(enemies)!=3:continue
            yamatos=[s for s in enemies if types[s.parameter_id]=='PJSB018_Yamato_1944'];germans=[s for s in enemies if types[s.parameter_id]=='PGSB210_Schlieffen']
            if len(yamatos)!=1 or len(germans)!=2:raise ValueError('requires one Yamato and two Schlieffens')
            def bearing(s):return atan2(s.metric_xz_km[0]-own.metric_xz_km[0],s.metric_xz_km[1]-own.metric_xz_km[1])
            other=yamatos[0];first=max(germans,key=lambda s:abs((bearing(s)-bearing(other)+pi)%(2*pi)-pi))
            selected=[{'target_id':s.entity_id,'ship':types[s.parameter_id],'initial_bearing_radians':bearing(s),'distance_km':s.distance_km} for s in ((first,other) if args.fire_moving else (first,other,first))]
            context=key[:2];break
        if not selected:raise ValueError('three visible targets not observed within wait bound')
        print(json.dumps({'capture_id':capture,'global_target_schedule':selected}),flush=True)
        for index,selection in enumerate(selected):
            current=read(SOURCE/'snapshot.json') or {}
            if (current.get('session'),current.get('battle_serial'))!=context:raise ValueError('battle changed before handoff')
            identity=str(selection['target_id']);name=f'{prefix}-{index+1}'
            # A fresh executor and target-bound projection exchange discard all
            # previous-target trajectories, frozen leads and fitted histories.
            common=['--target-ui-id',identity,'--target-ship',selection['ship']]
            command=[sys.executable,str(ROOT/'tools/run_moving_aim_lab.py'),'--execute','--allow-stationary',
                '--hold-seconds','0','--preaim-refresh','.8','--parts','upper_belt','--seconds','35','--run-name',name+'-acquire',*common]
            result=subprocess.run(command,cwd=ROOT,capture_output=True,text=True)
            if result.returncode:raise ValueError('acquisition failed: '+result.stderr[-400:])
            acquired=read(folder/(name+'-acquire-summary.json'))
            if not acquired or acquired.get('failure') or not acquired.get('finished_all_parts') or acquired.get('target_id')!=selection['target_id']:
                raise ValueError('target acquisition incomplete: '+str(acquired.get('failure') if acquired else None))
            if args.fire_moving and index==1:
                command=[sys.executable,str(ROOT/'tools/run_structured_fire_lab.py'),'--seconds','90','--shots','2',
                    '--minimum-shot-gap','30','--run-name',name+'-fire',*common,'--aim-part-sequence',*args.fire_aim_parts]
                if args.fire_armor_select:command+=['--armor-select']
                result=subprocess.run(command,cwd=ROOT,capture_output=True,text=True)
                if result.returncode:raise ValueError('fire experiment failed: '+result.stderr[-400:])
                fired=read(folder/(name+'-fire-summary.json'))
                outcomes.append({'index':index+1,**selection,'acquisition':acquired,'fire':fired})
                if not fired or fired.get('failure') or not fired.get('all_requested_shots_observed') or fired.get('target_id')!=selection['target_id']:
                    raise ValueError('moving fire incomplete: '+str(fired.get('failure') if fired else None))
                print(result.stdout.strip(),flush=True);continue
            command=[sys.executable,str(ROOT/'tools/run_projection_reference_lab.py'),'--aim-parts','--seconds','40','--run-name',name+'-parts',*common]
            if index==2 or args.fire_moving:command+=['--parts','upper_belt']
            result=subprocess.run(command,cwd=ROOT,capture_output=True,text=True)
            if result.returncode:raise ValueError('part execution failed: '+result.stderr[-400:])
            parts=read(folder/(name+'-parts-summary.json'))
            if not parts or parts.get('failure') or not parts.get('finished_all_parts') or parts.get('target_id')!=selection['target_id']:
                raise ValueError('target part placement incomplete: '+str(parts.get('failure') if parts else None))
            outcome={'index':index+1,**selection,'acquisition':acquired,'placement':parts};outcomes.append(outcome)
            print(json.dumps({'completed_target':selection['target_id'],'ship':selection['ship'],'parts':len(parts['parts'])}),flush=True)
    except Exception as error:failure=str(error)
    finally:
        (SOURCE/'pause.json').write_text(json.dumps({'state':'paused','reason':'multi_target_projection_finished','resume_requires_user_confirmation':True}))
    report={'capture_id':capture,'failure':failure,'selected':selected,'outcomes':outcomes,
        'complete_target_round_trip':len(outcomes)==3 and not args.fire_moving,
        'complete_switch_and_fire':args.fire_moving and failure is None and len(outcomes)==2,
        'firing_requested':args.fire_moving,'navigation_inputs':0,'exact_armor_region_hits_verified':False}
    (folder/(prefix+'-summary.json')).write_text(json.dumps(report,indent=2));print(json.dumps({'failure':failure,'completed_stages':len(outcomes)}),flush=True)


if __name__=='__main__':main()
