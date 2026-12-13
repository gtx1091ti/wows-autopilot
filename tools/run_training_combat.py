"""One supervised structured training battle; no queue or daily-loop authority."""
import argparse,json,sys,time
from pathlib import Path
from dataclasses import asdict
from datetime import datetime,timezone
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
if '--structured-main' in sys.argv:
    sys.argv.remove('--structured-main')
    from tools.run_combined_training import main
    main()
    raise SystemExit(0)
from wows_autopilot.combat_loop import CombatLoop
from wows_autopilot.world_state import component_rows,WorldBuilder
from wows_autopilot.control_rollout import Controls
from wows_autopilot.control_feedback import ControlFeedback
from wows_autopilot.windows_input import BoundedInput,Win32Backend,WindowBinding

parser=argparse.ArgumentParser();parser.add_argument('--execute',action='store_true');parser.add_argument('--seconds',type=int,default=600)
args=parser.parse_args()
if not 5<=args.seconds<=900:raise ValueError('duration must be 5..900 seconds')
if args.execute and json.loads((ROOT/'output/fire-control-live-trial-plan.json').read_text(encoding='utf-8')).get('live_tests_paused_by_user'):
    raise ValueError('live tests paused by user; offline only')
SOURCE=Path('D:/Games/World_of_Warships/bin/13699633/res_mods/PnFMods/TelemetryProbe/snapshot.json')
profile=json.loads((ROOT/'output/live-motion-profile.json').read_text())
binding=WindowBinding(**json.loads((ROOT/'evidence/live-window.json').read_text()))
arena={'build':'13699633','map':'IDS_SPACES/00_CO_OCEAN','scenario':'domination_3point','width_km':36.,'height_km':36.,
       'source':'output/map-scale-validation.json and observed obstacle-free Ocean training map'}
blocked=lambda x,n:not .5<x<35.5 or not .5<n<35.5
controller=CombatLoop(profile,arena,ROOT/'assets/parameters/13699633',binding,blocked)
io=BoundedInput(Win32Backend(binding)) if args.execute else None
start=time.monotonic();last=None;last_report=-10;failure=None;stopped=False;ended=False;rows=0;inputs=0;context=None
run_id=datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
path=ROOT/('output/training-combat-'+run_id+'.jsonl')
frames_path=ROOT/('evidence/telemetry/integrated-combat-'+run_id+'.jsonl')
stop_request=ROOT/'output/training-stop.json';stop_requested=False
print(json.dumps({'run_id':run_id,'decisions_file':str(path),'frames_file':str(frames_path)}),flush=True)
def read():
    for _ in range(10):
        try:return json.loads(SOURCE.read_text(encoding='utf-8'))
        except json.JSONDecodeError:time.sleep(.05)
    raise RuntimeError('unreadable telemetry')
try:
    with path.open('x',encoding='utf-8') as output,frames_path.open('x',encoding='utf-8') as raw_output:
        while time.monotonic()-start<args.seconds:
            if stop_request.exists():
                try:request=json.loads(stop_request.read_text(encoding='utf-8'))
                except (OSError,json.JSONDecodeError):request={}
                if request.get('run_id')==run_id and request.get('stop') is True:stop_requested=True;break
            if io:io.check()
            f=read();identity=(f['session'],f['battle_serial'],f['sequence'])
            if identity==last:time.sleep(.1);continue
            if not f.get('battle_started'):
                ended=True;break
            info=component_rows(f,'battleInfo')[0]
            if info['battleType']!='TrainingBattle':raise RuntimeError('training-only runner')
            if context is None:context=identity[:2]
            if identity[:2]!=context:raise RuntimeError('battle context changed')
            now=time.monotonic();decision=controller.prepare(f,now)
            raw_output.write(json.dumps(f)+'\n');raw_output.flush()
            report=controller.report(decision)
            try:action=controller.execute(decision,io,time.monotonic()) if io else None
            except Exception as error:
                report['input_error']=str(error);output.write(json.dumps(report)+'\n');output.flush();rows+=1
                raise
            report['input']=action
            output.write(json.dumps(report)+'\n');output.flush();rows+=1;inputs+=bool(action);last=identity
            if now-start-last_report>=10:
                last_report=now-start
                print(json.dumps({'elapsed':round(now-start,1),'state':decision['state'],'inputs':inputs,
                                  'own_hp':next(s.hp for s in decision['world'].ships if s.own),
                                  'enemies':[(s.entity_id,s.distance_km,s.hp,s.secondary_priority) for s in decision['world'].ships if not s.own],
                                  'control':report.get('current'),'position':report.get('motion')}),flush=True)
            if decision['state']=='dead':ended=True;break
            time.sleep(max(.05,.5-(time.monotonic()-now)))
except Exception as error:failure=str(error)
finally:
    if io and not ended and context:
        try:
            builder=WorldBuilder();feedback=ControlFeedback();deadline=time.monotonic()+120;last_cleanup=None
            while time.monotonic()<deadline:
                io.check();f=read()
                if not f.get('battle_started'):ended=True;break
                if (f['session'],f['battle_serial'])!=context:raise RuntimeError('recovery battle changed')
                if f['sequence']==last_cleanup:time.sleep(.1);continue
                w=builder.build(f);last_cleanup=f['sequence'];current=Controls(w.telegraph,w.rudder_command)
                key=feedback.next_key(current,Controls(0,0),w.sequence,time.monotonic())
                if key:io.key_pulse(key)
                if current==Controls(0,0) and abs(w.speed_knots)<.05:stopped=True;break
                time.sleep(.2)
        except Exception as error:failure=(failure+'; ' if failure else '')+'recovery: '+str(error)
    summary={'run_id':run_id,'decisions_file':str(path),'frames_file':str(frames_path),'stop_requested':stop_requested,
             'decision_rows':rows,'input_count':inputs,'failure':failure,'ended_or_dead':ended,'stopped_verified':stopped,
             'execute_requested':args.execute,'real_combat_loop_verified':False,'training_only':True,
             'limitations':['main battery fire not integrated','torpedo trajectory avoidance not live-validated',
                            'continuous camera tracking not live-validated','Ocean only in this runner']}
    (ROOT/('output/training-combat-summary-'+run_id+'.json')).write_text(json.dumps(summary,indent=2))
    (ROOT/'output/training-combat-latest.json').write_text(json.dumps(summary,indent=2))
    print(json.dumps(summary),flush=True)
