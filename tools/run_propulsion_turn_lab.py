"""Finite open-ocean training experiment with observed stop recovery; no firing."""
import argparse,json,sys,time
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from wows_autopilot.world_state import WorldBuilder,component_rows
from wows_autopilot.control_rollout import Controls
from wows_autopilot.control_feedback import ControlFeedback
from wows_autopilot.windows_input import BoundedInput,Win32Backend,WindowBinding
SOURCE=Path('D:/Games/World_of_Warships/bin/13699633/res_mods/PnFMods/TelemetryProbe')

def read_json(path):
    try:return json.loads(path.read_text(encoding='utf-8'))
    except (OSError,ValueError):return None

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--execute',action='store_true');parser.add_argument('--run-name',default='propulsion-turn');args=parser.parse_args()
    if not args.execute:raise ValueError('use --execute for the authorized training experiment')
    if not args.run_name or any(c not in 'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_' for c in args.run_name):raise ValueError('invalid run name')
    plan=read_json(ROOT/'output/fire-control-live-trial-plan.json')
    if plan.get('experiment')!='propulsion_turn_lab' or not plan.get('motion_inputs_authorized') or plan.get('manual_restart_pending'):
        raise ValueError('motion experiment has not been armed and loaded')
    identity=plan['capture_id'];folder=ROOT/'evidence/telemetry/trials'/identity;path=folder/(args.run_name+'.jsonl')
    if path.exists():raise ValueError('run already exists')
    io=BoundedInput(Win32Backend(WindowBinding(**read_json(ROOT/'evidence/live-window.json'))))
    builder=WorldBuilder();last=None;context=None;samples=[];actions=[];failure=None;stopped=False;interrupted=False

    def next_frame(enforce=True):
        nonlocal last,context,interrupted
        deadline=time.monotonic()+2
        while time.monotonic()<deadline:
            if io.backend.user.GetAsyncKeyState(0x1B)&0x8000:
                interrupted=True;raise RuntimeError('Escape stop requested')
            io.check();f=read_json(SOURCE/'snapshot.json')
            if not f or (f.get('probe_sampling',{}).get('capture_limits') or {}).get('id')!=identity:
                time.sleep(.02);continue
            key=(f['session'],f['battle_serial'],f['sequence'])
            if key==last:time.sleep(.02);continue
            w=builder.build(f);last=key;info=component_rows(f,'battleInfo')[0]
            if context is None:context=key[:2]
            if key[:2]!=context or info.get('battleType')!='TrainingBattle' or info.get('scenario')!='ST_Test' or info.get('mapName')!='IDS_SPACES/00_CO_OCEAN' or info.get('isReplayPlaying') is not False:
                raise ValueError('requires the observed open-ocean live training map')
            if str(f['game_version']).split(',')[-1]!='13699633' or f['own_ship']['parameter_binding']['parameter_id']!=4074714928:
                raise ValueError('requires the verified build and Schlieffen')
            own=next(s for s in w.ships if s.own)
            if not own.alive or w.speed_knots is None or w.telegraph is None or w.rudder_command is None or w.rudder_radians is None:
                raise ValueError('own motion state unavailable')
            if enforce:
                if not own.map_xy or any(not .08<v<.92 for v in own.map_xy):raise ValueError('approaching map border')
                if any(s.alive and not s.own and s.distance_km is not None and s.distance_km<2 for s in w.ships):raise ValueError('ship separation too small')
            sample={'sequence':w.sequence,'game_clock':w.game_clock,'utc':f['utc'],'speed':w.speed_knots,
                'telegraph':w.telegraph,'rudder_command':w.rudder_command,'rudder':w.rudder_radians,
                'heading_degrees':own.heading_degrees,'position':f['own_ship']['position'],'map_xy':own.map_xy,
                'capture_elapsed':f['probe_sampling']['capture_elapsed_wall_seconds']}
            return w,sample,Controls(w.telegraph,w.rudder_command)
        raise ValueError('no fresh motion sample')

    feedback=ControlFeedback()
    def command(current,desired,sample,phase):
        sample.update(phase=phase,desired={'telegraph':desired.telegraph,'rudder':desired.rudder})
        key=feedback.next_key(current,desired,sample['sequence'],time.monotonic())
        if key:
            io.key_pulse(key);actions.append({'frame':sample['sequence'],'key':key,'phase':phase,'wall_time':time.monotonic()})
        samples.append(sample)
        output.write(json.dumps(sample)+'\n');output.flush()

    with path.open('x',encoding='utf-8') as output:
        try:
            w,s,current=next_frame()
            if current!=Controls(0,0) or abs(w.speed_knots)>.05:raise ValueError('requires stopped ship and centered rudder')
            if s['capture_elapsed']>45:raise ValueError('insufficient original capture budget for controlled recovery')
            for phase,desired,duration in [('straight_full',Controls(4,0),55),('full_right',Controls(4,2),55),('center_full',Controls(4,0),45)]:
                print(json.dumps({'phase':phase,'duration_seconds':duration}),flush=True);deadline=time.monotonic()+duration
                while time.monotonic()<deadline:
                    w,s,current=next_frame();command(current,desired,s,phase)
        except Exception as error:failure=str(error)
        finally:
            if not interrupted:
                try:
                    feedback=ControlFeedback();deadline=time.monotonic()+75
                    print(json.dumps({'phase':'stop_recovery','maximum_seconds':75}),flush=True)
                    while time.monotonic()<deadline:
                        w,s,current=next_frame(False);command(current,Controls(0,0),s,'stop_recovery')
                        if current==Controls(0,0) and abs(w.speed_knots)<.05:stopped=True;break
                    if not stopped:raise ValueError('stop recovery timed out')
                except Exception as error:failure=(failure+'; ' if failure else '')+'recovery: '+str(error)
    summary={'capture_id':identity,'context':context,'samples':len(samples),'actions':actions,'failure':failure,
        'stopped_verified':stopped,'interrupted':interrupted,'firing_inputs':0,'source':str(path)}
    (folder/(args.run_name+'-summary.json')).write_text(json.dumps(summary,indent=2))
    if stopped:
        latest=read_json(SOURCE/'snapshot.json') or {}
        if (latest.get('probe_sampling',{}).get('capture_limits') or {}).get('id')==identity:
            (SOURCE/'pause.json').write_text(json.dumps({'state':'paused','reason':'motion_lab_stop_verified',
                'capture_id':identity,'resume_requires_user_confirmation':True}))
    print(json.dumps({k:v for k,v in summary.items() if k!='actions'}),flush=True)

if __name__=='__main__':main()
