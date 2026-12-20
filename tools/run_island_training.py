"""WP2b-H navigation-only training host. No desktop/menu or weapon controls."""
import argparse
from dataclasses import asdict
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import shutil
import sys
import time

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from tools.run_director_training import SOURCE, next_battle_fields
from wows_autopilot.battle_archive import collect_probe_journal
from wows_autopilot.control_feedback import ControlFeedback, navigation_interval
from wows_autopilot.control_rollout import Controls
from wows_autopilot.foundation_replay_bridge import FoundationWorker
from wows_autopilot.island_contact import hull_frame, ContactLatch
from wows_autopilot.island_training_binding import bind_island_navigation
from wows_autopilot.motion_runtime import load_shared_motion
from wows_autopilot.motion_observer import MotionObserver
from wows_autopilot.navigation_map_binding import validate_navigation_map_binding
from wows_autopilot.navigation_validation import validate_navigation,steering_context
from wows_autopilot.platform_fallback import authorize_ranked_terrain_choice
from wows_autopilot.static_map_dimensions import load_default_static_maps
from wows_autopilot.stop_recovery import StopRecovery
from wows_autopilot.training_execution import TrainingExecutionGate
from wows_autopilot.training_scope import BoundedTrainingScope
from wows_autopilot.world_state import WorldBuilder,component_rows
from wows_autopilot.windows_input import BoundedInput,Win32Backend,WindowBinding

MAP='IDS_SPACES/22_TIERRA_DEL_FUEGO'
SCENARIO='domination_3point'
BASE='e7859321d87867de729f9105cea9fad57651cae28a5d6cb192d7bb37425446f4'

def read(path):
    return json.loads(path.read_bytes())

def write(path,value):
    path.write_text(json.dumps(value,indent=2,allow_nan=False),encoding='utf8')

def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

def check_training(frame):
    info=component_rows(frame,'battleInfo')
    if (len(info)!=1 or info[0].get('battleType')!='TrainingBattle' or info[0].get('scenario')!=SCENARIO
            or info[0].get('mapName')!=MAP or info[0].get('isReplayPlaying') is not False):
        raise ValueError('island training map/scenario mismatch')

class IslandWorker(FoundationWorker):
    def __init__(self,folder,*,candidate_hash=None):
        baseline=ROOT/'output/wp-plans/WP2b/battle_director.before.js'
        if candidate_hash is not None:baseline=ROOT/'wows_autopilot/battle_director.js'
        if sha(baseline)!=(candidate_hash or BASE):raise ValueError('director identity mismatch')
        engine=folder/'baseline-js'
        engine.mkdir()
        for p in (ROOT/'wows_autopilot').glob('*.js'):
            if p.name!='battle_director.js':shutil.copyfile(p,engine/p.name)
        shutil.copyfile(baseline,engine/'battle_director.js')
        # Relative imports in the staged JS engine resolve one level up.
        fleet=folder/'assets/fleet';fleet.mkdir(parents=True,exist_ok=True)
        for name in ('weapons.json','roles.json','motion.json','gunnery.json','incoming-arcs.json','secondary-arcs.json'):
            shutil.copyfile(ROOT/'assets/fleet'/name,fleet/name)
        self.root=ROOT
        self._start([shutil.which('node'),str(ROOT/'tools/island_training_worker.cjs'),str(engine.resolve())]+(['--wp2b'] if candidate_hash else []))

def check_capture_limits(frame, expected):
    # configure_capture omits its default start condition in published frames.
    actual = dict(frame['probe_sampling']['capture_limits'])
    actual.setdefault('start_when', 'battle_active')
    if actual != expected:
        raise ValueError('island capture limits changed or mismatched')


class SmokeClearanceLost(ValueError):
    pass


class IslandRun:
    def __init__(self,plan,frame,world,worker,raw,clock=time.monotonic):
        check_training(frame)
        check_capture_limits(frame,plan['capture_limits'])
        if (world.speed_knots!=0 or world.telegraph!=0 or world.rudder_command!=0 or
                not plan['forcedTrainingRoute']):
            raise ValueError('stationary bound training capture required')
        roster=frame.get('roster_parameters') or []
        team=frame['own_ship'].get('teamId')
        if (team is None or len(roster)!=2 or sum(v.get('ui_id')==world.own_id and v.get('team_id')==team for v in roster)!=1
                or sum(v.get('team_id') is not None and v['team_id']!=team for v in roster)!=1):
            raise ValueError('observed one-on-one roster required')
        self.terrain_trial=plan.get('work_package')=='WP2b'
        self.plan,self.raw,self.worker,self.clock=plan,raw,worker,clock
        self.model,self.bundle=load_shared_motion(ROOT)
        env,self.receipt=bind_island_navigation(ROOT,world,frame)
        self.map,self.report=env['public_map'],env['report']
        self.motion=MotionObserver(self.model.parameters,self.map['widthKm'],self.map['heightKm'],dynamics=self.model)
        self.start=clock()
        self.scope=BoundedTrainingScope(capture_id=plan['capture_id'],session=world.source_session,battle_serial=world.battle_serial,
            build='13699633',own_parameter_id=4074714928,own_entity_id=world.own_id,map_name=MAP,start_monotonic=self.start,
            duration_seconds=plan['active_seconds'],allowed_actions=('navigation',),max_navigation_inputs=plan['max_navigation_inputs'],
            capture_purpose='moving_aim_lab',island_training_scenario=SCENARIO)
        self.gate=TrainingExecutionGate(self.scope,clock=clock)
        self.gate.navigation_cutoff=self.start+plan['active_seconds']-.5
        self.io=self.gate.wrap(raw)
        self.feedback=ControlFeedback(replan_missed_input=True)
        self.context=(world.source_session,world.battle_serial)
        self.route=None
        self.recovery=None
        self.indices=set()
        self.latest_motion=None

    def observe_motion(self,w):
        if self.latest_motion is None or self.latest_motion.sequence!=w.sequence:
            self.latest_motion=self.motion.sample(w)
        return self.latest_motion.for_world(w)

    def frame_check(self,w,f):
        check_training(f)
        check_capture_limits(f,self.plan['capture_limits'])
        if (w.source_session,w.battle_serial)!=self.context:
            raise ValueError('island capture binding changed')
        validate_navigation_map_binding(self.report,w,f,public_map=self.map)

    def step(self,w,f):
        tick=self.clock();self.raw.check()
        self.frame_check(w,f)
        game=w.game_clock+w.age_seconds
        self.gate.observe(w,f,game,tick)
        s,c=self.observe_motion(w)
        self.feedback.acknowledge(c,w.sequence,tick,w.jammed_axes)
        own=dict(x=s.x-self.map['widthKm']/2,n=s.north-self.map['heightKm']/2,h=s.heading_deg,speed=s.speed_knots,
                 speed_source=s.speed_source,n_points=s.n_points,hudSpeed=w.speed_knots,obstructed=s.obstructed,
                 gear=c.telegraph,rudder=s.rudder_fraction,yaw=s.yaw_rate_deg_s,power=s.engine_power,
                 enginePreviousGear=s.engine_previous_gear,down=s.engine_downshift,courseSlip=s.course_slip_deg,
                 turnDrag=s.turn_drag_fraction,cruising=s.engine_cruising)
        # The smoke allows one stationary passive opponent; the execution guard
        # still checks ALL currently visible ships on both branches.
        if f.get('visible_torpedoes'):raise ValueError('torpedoes incompatible with passive smoke')
        enemies=[dict(id=str(v.entity_id),x=(v.map_xy[0]-.5)*self.map['widthKm'],n=(.5-v.map_xy[1])*self.map['heightKm'],
                      h=v.heading_degrees or 0,speed=0,active=True,kind=v.kind)
                 for v in w.ships if not v.own and v.alive and v.map_xy is not None]
        packet=dict(forcedTrainingRoute=True,battleType='TrainingBattle',scenario=SCENARIO,mapName=MAP,battleId=w.source_session+'/'+str(w.battle_serial),
                    sequence=w.sequence,gameClock=w.game_clock,own=own,enemies=enemies,applied=dict(gear=c.telegraph,rudder=c.rudder))
        packet['steeringSafetyContext']=steering_context(w,f,s,self.model.parameters,self.map,[],game)
        if self.route is None:
            packet.update(bundle=self.bundle,map=self.map)
            if self.terrain_trial:packet.update(terrainTrial=self.plan['terrain_trial'],geometry=self.receipt['frozen_map_identity'])
        proposal=self.worker.request(packet)
        if 'error' in proposal:raise ValueError(proposal['error'])
        if self.route is None:self.route=proposal['binding']
        self.indices.add(proposal['index'])
        ctrl=proposal['execution']['steeringProposal'];desired=Controls(ctrl['gear'],ctrl['rudder'])
        result=dict(sequence=w.sequence,route_index=proposal['index'],goal=proposal['goal'],minimum=proposal['minimum'],
                    observed=asdict(c),desired=asdict(desired),pose=own,input=None)
        if self.terrain_trial:
            result.update(estimated_speed_knots=s.speed_knots,hud_speed_knots=w.speed_knots,terrain_guard=proposal['terrainGuard'],
                          terrain_recovery=proposal['terrainRecovery'])
        if not self.terrain_trial and proposal['minimum']<=1.5:raise SmokeClearanceLost('smoke candidate clearance <=1.5 km')
        now=self.clock()
        if now>=self.gate.navigation_cutoff or w.age_seconds+now-tick>.75:return result
        self.gate.accept(dict(foundation={'proposal':proposal},navigation={'control':asdict(desired)},focus_id=None))
        key=self.feedback.preview_key(c,desired,w.sequence,now)
        if key and now-self.gate.last_navigation_input>=navigation_interval(key):
            guard=validate_navigation(w,f,s,desired,self.model.parameters,self.map,[],game+now-tick,dynamics=self.model)
            guard=authorize_ranked_terrain_choice(guard,proposal['execution'].get('platformSafety'))
            mins=[v['metrics']['map_clearance_km'] for v in guard['trajectories']]
            result['guard_allowed']=guard['allowed'];result['guard_minimum']=min(mins) if mins else None
            if guard['allowed'] and mins and (self.terrain_trial or min(mins)>1.5) and self.clock()<self.gate.navigation_cutoff:
                self.gate.authorize_navigation(key,guard)
                self.io.key_pulse(key)
                self.feedback.submitted(key,c,desired,w.sequence,self.gate.last_navigation_input)
                result['input']=key
        return result

    def stop_step(self,w,f):
        self.frame_check(w,f);mono=self.clock();game=w.game_clock+w.age_seconds
        if self.recovery is None:
            self.recovery=StopRecovery.from_observation(w,f,authorized=True,now_game=game,now_monotonic=mono,
                duration_seconds=120,max_key_inputs=12,clock=self.clock,stop_requested=lambda:False,
                pending_command=self.feedback.pending_command(),island_training_scenario=SCENARIO)
        return self.recovery.step(w,f,self.raw,now_game=game,now_monotonic=mono)

def terrain_evidence(rows):
    fast=[r for r in rows if r.get('terrain_recovery') and r.get('estimated_speed_knots',0)>17]
    fallback=[r for r in fast if (r['terrain_guard'] or {}).get('candidateCount') is not None]
    enumerated=[r for r in fast if ((r['terrain_guard'] or {}).get('eligibleForwardTurns') or 0)>0]
    reverse=[r['sequence'] for r in fallback if r['desired']['telegraph']<0]
    bad=[r['sequence'] for r in enumerated if not confirms_forward(r)]
    return dict(fast_frames=len(fast),fallback_frames=len(fallback),fallback_reverse_frames=reverse,
                enumerated_frames=[r['sequence'] for r in enumerated],invalid_forward_frames=bad,
                passed=bool(enumerated) and not (reverse or bad))


def confirms_forward(row):
    ranked=row['terrain_guard'].get('rankedForward') or []
    return (row['desired']['telegraph']>0 and bool(ranked) and ranked[0]['gear']==row['desired']['telegraph']
            and ranked[0]['turn']>0 and ranked[0]['minClear']==row['terrain_guard']['projectedClearanceKm'])


def live(plan_path,approved):
    plan=read(plan_path)
    if len(approved)!=64 or sha(plan_path)!=approved or plan['work_package'] not in ('WP2b-H','WP2b'):raise ValueError('approved frozen plan required')
    for name,digest in plan['source_hashes'].items():
        if sha(ROOT/name)!=digest:raise ValueError('source binding changed: '+name)
    lock=read(ROOT/'output/wp-reports/desktop.lock')
    cid=plan['capture_id']
    if lock.get('owner')!='codex-live' or lock.get('capture_id')!=cid:raise ValueError('owned desktop lock required')
    paused=read(SOURCE/'paused-status.json')
    if (not (SOURCE/'pause.json').exists() or paused.get('state')!='paused' or
            paused.get('loaded_source_sha256')!=plan['probe_source_sha256'] or sha(SOURCE/'Main.py')!=plan['probe_source_sha256']):
        raise ValueError('paused approved probe required')
    folder=ROOT/'evidence/telemetry/trials'/cid
    folder.mkdir(exist_ok=False)
    write(folder/'plan.json',plan);write(folder/'initial-pause-receipt.json',paused)
    raw=BoundedInput(Win32Backend(WindowBinding(**read(ROOT/'evidence/live-window.json')),stop_on_escape=True))
    worker=IslandWorker(folder,candidate_hash=plan['candidate_source_sha256'] if plan['work_package']=='WP2b' else None);builder=WorldBuilder(static_maps=load_default_static_maps());runner=None
    contact=ContactLatch()
    failure=None;recovery_report=None;started=time.monotonic();last=None;last_read=None
    try:
        raw.check()
        config=read(ROOT/'sandbox/TelemetryProbe/fields.json')
        config.update(next_battle_fields(paused,cid),revision=cid,wait_for_battle_shown=True,
                      enable_projection_queries=False,enable_fast_projection=False,capture_feedback_events=False,
                      include_projection_map_positions=True,record_battle_journal=True,capture_limits=plan['capture_limits'])
        write(SOURCE/'fields.json',config);(SOURCE/'pause.json').unlink()
        with (folder/'route.jsonl').open('x',encoding='utf8') as stream:
            while time.monotonic()-started<plan['maximum_total_wall_seconds']:
                raw.check()
                if (SOURCE/'pause.json').exists():raise ValueError('probe paused')
                try:f=read(SOURCE/'snapshot.json')
                except (OSError,ValueError):
                    now=time.monotonic()
                    if (runner and now-last_read>.75) or (not runner and now-started>plan['wait_seconds']):
                        raise ValueError('fresh island observation unavailable')
                    time.sleep(.025);continue
                if (f.get('probe_sampling',{}).get('capture_limits') or {}).get('id')!=cid or not f.get('battle_started'):
                    if runner or time.monotonic()-started>plan['wait_seconds']:raise ValueError('active capture unavailable')
                    time.sleep(.04);continue
                if last==f['sequence']:
                    if (datetime.now(timezone.utc)-datetime.fromisoformat(f['utc']).replace(tzinfo=timezone.utc)).total_seconds()>.75:
                        raise ValueError('training frame stale')
                    time.sleep(.025);continue
                last=f['sequence'];last_read=time.monotonic();w=builder.build(f)
                if runner is None:
                    runner=IslandRun(plan,f,w,worker,raw)
                    write(folder/'actual-map.json',dict(report=runner.report,receipt=runner.receipt,public_map=runner.map))
                    ship=next(v for v in w.ships if v.own)
                    write(folder/'spawn.json',dict(sequence=w.sequence,map_xy=ship.map_xy,heading=ship.heading_degrees))
                disposition='active'
                control_time=time.monotonic()
                if runner.terrain_trial:
                    runner.frame_check(w,f)
                    hull=hull_frame(w,f,runner.map)
                    with (folder/'hull-clearance-live.jsonl').open('a',encoding='utf8') as diagnostics:
                        diagnostics.write(json.dumps(hull)+'\n')
                    if failure is None and runner.recovery is None:
                        visual=folder/'visual-contact.json'
                        observed,_=runner.observe_motion(w)
                        disposition=contact.inspect(w,f,control_time,runner.start+plan['active_seconds'],
                                                    read(visual) if visual.exists() else None,motion=observed)
                        if contact.latch or contact.outcome:
                            write(folder/'contact-handoff.json',dict(latch=contact.latch,outcome=contact.outcome))
                        if contact.outcome and contact.outcome['kind']=='confirmed_contact':
                            failure='confirmed contact: '+contact.outcome['reason']
                if (runner.recovery is not None or failure is not None or
                        control_time-runner.start>=plan['active_seconds']):
                    disposition='recover'
                try:
                    row=contact.dispatch(disposition,lambda:runner.step(w,f),lambda:runner.stop_step(w,f))
                    if disposition=='hold':
                        row.update(sequence=w.sequence,game_clock=w.game_clock,speed_knots=w.speed_knots,
                                   observed_controls=dict(telegraph=w.telegraph,rudder=w.rudder_command))
                    recovery_report=row.get('recovery')
                    if runner.route and not (folder/'actual-route.json').exists():write(folder/'actual-route.json',runner.route)
                except SmokeClearanceLost as err:
                    failure=str(err);raw.check();row=dict(error=failure,sequence=w.sequence)
                stream.write(json.dumps(row)+'\n');stream.flush()
                if recovery_report and recovery_report['stopped_observed']:break
            else:raise TimeoutError('overall smoke deadline')
    except Exception as err:
        failure='; '.join(filter(None,(failure,str(err))))
    finally:
        try:raw.stop()
        finally:
            write(SOURCE/'pause.json',dict(reason='island_smoke_finished',capture_id=cid))
            worker.close()
            write(folder/'summary.json',dict(failure=failure,indices=sorted(runner.indices) if runner else [],
                active_inputs=runner.gate.input_events if runner else [],recovery=runner.recovery.status() if runner and runner.recovery else None))
    deadline=time.monotonic()+5
    pause_receipt=None
    while time.monotonic()<deadline:
        try:q=read(SOURCE/'paused-status.json')
        except (OSError,ValueError):q={}
        if (q.get('capture_limits') or {}).get('id')==cid and q.get('state')=='paused' and q.get('sampling_active') is False:
            pause_receipt=q;write(folder/'end-pause-receipt.json',q);break
        time.sleep(.1)
    if not pause_receipt or pause_receipt.get('loaded_source_sha256')!=plan['probe_source_sha256']:
        failure=failure or 'matching end pause receipt unavailable'
    elif runner:
        archived=collect_probe_journal(SOURCE,folder,cid,runner.context)
        write(folder/'journal-verification.json',archived)
        if not archived.get('published_sample_coverage_verified'):failure=failure or 'journal coverage unverified'
    if not runner or runner.indices!={0,1} or not recovery_report or not recovery_report['stopped_observed']:
        failure=failure or 'incomplete route transition or stopped evidence'
    result=read(folder/'summary.json')
    result.update(failure=failure,passed=failure is None,pause_confirmed=pause_receipt is not None)
    write(folder/'summary.json',result)
    if plan['work_package']=='WP2b':
        trace=[json.loads(line) for line in (folder/'route.jsonl').read_text(encoding='utf8').splitlines()]
        cls=terrain_evidence(trace)
        result.update(terrain_evidence=cls,contact_latch=contact.latch,contact_outcome=contact.outcome)
        if contact.latch or contact.outcome:
            preceding_b=contact.latch['last_b'] if contact.latch else contact.last_b
            result['contact_trial_phase']='after_b' if preceding_b is not None else 'before_b_inconclusive'
            result['preceding_b_frame']=preceding_b
        if not cls['passed']:
            failure=failure or ('fallback reverse' if cls['fallback_reverse_frames'] else 'terrain trigger incomplete')
        result.update(passed=failure is None,failure=failure)
        write(folder/'summary.json',result)
    if failure:raise RuntimeError(failure)

if __name__=='__main__':
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--execute',action='store_true',required=True);ap.add_argument('--plan',type=Path,required=True)
    ap.add_argument('--approved-plan-sha256',required=True)
    args=ap.parse_args();live(args.plan,args.approved_plan_sha256)
