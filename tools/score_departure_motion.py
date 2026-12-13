"""Retrospective paired comparison before the first independent projection.

Early predictions are built from current/past observations, including map crop and
stationary anchor only. The later calibration supplies independent scoring truth.
Greece lacks that proof, so its high-rate movement is checked relative to spawn.
"""
from datetime import datetime,timezone
from collections import Counter
from pathlib import Path
import argparse,json,math,sys
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from tools.compare_navigation_anchors import paired,summarize
from tools.audit_vm_native import projection
from wows_autopilot.world_state import WorldBuilder,own_navigation_position
from wows_autopilot.motion_runtime import load_shared_motion
from wows_autopilot.motion_observer import MotionObserver
from wows_autopilot.static_map_dimensions import load_default_static_maps


def truth(source,folder):
    log=folder/'director-training.jsonl'
    if log.exists():
        for l in log.open('rb'):
            if b'"map_projection_calibration_verified"' in l:
                p=json.loads(l)['calibration']
                if not p['verified'] or p['capture_id']!=folder.name:raise ValueError('unexpected binding')
                return p['world_source_frame'],(p['width_km'],p['height_km'],p['origin_native_km']['x'],
                    p['origin_native_km']['z']),p['native_unit_km'],'later_verified_projection'
    if source.name=='Atlantic-full.jsonl':
        with source.open('rb') as f:first=json.loads(f.readline())
        unit=first['world_units']['native_unit_meters']/1000
        packet=source.with_name('Atlantic-projection.jsonl')
        with packet.open('rb') as f:
            end=next(json.loads(l)['source_frame'] for l in f if b'"map_projection"' in l)
        return end,projection(packet,first['probe_sampling']['capture_limits']['id'],unit),unit,'later_projection_journal'
    if source.name!='Greece-full.jsonl':raise ValueError('no scoring proof '+str(source))
    return math.inf,None,None,'displacement_relative_to_spawn_only'


def evaluate(source,model):
    folder=source.parent
    end,ref,scale,basis=truth(source,folder)
    builder=WorldBuilder(static_maps=load_default_static_maps())
    observer=None;records=[];counts=Counter();first=None;anchor=None;moving=[]
    with source.open('rb') as fp:
        for l in fp:
            f=json.loads(l);seq=f['sequence']
            if seq>=end:break
            now=datetime.fromisoformat(f['utc']).replace(tzinfo=timezone.utc)
            world=builder.build(f,now)
            own=next((s for s in world.ships if s.own),None)
            if not own or not own.alive or not own.map_xy or not own.native_xz or not world.native_unit_km:continue
            if own.parameter_id!=model.identity['ship_parameter_id']:raise ValueError('wrong ship')
            if world.map_calibration.get('method')!='static_map_current_frame_dimensions':continue
            width,height=world.map_width_km,world.map_height_km
            marker=(width*own.map_xy[0],(1-own.map_xy[1])*height)
            if observer is None:
                observer=MotionObserver(model.parameters,width,height,allow_moving_start=True,dynamics=model)
                first=seq
                if ref is None:
                    if abs(world.speed_knots)>.05:raise ValueError('relative origin requires a stationary start')
                    scale=world.native_unit_km
                    ref=[width,height,own.native_xz[0]*scale+width/2-marker[0],own.native_xz[1]*scale+height/2-marker[1]]
                if abs(ref[0]-width)>.01 or abs(ref[1]-height)>.01:raise ValueError('dimension mismatch')
            state,c=observer.update(world)
            label=own_navigation_position(world,own,width,height)[2]
            counts[label]+=1
            if label=='native_settled' and anchor is None:anchor=seq
            pos=f['own_ship']['position']
            point=(pos['x']*scale-ref[2]+ref[0]/2,pos['z']*scale-ref[3]+ref[1]/2)
            if label=='native_settled' and math.dist((state.x,state.north),point)>.003:
                raise ValueError('settled origin failed external check')
            if abs(world.speed_knots)>.05:moving.append(seq)
            records.append((world.game_clock,seq,state,c,point,marker))
    if not records or not moving:raise ValueError('no moving start '+str(source))
    rows=[v for v in paired(records,model) if v['seq']>=moving[0]]
    return dict(capture=f['probe_sampling']['capture_limits']['id'],map=world.map_name,basis=basis,
                first=first,anchor=anchor,moving=moving[0],sources=counts,summary=summarize(rows)),rows


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('files',nargs='+',type=Path)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    model,_=load_shared_motion(ROOT,candidate_path='output/controlled-motion-candidate-v9.json')
    all_rows=[];vm_rows=[];details=[];seen=set()
    for file in args.files:
        data,rows=evaluate(file,model)
        if data['capture'] in seen:raise ValueError('duplicate capture')
        seen.add(data['capture']);details.append(data)
        if data['basis']=='later_verified_projection':all_rows.extend(rows)
        if '20261210T' not in data['capture']:vm_rows.extend(rows)
        print(data['map'],data['anchor'],data['moving'],len(rows))
    args.output.write_text(json.dumps(dict(model=model.identity,cases=details,verified=summarize(all_rows),
        vm=summarize(vm_rows),scope='Retrospective, overlapping windows. Commands applied at first observation. VM subset includes relative-only Greece, including manual input.'),indent=2))

