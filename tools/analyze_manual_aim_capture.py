"""Compare human-operated aiming telemetry without inferring unlogged mouse inputs."""
import argparse,json,sys,hashlib
from pathlib import Path
from datetime import datetime,timezone
from math import hypot
from collections import Counter
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from wows_autopilot.world_state import WorldBuilder,component_rows,vector
from wows_autopilot.weapon_ui import decode_main_ui
from wows_autopilot.ranging_validation import assess_ranging


def analyze(frames,schema):
    builder=WorldBuilder();rows=[];transitions=[];previous=None
    for frame in frames:
        try:world=builder.build(frame,datetime.fromisoformat(frame['utc']).replace(tzinfo=timezone.utc))
        except ValueError as error:raise ValueError('invalid recorded frame '+str(frame.get('sequence'))+': '+str(error))
        ui=decode_main_ui(frame,schema);locks=ui.get('main_lock_candidate_ids',[])
        aim=component_rows(frame,'aimAssist');camera=component_rows(frame,'camera')
        aim=aim[0] if len(aim)==1 else {};camera=camera[0] if len(camera)==1 else {}
        hoop=(frame.get('own_ship') or {}).get('fire_control',{}).get('hoop',{})
        check=assess_ranging(frame);hit=vector(hoop.get('hitPos'),('x','z'));gun=vector(hoop.get('gunPos'),('x','z'))
        row={'sequence':world.sequence,'game_clock':world.game_clock,'utc':frame['utc'],
             'lock_candidate_ids':locks,'binocular':camera.get('isBinocular'),
             'camera_yaw_radians':camera.get('yaw'),'camera_animating':camera.get('isAnimating'),
             'own_speed_knots':world.speed_knots,'ui_distance_km':aim.get('distance'),
             'ui_flight_seconds':aim.get('collisionTime'),'api_range_km':check.get('geometric_range_km'),
             'range_disagreement_m':check.get('range_disagreement_m'),'ranging_state':check['state'],
             'api_gun_direction':hoop.get('gunDir'),'api_hit_position':hoop.get('hitPos'),
             'api_gun_position':hoop.get('gunPos'),'api_pitch':hoop.get('pitch'),
             'map_width_km':world.map_width_km,'targets':[]}
        if hit and gun and world.native_unit_km:
            hit=tuple(v*world.native_unit_km for v in hit);gun=tuple(v*world.native_unit_km for v in gun)
            for target in world.ships:
                if target.own or target.metric_xz_km is None:continue
                dx=target.metric_xz_km[0]-gun[0];dz=target.metric_xz_km[1]-gun[1];distance=hypot(dx,dz)
                if distance<=0:continue
                ex=hit[0]-target.metric_xz_km[0];ez=hit[1]-target.metric_xz_km[1]
                row['targets'].append({'id':target.entity_id,'api_distance_km':target.distance_km,
                    'reconstructed_position_km':target.metric_xz_km,'hp':target.hp,
                    'hit_center_error_m':hypot(ex,ez)*1000,
                    'hit_beyond_target_m':(ex*dx+ez*dz)/distance*1000,
                    'hit_right_of_target_m':(ex*dz-ez*dx)/distance*1000})
        if previous and previous['lock_candidate_ids']!=locks:
            transitions.append({'before_sequence':previous['sequence'],'after_sequence':world.sequence,
                                'before_ids':previous['lock_candidate_ids'],'after_ids':locks,
                                'input_cause':'unlogged human input or automatic client behavior; not inferred'})
        rows.append(row);previous=row
    runs=[];current=[]
    def finish():
        if current:runs.append({'first_sequence':current[0]['sequence'],'last_sequence':current[-1]['sequence'],
            'samples':len(current),'observed_duration_seconds':current[-1]['game_clock']-current[0]['game_clock'],
            'max_disagreement_m':max(r['range_disagreement_m'] for r in current)})
    for row in rows:
        if row['ranging_state']=='ranging_sources_disagree':
            if current and row['game_clock']-current[-1]['game_clock']>2:finish();current=[]
            current.append(row)
        else:finish();current=[]
    finish()
    return {'records':len(rows),'ranging_states':dict(Counter(r['ranging_state'] for r in rows)),
        'observed_lock_transitions':transitions,'disagreement_runs':runs,'rows':rows,
        'interpretation':'Observations only. Persistent disagreement does not identify which field is wrong or prove aim-assistance behavior.',
        'operator_aim_positions':'Not labeled from telemetry alone; requires user report or contemporaneous visual observation.',
        'world_position_note':'Target centers reconstructed from observed minimap positions and distance-calibrated scale; not per-pixel ship surface locations.',
        'game_inputs_sent':0}


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--frames',type=Path,required=True);parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args();payload=args.frames.read_bytes();frames=[json.loads(line) for line in payload.splitlines() if line.strip()]
    result=analyze(frames,json.loads((ROOT/'assets/ui/13699633/weapon-ui-schema.json').read_text()))
    result.update(source_jsonl=str(args.frames.resolve()),source_sha256=hashlib.sha256(payload).hexdigest())
    args.output.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps({k:v for k,v in result.items() if k!='rows'},ensure_ascii=True))

if __name__=='__main__':main()
