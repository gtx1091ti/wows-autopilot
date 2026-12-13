"""Cross-hull rudder transfer audit using recorded own-vehicle packets in completed replays."""
import argparse
import hashlib
import json
import math
import struct
from bisect import bisect_right
from collections import defaultdict
from pathlib import Path
import sys
import numpy as np

from audit_replay_motion import ROOT,packets,read_archive
sys.path.insert(0,str(ROOT))
from wows_autopilot.gameparams import decode_parameters,plain
from wows_autopilot.ship_components import unique_component
from wows_autopilot.ship_motion_inputs import ShipMotionInputs
from wows_autopilot.propulsion import PropulsionState,advance
from dataclasses import replace
from replay_own_motion_loadout import equipment_prefix,motion_modifiers


def inferred_speed_program(start,horizon,speeds,stamps,p):
    # Search throttle and spool hypotheses against past measured speed only. Do not interpret engine level as telegraph.
    knots=lambda t:speeds[bisect_right(stamps,t)-1][1]/.0026854
    if start-2<stamps[0]:return None
    initial=knots(start-2)
    measured=[knots(start-2+(i+1)*.5) for i in range(4)]
    hypotheses=[]
    for gear in (-1,0,1,2,3,4):
        equilibrium=gear*p.max_forward/4 if gear>=0 else -p.max_reverse
        for power in (-p.power_reverse,0.,p.power_forward*.5,p.power_forward):
            state=PropulsionState(initial,power,gear)
            error=0.
            for value in measured:
                state,_=advance(state,gear,p,.5)
                error+=(state.speed-value)**2
            hypotheses.append((math.sqrt(error/len(measured)),abs(equilibrium-measured[-1]),state,gear))
    hypotheses.sort(key=lambda h:h[:2])
    error,_,state,gear=hypotheses[0]
    state=replace(state,speed=measured[-1])
    path=[]
    for _ in range(round(horizon/.1)):
        state,travel=advance(state,gear,p,.1)
        path.append(travel/.1)
    constant=[measured[-1]*.0026854]*len(path)
    constant_error=math.sqrt(sum((v-initial)**2 for v in measured)/len(measured))
    quantum=1/5.22
    gears={h[3] for h in hypotheses if h[0]<=error+quantum}
    qualified=constant_error>error+quantum and len(gears)==1 and measured[-1]<=p.max_forward+quantum
    return {'inferred_propulsion':path,'identified_propulsion':path if qualified else constant},qualified


def level_hypothesis(knots,direction,level,p,horizon):
    """Unfitted hypothesis: recorded engine level approximates a fraction of sourced thrust."""
    if direction not in (-1,0,1) or not 0<=level<=10:return None
    thrust=level/10*(p.power_forward if direction>=0 else p.power_reverse)*direction
    result=[]
    for _ in range(round(horizon/.1)):
        drag=(p.power_forward*(knots/p.max_forward)**2 if knots>=0 else -p.power_reverse*(knots/p.max_reverse)**2)
        power=thrust
        if 0<=knots<p.boost_limit_forward and power>0:power*=p.boost_forward
        elif -p.boost_limit_reverse<knots<=0 and power<0:power*=p.boost_reverse
        next_knots=knots+.1*(power-drag)
        result.append(.5*(knots+next_knots)*.0026854)
        knots=next_knots
    return result


def rollout(course,speed,omega,radius,rate,maximum,start,horizon,commands,stamps,mode,speeds,speed_stamps,program=None):
    step=.1
    idx=bisect_right(stamps,start)-1
    if mode in ('held_command_and_observed_speed','trend_and_observed_speed','inferred_propulsion','identified_propulsion','engine_level_thrust',
                'held_command_realized_speed','realized_command_observed_speed','realized_command_and_speed'):
        speed=speeds[bisect_right(speed_stamps,start)-1][1]
    rudder=max(-1.,min(1.,omega*radius/speed)) if speed>0 else 0.
    dx=dn=0.
    for i in range(round(horizon/step)):
        if mode in ('realized_command','realized_command_observed_speed','realized_command_and_speed'):
            idx=bisect_right(stamps,start+i*step)-1
        if mode in ('held_command_realized_speed','realized_command_and_speed'):
            speed=speeds[bisect_right(speed_stamps,start+i*step)-1][1]
        if mode in ('inferred_propulsion','identified_propulsion','engine_level_thrust'):
            speed=program[mode][i]
        if mode in ('trend','trend_and_observed_speed'):
            yaw_rate=omega
        else:
            target=max(-1.,min(1.,commands[idx][1]/maximum))
            after=rudder+max(-rate*step,min(rate*step,target-rudder))
            yaw_rate=speed/radius*(rudder+after)*.5
            rudder=after
        mid=course+yaw_rate*step*.5
        dx+=speed*step*math.sin(mid);dn+=speed*step*math.cos(mid)
        course+=yaw_rate*step
    return dx,dn


def audit(path,params,index,schema,*,use_equipment):
    headers,_,stream,digest=read_archive(path)
    h=headers[0]
    if h['clientVersionFromExe'].split(',')[-1]!='13699633':raise ValueError('unsupported replay build')
    own,=[v['shipId'] for v in h['vehicles'] if v['relation']==0]
    raw=plain(params[index[own]])
    ids={struct.unpack('<I',data)[0] for kind,t,data in packets(stream) if kind==32 and len(data)==4}
    entity,=ids
    configs=[cfg for kind,t,data in packets(stream) if kind==5 and (cfg:=equipment_prefix(data,entity,own,index))]
    if use_equipment and (not configs or any(c!=configs[0] for c in configs)):raise ValueError('unbound or changing own equipment')
    mods=motion_modifiers(configs[0],params,index) if use_equipment else {}
    inputs=ShipMotionInputs.from_components(unique_component(raw,'hull'),unique_component(raw,'engine'),mods)
    boosted=[]
    for slot in raw.get('ShipAbilities',{}).values():
        for name,variant in slot.get('abils',[]):
            ability=plain(params[name]).get(variant,{})
            if ability.get('consumableType')=='speedBoosters':
                boosted.append(ShipMotionInputs.from_components(unique_component(raw,'hull'),unique_component(raw,'engine'),mods,
                              active_boost_logic=ability['logic']).propulsion)
    rudder_id,=[int(k) for k,v in schema.items() if v==['ruddersAngle','FLOAT32']]
    speed_id,=[int(k) for k,v in schema.items() if v==['serverSpeedRaw','UINT16']]
    boost_id,=[int(k) for k,v in schema.items() if v==['isOnForsage','BOOL']]
    direction_id,=[int(k) for k,v in schema.items() if v==['engineDir','INT8']]
    level_id,=[int(k) for k,v in schema.items() if v==['enginePower','UINT8']]
    pose={};commands=[];speeds=[];boost=[];directions=[];levels=[]
    for kind,t,data in packets(stream):
        if kind==44 and len(data)==32:
            uid,parent,x,_,z,yaw,_,_=struct.unpack('<II6f',data)
            if uid==entity and parent==0:pose[t]=(.03*x,.03*z,yaw)
        elif kind==7 and len(data)==16:
            uid,prop,length,angle=struct.unpack('<IIIf',data)
            if uid==entity and prop==rudder_id and length==4 and math.isfinite(angle):commands.append((t,angle))
        elif kind==7 and len(data) in (13,14):
            uid,prop,length=struct.unpack_from('<III',data)
            if uid==entity and prop==speed_id and length==2 and len(data)==14:
                speeds.append((t,struct.unpack_from('<H',data,12)[0]/5.22*.0026854))
            if uid==entity and prop==boost_id and length==1 and len(data)==13:
                boost.append((t,bool(data[12])))
            if uid==entity and length==1 and len(data)==13:
                if prop==direction_id:directions.append((t,struct.unpack_from('<b',data,12)[0]))
                if prop==level_id:levels.append((t,data[12]))
    if not commands:raise ValueError('no bound rudder command events')
    commands.sort()
    times=np.array(sorted(pose));xy=np.array([pose[t][:2] for t in times]);yaw=np.unwrap([pose[t][2] for t in times])
    stamps=[t for t,_ in commands];speeds.sort();speed_stamps=[t for t,_ in speeds]
    boost.sort();boost_stamps=[t for t,_ in boost]
    directions.sort();levels.sort()
    ds=[t for t,_ in directions];ls=[t for t,_ in levels]
    speed_errors=[];coverage=defaultdict(int)
    metrics=defaultdict(list)
    for horizon in (5,15):
        last=-math.inf
        for i,t in enumerate(times):
            if t-last<2 or t<stamps[0]:continue
            j=times.searchsorted(t-2.15);k=times.searchsorted(t+horizon)
            if k>=len(times) or t-times[j]<1.5 or max(np.diff(times[j:k+1]))>.45:continue
            elapsed=t-times[j];v=(xy[i]-xy[j])/elapsed;speed=float(np.linalg.norm(v))
            if speed<.013 or v[0]*math.sin(yaw[i])+v[1]*math.cos(yaw[i])<=0:continue
            si=bisect_right(speed_stamps,t)-1
            if si<0:continue
            last=t
            if horizon==5:speed_errors.append((speeds[si][1]-speed)/.0026854)
            bi=bisect_right(boost_stamps,t)-1
            boost_state=str(boost[bi][1]) if bi>=0 else 'unknown'
            coverage[f'{horizon}s/boost_{boost_state}']+=1
            parameters=boosted[0] if boost_state=='True' and len(boosted)==1 else inputs.propulsion
            fitted=inferred_speed_program(t,horizon,speeds,speed_stamps,parameters)
            if fitted is None:continue
            program,qualified=fitted
            di=bisect_right(ds,t)-1;li=bisect_right(ls,t)-1
            if di>=0 and li>=0:
                estimated=level_hypothesis(speeds[si][1]/.0026854,directions[di][1],levels[li][1],parameters,horizon)
                if estimated is not None:program['engine_level_thrust']=estimated
            coverage[f'{horizon}s/identified_{qualified}']+=1
            first_command=bisect_right(stamps,t)-1
            end_commands=bisect_right(stamps,t+horizon)
            changed=any(abs(a-commands[first_command][1])>1e-4 for _,a in commands[first_command+1:end_commands])
            later_speed=speeds[si:bisect_right(speed_stamps,t+horizon)]
            steady_speed=all(abs(v-speeds[si][1])<=2*.0026854 for _,v in later_speed)
            omega=(yaw[i]-yaw[j])/elapsed
            course=math.atan2(*v)+omega*elapsed/2
            actual=np.array([np.interp(t+horizon,times,xy[:,axis]) for axis in (0,1)])-xy[i]
            for mode in ('trend','trend_and_observed_speed','held_command','held_command_and_observed_speed','inferred_propulsion','identified_propulsion','engine_level_thrust',
                         'realized_command','held_command_realized_speed','realized_command_observed_speed','realized_command_and_speed'):
                if mode=='engine_level_thrust' and mode not in program:continue
                predicted=rollout(course,speed,omega,inputs.turning_radius_km,inputs.actuator['rudder_rate_per_second'],
                                 math.radians(inputs.actuator['max_rudder_angle_deg']),t,horizon,commands,stamps,mode,speeds,speed_stamps,program)
                err=1000*math.dist(predicted,actual)
                metrics[horizon,mode].append(err)
                if 'engine_level_thrust' in program:
                    metrics[horizon,mode+'/engine_fields_known'].append(err)
                metrics[horizon,mode+('/later_rudder_change' if changed else '/rudder_held')].append(err)
                if not changed:
                    metrics[horizon,mode+('/rudder_held_speed_steady' if steady_speed else '/rudder_held_speed_changed')].append(err)
    return dict(replay=path.name,sha256=digest,ship=raw['name'] if 'name' in raw else index[own],
                parameter_id=own,own_vehicle_id=entity,pose_samples=len(times),rudder_updates=len(commands),
                hull_radius_km=inputs.turning_radius_km,center_to_full_s=inputs.actuator['center_to_full_seconds'],
                equipment=configs[0] if configs else None,applied_motion_modifiers=mods,
                max_forward_kn=inputs.propulsion.max_forward,forward_spool_s=inputs.propulsion.spool_forward,
                boost_coverage=dict(coverage),raw_speed_updates=len(speeds),
                raw_speed_minus_preceding_position_speed_median_kn=float(np.median(speed_errors)) if speed_errors else None),metrics


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('replays',nargs='+',type=Path)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--use-equipment',action='store_true')
    args=parser.parse_args()
    payload=(ROOT/'assets/parameters/13699633/GameParams.pickle').read_bytes()
    params=decode_parameters(payload);index={getattr(v,'id',None):k for k,v in params.items()}
    schema=json.loads((ROOT/'sandbox/references/motion-research/schema-audit/field-index.json').read_bytes())
    records=[];combined=defaultdict(list)
    for replay in args.replays:
        record,metrics=audit(replay,params,index,schema,use_equipment=args.use_equipment)
        paired={}
        for horizon in (5,15):
            baseline=np.asarray(metrics[horizon,'held_command_and_observed_speed'])
            for mode in ('held_command_realized_speed','realized_command_observed_speed','realized_command_and_speed'):
                errors=np.asarray(metrics[horizon,mode])
                if errors.shape!=baseline.shape:raise ValueError('unmatched diagnostic windows')
                if baseline.size:
                    improvement=baseline-errors
                    paired[f'{horizon}s/{mode}']=dict(n=int(baseline.size),
                        improved_windows=int(np.count_nonzero(improvement>1e-6)),
                        median_error_reduction_m=float(np.median(improvement)))
        record['paired_diagnostics']=paired
        records.append(record)
        for (horizon,mode),errors in metrics.items():combined[record['parameter_id'],horizon,mode].extend(errors)
    summary={f'{pid}/{horizon}s/{mode}':dict(n=len(errors),p50_m=float(np.median(errors)),p95_m=float(np.percentile(errors,95)))
             for (pid,horizon,mode),errors in combined.items()}
    args.output.write_text(json.dumps(dict(source_sha256=hashlib.sha256(payload).hexdigest(),use_equipment=args.use_equipment,records=records,summary=summary,
        scope='Recorded equipment is applied only with --use-equipment. Commander skill effects are unresolved. Held-command models are causal. Realized controls/speed use later events for diagnosis only. Level-to-thrust mapping is an experimental hypothesis. Raw speed magnitude uses the build-specific /5.22 conversion.'),indent=2),encoding='utf8')
    print(summary)
