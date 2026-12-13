"""Full island training adapter, physical v8 simulation and in-memory input only."""
import copy,json,math,subprocess,tempfile,unittest
from datetime import datetime,timezone
from dataclasses import replace,asdict
from pathlib import Path
from tools.run_island_training import ROOT,MAP,SCENARIO,IslandRun,IslandWorker
from wows_autopilot.world_state import WorldBuilder
from wows_autopilot.static_map_dimensions import load_default_static_maps
from wows_autopilot.asymmetric_battle_plan import validate_bound_plan
from wows_autopilot.control_rollout import MotionState,Controls

class MemoryInput:
    def __init__(self):self.keys=[];self.controls=Controls(0,0);self.stopped=False
    def check(self):
        if self.stopped:raise RuntimeError('memory owner stopped')
    def key_pulse(self,key,duration=.06,*,before_press=None):
        self.check()
        if before_press:before_press()
        if key not in ('w','s','q','e'):raise AssertionError('non-navigation key')
        self.keys.append(key)
        c=self.controls
        self.controls=Controls(c.telegraph+(key=='w')-(key=='s'),c.rudder+(key=='e')-(key=='q'))
    def release_all(self):pass
    def stop(self):self.stopped=True

def exercise():
    frame=json.loads((ROOT/'evidence/telemetry/trials/asymmetric-battle-20261206T110517292028Z/asymmetric-bind-frame.json').read_bytes())
    info=frame['components']['global']['battleInfo'][0]['data']
    info.update(battleType='TrainingBattle',scenario=SCENARIO)
    # Exercise a training capture using the recorded geometry, not a claim
    # that the historical battle used this scenario or that this is its spawn.
    limits=dict(id='island-offline-test',wall_seconds=300,samples=600,purpose='moving_aim_lab',start_when='battle_active')
    frame['probe_sampling'].update(capture_limits=limits,capture_elapsed_wall_seconds=1)
    world=WorldBuilder(static_maps=load_default_static_maps()).build(frame,datetime.fromisoformat(frame['utc']).replace(tzinfo=timezone.utc))
    own=next(s for s in world.ships if s.own)
    roster=frame['roster_parameters'];team=frame['own_ship']['teamId']
    frame['roster_parameters']=[next(v for v in roster if v['ui_id']==world.own_id),next(v for v in roster if v['team_id']!=team)]
    plan=dict(capture_id=limits['id'],forcedTrainingRoute=True,capture_limits=limits,active_seconds=75,max_navigation_inputs=120)
    now=[100.]
    data=dict(errors=[],camera=0,fire=0)
    with tempfile.TemporaryDirectory() as td:
        worker=IslandWorker(Path(td));raw=MemoryInput()
        try:
            runner=IslandRun(plan,frame,world,worker,raw,clock=lambda:now[0])
            state=MotionState(own.map_xy[0]*48,(1-own.map_xy[1])*48,own.heading_degrees,0,0,0,0)
            recovery=None
            for i in range(390):
                t=i*.5;now[0]=100+t;seq=2+i;clock=world.game_clock+t
                c=raw.controls
                ship=replace(own,map_xy=(state.x/48,1-state.north/48),metric_xz_km=(state.x,state.north),heading_degrees=state.heading_deg)
                w=replace(world,sequence=seq,game_clock=clock,ships=(ship,),speed_knots=state.speed_knots,telegraph=c.telegraph,
                          rudder_command=c.rudder,rudder_radians=state.rudder_fraction*math.pi/6)
                f=copy.deepcopy(frame);f.update(sequence=seq,game_clock=clock);f['probe_sampling']['capture_elapsed_wall_seconds']=1+t
                for item in f['components']['global']['cruise']:
                    row=item['data']
                    if row['type']==0:row.update(state=c.telegraph,value=state.speed_knots)
                    if row['type']==1:row.update(state=c.rudder,value=w.rudder_radians)
                if t<75:
                    row=runner.step(w,f)
                    if i==0:
                        for action in ('camera','fire','secondary_lock','consumable'):
                            try:runner.gate.require(action)
                            except ValueError:pass
                            else:raise AssertionError('gate permitted '+action)
                        for field,bad in [('mapName','other-map'),('scenario','other-scenario'),('battleType','EventBattle')]:
                            wrong=copy.deepcopy(f);wrong['components']['global']['battleInfo'][0]['data'][field]=bad
                            try:runner.step(w,wrong)
                            except ValueError:pass
                            else:raise AssertionError('accepted wrong '+field)
                        data['spawn']=row['pose'];data['first_route']=runner.route
                    if row['route_index']==1 and 'switched_at' not in data:
                        p=runner.route['points'][0]
                        data['switched_at']=dict(seconds=t,sequence=seq,distance_km=math.hypot(row['pose']['x']-p['x'],row['pose']['n']-p['n']))
                    data['minimum_forecast_km']=min(data.get('minimum_forecast_km',float('inf')),row['minimum'])
                else:
                    recovery=runner.stop_step(w,f)
                    if recovery['stopped_observed']:break
                state=runner.model.advance(state,raw.controls,.5)
            data.update(active_keys=len(runner.gate.input_events),active_kinds=sorted(set(e['kind'] for e in runner.gate.input_events)),
                        recovery=recovery,keys=raw.keys)
            assert 'switched_at' in data and data['switched_at']['distance_km']<=.8
            assert recovery and recovery['stopped_observed'] and 0<data['active_keys']<=120
            assert data['active_kinds']==['navigation_key'] and len(raw.keys)==data['active_keys']+recovery['reserved_key_inputs']
        finally:worker.close()
    return data

class IslandHostTests(unittest.TestCase):
    def test_offline_smoke(self):exercise()

    def test_live_first_frame_omits_only_default_start_condition(self):
        from tools.run_island_training import check_capture_limits
        folder=ROOT/'evidence/telemetry/trials/island-host-smoke-20261207T002925Z'
        with (folder/'probe-journal-full.jsonl').open(encoding='utf8') as stream:
            frame=json.loads(next(stream))
        limits=json.loads((folder/'plan.json').read_bytes())['capture_limits']
        check_capture_limits(frame,limits)
        for key,value in [('start_when','visible_enemy'),('wall_seconds',301),('id','other'),
                          ('samples',601),('purpose','other'),('extra',True)]:
            changed=copy.deepcopy(frame);changed['probe_sampling']['capture_limits'][key]=value
            with self.assertRaises(ValueError):check_capture_limits(changed,limits)
    def test_normal_director_worker_rejects_training_route(self):
        request={'packet':{'forcedTrainingRoute':True},'now':1}
        proc=subprocess.run(['node','tools/director_training_worker.cjs'],cwd=ROOT,input=json.dumps(request)+'\n',
                            capture_output=True,text=True,timeout=10,check=True)
        self.assertIn('reserved for the island training host',json.loads(proc.stdout)['error'])

    def test_formal_rejects_route_even_if_disabled(self):
        with self.assertRaisesRegex(ValueError,'forced route'):validate_bound_plan({'forcedTrainingRoute':False},None)

if __name__=='__main__':
    from tools.run_island_training import write
    write(ROOT/'output/wp-reports/WP2b-H-offline.json',exercise())
