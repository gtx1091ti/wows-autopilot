"""One instrumented training-room trial, isolated from queue and combat.

No lobby input and no armament. Control only while an active live Ocean training
battle, bound own hull, valid observations and foreground ownership all agree.
"""
import argparse
from datetime import datetime,timezone
import hashlib
import json
from pathlib import Path
import sys
import time

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from wows_autopilot.runtime_paths import build_directory,game_root
from wows_autopilot.fleet_motion import BUILD,from_frame,resolve,observed_mobility
from wows_autopilot.control_rollout import Controls
from wows_autopilot.control_feedback import ParallelHelmFeedback
from wows_autopilot.world_state import WorldBuilder,component_rows
from wows_autopilot.windows_input import WindowBinding,Win32Backend,BoundedInput
from wows_autopilot.probe_readiness import require_rearm
from wows_autopilot.consumable_observation import CONSUMABLE_BINDINGS,decode_consumable_observation

SOURCE=build_directory()/'res_mods/PnFMods/TelemetryProbe'
OCEAN='IDS_SPACES/00_CO_OCEAN'
PROGRAMS={
    'step': ((28,4,0),(60,4,2),(84,4,0),(112,4,-2),(136,2,-1),(157,2,0),(183,4,1),(203,4,0)),
    'turn': ((27,4,2),(49,4,0),(80,4,-2),(103,4,1),(127,2,0),(151,3,2),(176,4,0),(196,4,-1)),
    'visibility': ((219,4,0),(241,4,2),(247,3,0)),
    'brake': ((48,4,0),(76,0,0),(103,4,-1),(132,4,0),(158,2,2),(184,4,0)),
}
STOP=Controls(0,0)


def target(program,elapsed):
    return next((Controls(g,r) for end,g,r in PROGRAMS[program] if elapsed<end),STOP)


def read(path):
    return json.loads(path.read_bytes())


def stamp(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def store(path,data):
    temp=path.with_suffix(path.suffix+'.tmp')
    temp.write_text(json.dumps(data,indent=2,ensure_ascii=False),encoding='utf8')
    temp.replace(path)


def verify_lock():
    lock=read(ROOT/'output/wp-reports/desktop.lock')
    if lock.get('owner')!='codex-live' or not lock.get('token','').startswith('fleet-motion-'):
        raise ValueError('desktop lease required')
    return lock['token']


def preserve_native_replays(folder,backup):
    # The client rotates its own recordings when the next battle starts.
    # Protect every completed native file, independently of telemetry archives.
    if not folder.is_dir():raise ValueError('native replay directory unavailable')
    backup.mkdir(exist_ok=True,parents=True)
    manifest={}
    for file in sorted(folder.glob('*.wowsreplay')):
        if file.name.lower()=='temp.wowsreplay' or not file.is_file():continue
        digest=stamp(file)
        saved=backup/file.name
        if saved.exists() and stamp(saved)!=digest:
            saved=backup/(file.stem+'-'+digest+file.suffix)
        if not saved.exists():
            with saved.open('xb') as stream:stream.write(file.read_bytes())
        if stamp(saved)!=digest or stamp(file)!=digest:raise ValueError('native replay backup verification failed')
        manifest[file.name]=dict(sha256=digest,copy=saved.name)
    return manifest


def prepare(ship,program):
    lease=verify_lock()
    verified=read(ROOT/'output/probe-capture-limit-validation.json')
    digest=stamp(ROOT/'sandbox/TelemetryProbe/Main.py')
    paused=read(SOURCE/'paused-status.json')
    require_rearm(paused,digest)
    if (not (SOURCE/'pause.json').is_file() or stamp(SOURCE/'Main.py')!=digest
            or verified.get('passed') is not True or verified.get('source_sha256')!=digest):
        raise ValueError('require verified, paused, matching probe')
    config=resolve(ship)
    archives=preserve_native_replays(game_root()/'replays',ROOT/'output/fleet-20/client-replays-backup')
    identity='fleet-motion-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    folder=ROOT/'output/fleet-20/trials'/identity
    folder.mkdir(parents=True)
    for name in ('fields.json','pause.json','paused-status.json'):
        (folder/('previous-'+name)).write_bytes((SOURCE/name).read_bytes())
    marker=dict(previous_session=paused['session'],previous_capture_id=(paused.get('capture_limits') or {}).get('id'),
                capture_id=identity)
    limits=dict(id=identity,purpose='full_battle_training',wall_seconds=405,samples=810,start_when='battle_active')
    fields=read(ROOT/'sandbox/TelemetryProbe/fields.json')
    fields.update(revision=identity,enable_event_rearm=True,arm_next_battle=marker,wait_for_battle_shown=True,
                  sample_own_positions_60hz=True,record_battle_journal=True,capture_limits=limits,
                  capture_feedback_events=False,include_diagnostics=False,include_port_progress=False,
                  inspect_ship_motion=False,enable_projection_queries=False,enable_fast_projection=False,trace_limit=0)
    store(folder/'fields.json',fields)
    plan=dict(lease=lease,session=paused['session'],capture=identity,limits=limits,ship=ship,name=config.name,
              program=program,steps=PROGRAMS[program],probe_sha256=digest,fields_sha256=stamp(folder/'fields.json'))
    store(folder/'native-replays.json',archives)
    store(folder/'plan.json',plan)
    store(SOURCE/'fields.json',fields)
    if stamp(SOURCE/'fields.json')!=plan['fields_sha256']:raise ValueError('field staging mismatch')
    (SOURCE/'pause.json').unlink()
    print(identity,config.name,program,'staged',flush=True)


def validate_frame(frame,plan):
    limits=(frame.get('probe_sampling') or {}).get('capture_limits') or {}
    if limits.get('id')!=plan['capture']:return False
    if (dict({'start_when':'battle_active'},**limits)!=plan['limits'] or
            frame.get('session')!=plan['session'] or str(frame.get('game_version')).split(',')[-1]!=BUILD):
        raise ValueError('capture context changed')
    if not frame.get('battle_started'):return False
    info=component_rows(frame,'battleInfo')
    if (len(info)!=1 or info[0].get('battleType')!='TrainingBattle' or info[0].get('mapName')!=OCEAN
            or info[0].get('scenario') not in ('ST_Test','domination_3point') or info[0].get('isReplayPlaying') is not False):
        raise ValueError('only live Ocean training is permitted')
    own=frame.get('own_ship') or {}
    if (own.get('parameter_binding') or {}).get('parameter_id')!=plan['ship']:
        raise ValueError('different training hull')
    return True


def execute(capture):
    if not capture.startswith('fleet-motion-') or not capture.replace('-','').isalnum():
        raise ValueError('invalid training capture')
    folder=ROOT/'output/fleet-20/trials'/capture
    plan=read(folder/'plan.json')
    if (plan['capture']!=capture or plan['lease']!=verify_lock() or plan['probe_sha256']!=stamp(SOURCE/'Main.py') or
        plan['fields_sha256']!=stamp(SOURCE/'fields.json') or (SOURCE/'pause.json').exists()):
        raise ValueError('training preflight mismatch')
    binding=WindowBinding(**read(ROOT/'evidence/live-window.json'))
    backend=Win32Backend(binding,stop_on_escape=True)
    io=BoundedInput(backend)
    builder=None
    feedback=ParallelHelmFeedback()
    started=last=previous=None
    program=plan['program']
    deadline=time.monotonic()+140
    serial=None
    actions=[];reason=None;settled=0;phase=None;stopping=False
    def guard(key):
        if key not in ('q','e','w','s') or len(actions)>=64:raise RuntimeError('helm allowance')
        if plan['lease']!=verify_lock() or (SOURCE/'pause.json').exists():raise RuntimeError('stopped')
        if backend.user.GetAsyncKeyState(0x7b)&0x8000:raise RuntimeError('F12')
        focus=backend.keyboard_focus()
        if not all(focus.get(k) for k in ('foreground','focus','active')) or focus.get('caret') or focus.get('menu'):
            raise RuntimeError('keyboard focus unavailable')
        age=(datetime.now(timezone.utc)-datetime.fromisoformat(frame['utc']).replace(tzinfo=timezone.utc)).total_seconds()
        if not 0<=age<.68:raise RuntimeError('expired helm observation')
    def sent(key):
        feedback.submitted(key,current,desired,w.sequence,time.monotonic())
        actions.append(dict(seq=w.sequence,time=elapsed,key=key))
    with (folder/'samples.jsonl').open('x',encoding='utf8') as stream:
        try:
            while time.monotonic()<deadline:
                io.check()
                if (SOURCE/'pause.json').exists():
                    end=read(SOURCE/'pause.json')
                    if (started is not None and (end.get('capture_limits') or {}).get('id')==capture
                            and end.get('battle_journal',{}).get('close_reason')=='battle_not_active'):
                        reason='battle_ended_before_stationary_check'
                        break
                    raise RuntimeError('probe paused')
                if last is not None and time.monotonic()-last>2:raise RuntimeError('observation stream stalled')
                time.sleep(.035)
                try:frame=read(SOURCE/'snapshot.json')
                except (ValueError,OSError):continue
                if not validate_frame(frame,plan):continue
                if previous is not None and frame['sequence']<=previous:continue
                if builder is None:
                    mode=component_rows(frame,'battleInfo')[0]['scenario']
                    from wows_autopilot.static_map_dimensions import load_default_static_maps
                    builder=WorldBuilder(static_maps=load_default_static_maps(),map_dimensions=dict(build=BUILD,map=OCEAN,scenario=mode,
                                                      width_km=36.,height_km=36.,source='Ocean training arena'))
                w=builder.build(frame)
                if not 0<=w.age_seconds<.6:continue
                own=next(s for s in w.ships if s.own)
                if not own.alive or w.jammed_axes:raise RuntimeError('unusable helm or inactive ship')
                if None in (w.telegraph,w.rudder_command,w.speed_knots,w.rudder_radians,own.heading_degrees,own.map_xy,own.native_xz):
                    if started is None:continue
                    raise RuntimeError('incomplete motion observation')
                now=time.monotonic()
                current=Controls(w.telegraph,w.rudder_command)
                if started is None:
                    if current!=STOP or abs(w.speed_knots)>.2:raise ValueError('initially stopped centered hull required')
                    config=from_frame(frame)
                    started=w.game_clock;serial=w.battle_serial;deadline=now+320
                    store(folder/'initial.json',frame)
                    store(folder/'profile.json',config.identity())
                    print('bound',config.name,config.modifiers,flush=True)
                if serial!=w.battle_serial:raise RuntimeError('battle changed')
                last=now;previous=w.sequence;elapsed=w.game_clock-started
                if (not all(.055<v<.945 for v in own.map_xy)
                        or any(not s.own and s.alive and s.distance_km is not None and s.distance_km<3.4 for s in w.ships)):
                    if not stopping:reason='safety_stop'
                    stopping=True
                if elapsed>=PROGRAMS[program][-1][0] or len(actions)>=54:stopping=True
                desired=STOP if stopping else target(program,elapsed)
                if desired!=phase:
                    print('phase',round(elapsed,2),desired,'speed',round(w.speed_knots,2),'heading',round(own.heading_degrees,2),flush=True)
                    phase=desired
                keys=feedback.keys(current,desired,w.sequence,now)
                if keys:io.helm_pulses(keys,guard,sent)
                sample=dict(seq=w.sequence,t=elapsed,clock=w.game_clock,heading=own.heading_degrees,
                    x=own.native_xz[0]*.03,north=own.native_xz[1]*.03,map=own.map_xy,
                    speed=w.speed_knots,gear=w.telegraph,rudder_command=w.rudder_command,rudder=w.rudder_radians,
                    keys=keys,trace=frame.get('own_motion_samples'),mobility=observed_mobility(frame['own_ship']))
                stream.write(json.dumps(sample,separators=(',',':'))+'\n');stream.flush()
                if (w.sequence%15==0 or previous==1) and not (folder/'controls.json').exists():
                    controls={name:decode_consumable_observation(w,frame,w.game_clock,name) for name in CONSUMABLE_BINDINGS}
                    store(folder/'controls.json',dict(observations=controls,rows=frame['components']['global']['battleConsumable']))
                if stopping and current==STOP and not feedback.pending_commands() and abs(w.speed_knots)<.05 and abs(w.rudder_radians)<.001:
                    settled+=1
                    if settled>=3:break
                else:settled=0
            else:raise RuntimeError('trial deadline')
        except Exception as error:
            reason=str(error)
            raise
        finally:
            io.release_all()
            if (not (SOURCE/'pause.json').exists() and plan['fields_sha256']==stamp(SOURCE/'fields.json')):
                store(SOURCE/'pause.json',dict(state='paused',capture_id=capture,reason='motion_trial_finished'))
            summary=dict(capture=capture,ship=plan['ship'],actions=actions,last=previous,
                         stopped=settled>=3,reason=reason,weapon_inputs=0)
            store(folder/'summary.json',summary)
            print('stopped',summary['stopped'],'helm inputs',len(actions),'reason',reason,flush=True)


if __name__=='__main__':
    ap=argparse.ArgumentParser(description=__doc__)
    group=ap.add_mutually_exclusive_group(required=True)
    group.add_argument('--stage',type=int)
    group.add_argument('--execute',metavar='CAPTURE')
    ap.add_argument('--program',choices=PROGRAMS,default='step')
    args=ap.parse_args()
    if args.stage:prepare(args.stage,args.program)
    else:execute(args.execute)
