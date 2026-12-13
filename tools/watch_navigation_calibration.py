"""Publish measured and uncorrected reference-model tracks to the read-only board."""
import argparse
from datetime import datetime,timezone
import json
import math
from pathlib import Path
import sys
import time

ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from wows_autopilot.battle_status import publish_status,GEARS
from wows_autopilot.control_rollout import MotionParameters,MotionState,Controls,step

LABELS={'quarter_straight':'四分之一速直航','quarter_half_rudder':'低速半舵',
    'quarter_center':'低速回舵','half_straight':'半速直航','half_full_rudder':'中速满舵',
    'half_center':'中速回舵','full_straight':'全速直航','full_opposite_rudder':'高速反向满舵',
    'full_center':'高速回舵','full_half_rudder':'高速半舵','full_center_again':'高速再次回舵',
    'decelerate_half':'减至半速','stop':'停车测量','envelope_stop':'边界保护停车',
    'heading_warmup':'建立测试航速','heading_turn':'大舵转向','heading_center':'提前回舵',
    'heading_trim':'小舵校正','heading_settled':'保持目标航向','heading_completed':'航向捕获完成',
    'route_prepared':'路线与地图已绑定','route_following':'沿路线直接操舵'}


def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('capture');parser.add_argument('run')
    parser.add_argument('--resume',action='store_true');args=parser.parse_args()
    folder=ROOT/'evidence/telemetry/trials'/args.capture
    path=folder/(args.run+'.jsonl');summary=folder/(args.run+'-summary.json')
    params=MotionParameters(**json.loads((folder/'source-snapshot/output/live-motion-profile.json').read_text())['parameters'])
    offset=0;initial=None;prior=None;state=None;observed=[];predicted=[];latest=None;route_binding=None
    archive_path=folder/(args.run+'-sandbox.jsonl');last_archived=-1
    if args.resume:
        for line in archive_path.read_text(encoding='utf8').splitlines():last_archived=json.loads(line)['source_frame']
    def publish(value):
        try:publish_status(ROOT/'output/live-battle-status.json',value)
        except PermissionError:
            # A browser/server read can briefly lock the destination on Windows.
            # Keep the journal and control-independent watcher alive; next tick retries.
            print('status publish temporarily locked; retrying next tick',flush=True)
    with archive_path.open('a' if args.resume else 'x',encoding='utf8') as archive:
        deadline=time.monotonic()+1100
        while time.monotonic()<deadline:
            if path.is_file():
                with path.open('rb') as stream:
                    stream.seek(offset)
                    while raw:=stream.readline():
                        if not raw.endswith(b'\n'):break
                        offset=stream.tell();r=json.loads(raw)
                        if r['kind']=='started':initial=r
                        if r['kind']=='route_bound':route_binding=r['binding']
                        if r['kind']!='sample' or initial is None:continue
                        if state is None:state=MotionState(r['x_km'],r['north_km'],r['heading_degrees'],r['speed_knots'],r['rudder_radians']/(math.pi/6),0,0)
                        else:
                            remaining=r['game_clock']-prior['game_clock']
                            if not 0<remaining<2:raise ValueError('non-contiguous calibration samples')
                            controls=Controls(prior['telegraph'],prior['rudder_command'])
                            while remaining>1e-8:
                                dt=min(.25,remaining);state=step(state,controls,params,dt);remaining-=dt
                        width,height=initial['map_dimensions'];own_id=str(initial['context'][2])
                        observed.append({'x':r['x_km']/width,'y':1-r['north_km']/height,'at':r['game_clock']})
                        predicted.append({'x':state.x/width,'y':1-state.north/height,'seconds':r['elapsed']})
                        error=math.hypot(state.x-r['x_km'],state.north-r['north_km'])*1000
                        heading_error=(state.heading_deg-r['heading_degrees']+180)%360-180
                        latest={'capture_id':args.capture,'updated_utc':datetime.now(timezone.utc).isoformat(),
                            'state':'running','source_frame':r['sequence'],'game_clock':r['game_clock'],
                            'strategy':'航行响应采样','reason':LABELS.get(r['phase'],r['phase'])+
                                f' · 基线模型位置误差 {error:.1f} m，航向误差 {heading_error:.1f}°（未回正模型状态）',
                            'target_id':None,'own_hp':initial['initial']['hp'],'own_max_hp':initial['initial']['max_hp'],
                            'tactic':{'posture':'固定输入实验','firing_side':'未指定','desired_gear':GEARS.get(r['desired']['telegraph']),
                                      'rudder_command':r['desired']['rudder']},
                            'observed':{'speed_knots':r['speed_knots'],'heading_deg':r['heading_degrees'],
                                        'gear':GEARS.get(r['telegraph']),'rudder_command':r['rudder_command']},
                            'execution_comparison':{'gear_matches':r['telegraph']==r['desired']['telegraph'],
                                                    'rudder_matches':r['rudder_command']==r['desired']['rudder']},
                            'calibration':{'phase':r['phase'],'elapsed':r['elapsed'],'position_error_m':error,
                                'heading_error_deg':heading_error,'speed_error_knots':state.speed_knots-r['speed_knots'],
                                'reference_model_reset_after_initialization':False,'input_changes_approximated_at_observed_frame_boundaries':True},
                            'sandbox':{'map':{'name':initial['context'][3],'width_km':width,'height_km':height},
                                'ships':[{'id':own_id,'team':'own','name':'施里芬','alive':True,'hp':initial['initial']['hp'],
                                    'max_hp':initial['initial']['max_hp'],'x':observed[-1]['x'],'y':observed[-1]['y'],'heading':r['heading_degrees']}],
                                'tracks':{own_id:observed[-600:]},'predicted_paths':[{'label':'基线模型开环航迹','points':predicted[-600:],'model_prediction':True}],
                                'capture_zones':[],'planned_route':[]},'operations':[],'display_only':True,'gameplay_inputs':0}
                        if r.get('heading_control'):
                            h=r['heading_control'];latest['heading_control']=h
                            latest['strategy']='预测回舵航向捕获'
                            latest['tactic']['posture']=LABELS.get(r['phase'],r['phase'])
                            if h.get('target_heading_deg') is not None:
                                latest['reason']=f"目标 {h['target_heading_deg']:.1f}° · 剩余 {h.get('error_deg',h.get('final_error_deg',0)):.2f}° · "+LABELS.get(r['phase'],r['phase'])
                            if route_binding:
                                latest['strategy']='岛屿航线跟踪测试'
                                latest['reason']=f"已行进 {h.get('progress_km',0):.2f} km · 横向偏差 {h.get('cross_track_km',0)*1000:.0f} m · "+LABELS.get(r['phase'],r['phase'])
                                latest['sandbox']['map']['visualization']=route_binding['visualization']
                                latest['sandbox']['planned_route']=[{'x':x/width+.5,'y':.5-n/height} for x,n in route_binding['route_centered_km']]
                                latest['sandbox']['predicted_paths']=[{'label':'当前舵令预测航迹','model_prediction':True,
                                    'points':[{'x':p['x']/width+.5,'y':.5-p['north']/height,'seconds':p['t']} for p in h.get('predicted_path',[])]}]
                        if r['sequence']>last_archived:archive.write(json.dumps(latest,ensure_ascii=False)+'\n')
                        prior=r
                if latest:publish(latest);archive.flush()
            if summary.exists():
                if latest:
                    result=json.loads(summary.read_text());latest.update(state='ended',completion='calibration_complete' if result['stopped_verified'] and not result['failure'] else 'calibration_interrupted')
                    publish(latest)
                break
            time.sleep(.5)


if __name__=='__main__':main()
