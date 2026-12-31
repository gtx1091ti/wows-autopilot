"""Exercise the actual two-axis helm, torpedo view and shot receipts. No game or OS input."""
import ast
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from math import degrees, radians
from pathlib import Path
from types import SimpleNamespace as NS
from unittest import TestCase

from wows_autopilot.duty_plan import COOP_SOURCE
from tests import test_navigation_validation as nav
from tests.test_destroyer_observer import Components, Entity
from tests.test_windows_input import Clock, FakeBackend
from tests.test_knife_duty import FULL, sea, contact, mounts, boat, ANCHOR, OBJECTIVE
from wows_autopilot.control_rollout import Controls
from wows_autopilot.fleet_motion import hull_capsule
from wows_autopilot.knife_director import KnifeDirector
from wows_autopilot.knife_geometry import centre, difference, unit
from wows_autopilot.knife_observation import ContactHistory
from wows_autopilot.knife_tracker import HullTracker
from wows_autopilot.knife_view import KnifeView, fast_read
from wows_autopilot.navigation_validation import hull_gap, validate_navigation
from wows_autopilot.ship_identity import KLEBER_FAMILY, KLEBER_CLR, KLEBER_TE, KLEBER, MARCEAU, LIBERTAD, SCHLIEFFEN
from wows_autopilot.training_execution import TrainingExecutionGate
from wows_autopilot.training_profile import ASYMMETRIC
from wows_autopilot.training_scope import BoundedTrainingScope
from wows_autopilot.windows_input import BoundedInput

ROOT=Path(__file__).resolve().parents[1]
WALL=datetime(2026,12,21,tzinfo=timezone.utc)
SCALE=.001146389311797651


def marker(p):
    return (p.x/40.,1.-p.north/40.)


def native(p):
    return dict(x=(p.x-20.)/.03,z=(p.north-20.)/.03)


def lens(kit, state, targets, at, cam, slot, lock, tubes, cmd=FULL):
    """Probe data from synthetic surface contacts. Radians, HUD coords and native metres are distinct."""
    location=centre(state)
    def ship(r):
        return dict(id=r.id,x=marker(r.pos)[0],y=marker(r.pos)[1],heading=radians(r.heading),
                    distance=(r.pos-location).norm(),flags=4 if r.id==lock else 0)
    guns=[]
    for part,r in zip(kit.weapons,tubes):
        guns.append(dict(type=2,index=part.index,id=256*part.index+2,x=part.hud[0],y=part.hud[1],
            yaw=radians(r.yaw),state=r.state,status=r.status,
            marker=dict(rotated=r.aligned,unreachable=False,invalid=False)))
    bases=[dict(currentHP=r.hp,position=native(location+r.offset.rotated(state.heading_deg))) for r in tubes]
    return dict(owner=1,parameter=kit.parameter,position=native(location),
        home=[*marker(location),radians(state.heading_deg)],slot=slot,ammo=kit.ammo,
        modules=bases,guns=guns,targets=[ship(r) for r in targets],controls=[
            dict(type=0,state=cmd.telegraph,value=state.speed_knots),
            dict(type=1,state=cmd.rudder,value=radians(state.rudder_fraction*30.))],
        camera=dict(observedShipId=66,observing=False,isTactical=False,isAnimating=False,
                    isBinocular=False,yaw=radians(cam)))


def full(kit, snapshot, sequence, now, info, targets):
    q=snapshot
    owner=replace(nav.ship(),kind='Destroyer',heading_degrees=degrees(q['home'][2]),
                  parameter_id=kit.parameter,map_xy=q['home'][:2],native_xz=tuple(q['position'].values()))
    enemies=[replace(nav.ship(t.id,own=False,team=2,xy=marker(t.pos),heading=t.heading,
                       velocity=(t.velocity.x/40.,-t.velocity.north/40.)),kind=t.kind,
                       parameter_id=t.parameter,distance_km=(t.pos-ANCHOR).norm()) for t in targets]
    world=replace(nav.world(owner,others=enemies,width=40,height=40,gear=4,speed=q['controls'][0]['value']),
                  map_name=info['mapName'],mode=info['scenario'],sequence=sequence,game_clock=now)
    rows=dict(camera=[dict(data=q['camera'])],battleInfo=[dict(data=info)],
              selfVehicle=[dict(entity_id=1,data=dict(weapon_controller=dict(selectedWeapon=q['slot'])))],
              gun=[dict(entity_id=i,data=g) for i,g in enumerate(q['guns'])],
              gunTarget=[dict(entity_id=i,data=g['marker']) for i,g in enumerate(q['guns'])])
    frame=nav.frame(world)
    frame.update(game_version='15,10,0,13699633',
        probe_sampling=dict(capture_limits=dict(id='knife',purpose=ASYMMETRIC,wall_seconds=2100,samples=4200)),
        own_ship=dict(uiId=1,teamId=1,alive=True,health=dict(health=76100.,maxHealth=76100.),
            parameter_binding=dict(parameter_id=kit.parameter),status=dict(vehicle_id=66),
            position=q['position'],torpedo_modules=q['modules'],
            fire_control=dict(selected_ammo_ids=dict(torpedoes=kit.ammo))),
        visible_ships=[dict(uiId=t.id,teamId=2,alive=True) for t in targets],
        components={'global':rows,'visible_entities':{
            str(t['id']):dict(distance=dict(distanceToShip=t['distance']),target=dict(flags=t['flags']))
            for t in q['targets']}})
    return world,frame


def packet(snapshot,world,at,tick):
    return dict(capture_id='knife',session=world.source_session,battle_serial=world.battle_serial,
        gameplay_inputs=False,game_clock=at,source_frame=world.sequence,projection_tick=tick,
        utc=(WALL+timedelta(seconds=at)).isoformat(),knife=snapshot)


def permitted(info, pid, **extra):
    opts=dict(profile=ASYMMETRIC,capture_purpose=ASYMMETRIC,battle_binding=info,map_name=info['mapName'],
        start_monotonic=10.,duration_seconds=1200,build='13699633',own_parameter_id=pid,
        capture_id='knife',session='session',battle_serial=1,own_entity_id=1,max_navigation_inputs=1800,
        allowed_actions=('navigation','camera','torpedo_trial','weapon_selection'))
    return BoundedTrainingScope(**dict(opts,**extra))


def info(coop):
    return dict(mapName='IDS_SPACES/15_NE_NORTH',isReplayPlaying=False,
        battleTypeGameParamsId=0 if coop else 4266503088,
        battleType='CooperativeBattle' if coop else 'EventBattle',
        scenario='domination_3point' if coop else 'asymm_2point_coop',
        source=COOP_SOURCE if coop else 'local_GameParams_asymmetric_mode_map_scenario')


class ProbeTests(TestCase):
    @classmethod
    def setUpClass(cls):
        path=ROOT/'sandbox/TelemetryProbe/Main.py'
        tree=ast.parse(path.read_text(encoding='utf-8-sig'))
        tree.body=[f for f in tree.body if isinstance(f,ast.FunctionDef) and
                   f.name in ('fields','knife_snapshot','knife_source') or
                   isinstance(f,ast.Assign) and any(isinstance(t,ast.Name) and t.id=='KNIFE_DUTY_IDS' for t in f.targets)]
        cls.probe=compile(tree,str(path),'exec')

    def setUp(self):
        self.model,self.kit,self.own=boat()
        self.targets=[contact(22)]
        self.data=lens(self.kit,self.own,self.targets,10.,20.,2,22,mounts(self.kit))
        self.world,self.frame=full(self.kit,self.data,8,10.,info(True),self.targets)
        self.g=dict(CAPTURE_LIMITS=[dict(purpose=ASYMMETRIC)],primitive=lambda x:x)
        exec(self.probe,self.g)

    def test_nearby_visible_ships_only_and_mode_cannot_leak(self):
        source=self.g['knife_source']
        frame=self.frame
        info_row=frame['components']['global']['battleInfo'][0]
        own=frame['own_ship']['parameter_binding']
        self.assertEqual(set(self.g['KNIFE_DUTY_IDS']),set(KLEBER_FAMILY))
        from wows_autopilot.ship_identity import KHABAROVSK,DELNY,BARBIANO
        for param in (*KLEBER_FAMILY,MARCEAU,KHABAROVSK,DELNY,BARBIANO):
            own['parameter_id']=param
            info_row['data']=info(False)
            self.assertEqual(source(frame),(1,param,{22}) if param in (MARCEAU,KHABAROVSK,DELNY) else None)
            info_row['data']=info(True)
            self.assertEqual(source(frame),None if param==BARBIANO else (1,param,{22}))
        own['parameter_id']=KLEBER
        frame['components']['visible_entities']['22']['distance']['distanceToShip']=5.1
        self.assertIsNone(source(frame))
        frame['components']['visible_entities']['22']['distance']['distanceToShip']=1.1
        frame['visible_ships'][0]['teamId']=1
        self.assertIsNone(source(frame))
        frame['visible_ships'][0]['teamId']=2
        frame['components']['global']['battleInfo'][0]['data']['isReplayPlaying']=True
        self.assertIsNone(source(frame))

    def test_capture_to_consumer_and_stale_sight_denial(self):
        x=self.data
        cell=NS(yaw=0.,position=NS(x=.5,y=.5))
        target=x['targets'][0]
        opponent=Entity(22,vehicle=NS(visibilityFlags=1,appearing=False),
            mapPosition=NS(yaw=target['heading'],position=NS(x=target['x'],y=target['y'])),
            health=NS(isAlive=True),distance=NS(distanceToShip=target['distance']),target=NS(flags=4))
        entities=dict(vehicle=[Entity(1,mapPosition=cell),opponent],
            selfVehicle=[Entity(1,weaponController=NS(selectedWeapon=2))],
            camera=[Entity(7,camera=NS(**x['camera']))],
            cruise=[Entity(20+i,cruise=NS(**c,jammed=False)) for i,c in enumerate(x['controls'])],
            gun=[Entity(i,gun=NS(**g)) for i,g in enumerate(x['guns'])],
            gunTarget=[Entity(i,gunTarget=NS(**g['marker'])) for i,g in enumerate(x['guns'])])
        owner=NS(uiId=1,teamId=1,isAlive=lambda:True,getPosition=lambda:NS(**x['position']),
                 getTorpedoesModulesState=lambda:[NS(currentHP=m['currentHP'],position=NS(**m['position']))
                                                 for m in x['modules']])
        other=NS(uiId=22,teamId=2,isAlive=lambda:True)
        self.g.update(constants=NS(UiComponents=Components()),dataHub=NS(getEntityCollections=entities.get),
                 battle=NS(getSelfPlayerShip=lambda:owner,getAllShips=lambda:[owner,other],
                           getSelectedAmmoId=lambda n:x['ammo'] if n==2 else None))
        source=self.g['knife_source'](self.frame)
        shot=self.g['knife_snapshot'](source)
        msg=packet(shot,self.world,10.,1)
        def read(data,delay=0.):
            return fast_read(data,self.world,self.frame,self.model,self.own,self.kit,'knife',10.+delay,
                             HullTracker(),ContactHistory(),WALL+timedelta(seconds=10.+delay))
        sight=read(msg)
        self.assertEqual(sight.locked,{22})
        self.assertEqual(len(sight.racks),4)
        self.assertIsNone(read(msg,.2))
        self.assertIsNone(read(dict(msg,session='previous')))
        self.assertIsNone(read(dict(msg,source_frame=7)))
        self.assertIsNone(read(dict(msg,knife=dict(shot,owner=9))))
        self.assertIsNone(read(dict(msg,knife=dict(shot,camera=dict(x['camera'],isBinocular=True)))))
        opponent['vehicle'].appearing=True
        self.assertFalse(read(dict(msg,knife=self.g['knife_snapshot'](source))).tracks)

    def test_only_committed_enemy_can_be_excluded_from_clearance(self):
        model=self.model
        state=replace(self.own,speed_knots=0.,engine_power=0.,engine_previous_gear=0)
        mine=replace(nav.ship(),kind='Destroyer',parameter_id=KLEBER)
        target=replace(nav.ship(3,own=False,team=2,xy=(.5,.48),heading=180),parameter_id=LIBERTAD)
        ally=replace(target,entity_id=4,team_id=1,map_xy=(.5,.47))
        def check(*others,ram=None,me=mine):
            world=nav.world(me,others=others,width=40,height=40,speed=0.,gear=0)
            return validate_navigation(world,nav.frame(world),state,FULL,model.parameters,
                                       nav.arena(40,40),[],100.,dynamics=model,ram_target=ram)
        self.assertFalse(check(target)['allowed'])
        self.assertTrue(check(target,ram=3)['allowed'])
        result=check(target,ally,ram=3)
        self.assertFalse(result['allowed'])
        self.assertTrue(any(h.get('id')==4 for h in result['hazards']))
        self.assertEqual(result['intentional_enemy_contact'],3)
        self.assertFalse(check(target,ally,ram=4)['allowed'])
        self.assertFalse(check(target,replace(ally,team_id=2),ram=3)['allowed'])
        self.assertFalse(check(replace(target,alive=False),ram=3)['allowed'])
        self.assertFalse(check(target,ram=3,me=replace(mine,parameter_id=SCHLIEFFEN))['allowed'])

    def test_scope_rejects_arty_and_wrong_mode(self):
        permitted(info(True),KLEBER)
        with self.assertRaises(ValueError):
            permitted(info(False),KLEBER)
        with self.assertRaises(ValueError):
            permitted(info(True),KLEBER,allowed_actions=('navigation','camera','fire'),
                      max_fire_events=1,max_clicks=1,fire_modes=('single',))

def trace_lanes(kit,q,ship,cmd,tube,model):
    # Check the real camera-selected bearing against each moving, oriented
    # rectangle by intersecting its two slab intervals with the track.
    from wows_autopilot.knife_fire import timing
    from wows_autopilot.knife_geometry import origin
    out=[]
    for delay in (.13,.20,.27):
        pivot=origin(model.advance(ship,cmd,delay),tube.offset)
        travel=kit.reach/kit.speed
        count=0
        for i in range(3):
            launch=timing(kit,tube,i)[0]+delay-.20
            # Independent order from the three 75 knot recordings.
            # The first observed rail was on the clockwise side of the
            # bore, including left mounts 1 and 3. Do not call the solver.
            if kit.ammo==4282794832:
                transverse=(.007, -.0005, -.008)[i]
                bearing=tube.yaw+(1.2,0.,-1.2)[i]
            else:
                transverse=(.007,-.0005,-.008)[i]*tube.side
                bearing=tube.yaw+(1-i)*tube.fan[0]/3*tube.side
            centre0=pivot+unit(bearing+90.)*transverse-q.at(launch)
            velocity=unit(bearing)*kit.speed-q.velocity
            low=kit.arm
            high=travel
            for az,half in ((q.heading,q.length),(q.heading+90.,q.beam)):
                key=unit(az)
                a,b=centre0.dot(key),velocity.dot(key)
                if abs(b)<1.e-8:
                    if abs(a)>half:high=-1
                else:
                    left,right=sorted(((-half-a)/b,(half-a)/b))
                    low=max(low,left)
                    high=min(high,right)
            if low<=high:count+=1
        out.append(count)
    return out


class DutyCycleTests(TestCase):
    def exercise(self,pid,side,fast=False,opening=None,third=False,duel=None):
        model,kit,state=boat(pid)
        family=NS(base=NS(equipment=[]),proof=dict(learned_skills=[]),for_world=lambda w:(model,None))
        header=info(True)
        arena=dict(nav.arena(40.,40.),mapName=header['mapName'])
        director=KnifeDirector(ROOT,arena,motion_bundle=dict(identity=model.identity),
                               offline_terrain_report={'synthetic':True})
        director.configure(family)
        director.field_binding=NS(field=sea().field,source='field',observe=lambda *args:'field',
                                  contact=lambda *a,**k:None)
        view=KnifeView(director,1./SCALE)
        # Full duty lease and actual bounded input adapter, with no Windows backend.
        clock=Clock()
        clock.now=10.
        gate=TrainingExecutionGate(permitted(header,pid),clock=lambda:clock.now)
        backend=FakeBackend()
        io=gate.wrap(BoundedInput(backend,lambda:clock.now,clock.sleep))
        runtime=NS(training_gate=gate,capture_id='knife',_operator_helm_only=False,input_handoff=None,
                   _current_sample=lambda k:True,_torpedo_clicks_left=lambda:40,
                   events=[],_motion_sample=None)
        kind,opponent,kn=('Destroyer',KLEBER,55.) if fast else ('Battleship',LIBERTAD,30.)
        cross,near,far=opening or (.91,4.,8.)
        incoming=(contact(22,side*cross,near,kn=kn,kind=kind,pid=opponent),
                  contact(33,-side*cross,far,kn=kn,kind=kind,pid=opponent))
        scheduled=[]
        if duel=='protected':
            incoming=(contact(22,-side,3.5,kn=25.,pid=4276041424),)
        if duel=='crossed':
            incoming=(contact(22,side*.95,(16-.95**2)**.5,kn=25.),
                      contact(33,-side*.3,-.91**.5,kn=25.))
        shot_times=[]
        # Everyone stays alive even after the first salvo. This tests total misses.
        # This trailing ship is moving north, toward the same area. It is
        # not retreating south. Keep that distinct three-ship scenario.
        parallel=contact(44,-1.7,-1.,angle=0.,kn=42.)
        next_battleship=contact(55,.3,12.)
        cmd=FULL
        cam=0.
        slot=0
        last=0
        pending=None
        status={}
        fired=[]
        coverage=[]
        avoiding=False
        tracker=[]
        yaw={m.key:state.heading_deg+m.side*45 for m in kit.weapons}
        selected=None
        lock=22
        dt=.04
        for tick in range(2700):
            t=tick*dt
            if scheduled and scheduled[0][0]<=t:
                cmd=scheduled.pop(0)[1]
            if duel=='crossed' and len(status)==2:
                break
            now=100.+t
            clock.now=max(clock.now,10.+t)
            tracks=(*incoming,parallel) if third else incoming
            if fast and t>=30.:
                tracks=(*tracks,next_battleship)
            targets=[replace(q,pos=q.at(t)) for q in tracks]
            if pending and t>=pending[0]:
                status[pending[1]]=3
                pending=None
            # Real per-rack angular rates and arcs. Flags follow the simulated
            # boresight. Arrival of the reload receipt is independent of lock.
            tubes=[]
            for r in mounts(kit,status,cam,state.heading_deg):
                prior=yaw[r.key]
                rel=r.side*difference(r.yaw,state.heading_deg)
                desired=state.heading_deg+r.side*max(r.sector[0],min(r.sector[1],rel))
                angle=prior+max(-r.dps*dt,min(r.dps*dt,difference(desired,prior)))
                yaw[r.key]=angle
                tubes.append(replace(r,yaw=angle%360.,aligned=abs(difference(r.yaw,angle))<.75))
            # Deliberately hold the old lock until the runtime requests transfer.
            snap=lens(kit,state,targets,now,cam,slot,lock,tubes,cmd)
            fresh=tick%12==0
            if fresh:
                runtime.world,runtime.frame=full(kit,snap,1+tick//12,now,header,targets)
                if duel:
                    health=97200. if duel=='protected' else 72000.
                    runtime.world=replace(runtime.world,ships=tuple(
                        replace(u,hp=health,max_hp=health) if not u.own else u
                        for u in runtime.world.ships))
                gate.observe(runtime.world,runtime.frame,90.+clock.now+.001,clock.now)
                strategy=director.observe(runtime.world,runtime.frame,state,cmd,None,OBJECTIVE,None)
                selected=strategy['focus_id']
                decision=runtime.decision=dict(focus_id=selected,foundation=strategy,
                    navigation=dict(control=strategy['suggested_controls']))
                gate.accept(decision)
                body=strategy['proposal']['strategy']['knife']
                if body['phase']=='pass' and body['guard']=='avoid_observed_hazard':
                    avoiding=True
                if body['phase']=='ram':
                    self.assertEqual(len(status),4)
                    self.assertIsNone(pending)
                    self.assertEqual(director.ram_target(decision,runtime.world),selected)
                    if duel=='protected':
                        break
                    if fast:
                        # Neither small ship is a deliberate ram target.
                        # No large contact is visible before t = 30 s.
                        self.assertGreaterEqual(t,30.)
                        self.assertEqual(selected,55)
                    if opening:
                        self.assertTrue(avoiding)
                        break
                    q=next(v for v in targets if v.id==selected)
                    gap=hull_gap(state.x,state.north,state.heading_deg,q.pos.x,q.pos.north,q.heading,
                                 hull_capsule(pid),hull_capsule(q.parameter))
                    if gap<=0:break
                else:
                    self.assertIsNone(director.ram_target(decision,runtime.world))
                    if not opening and not third and duel!='protected' and len(status)<4:
                        self.assertEqual(strategy['suggested_controls']['telegraph'],4)
                desired=Controls(**strategy['suggested_controls'])
                if duel:
                    from wows_autopilot.knife_navigation import _detent
                    self.assertGreater(state.speed_knots,0.)
                    self.assertEqual(selected,22)
                    scheduled.append((t+.24,Controls(_detent(cmd.telegraph,desired.telegraph),
                                                       _detent(cmd.rudder,desired.rudder))))
                else:
                    cmd=desired
            runtime._motion_sample=NS(state=state)
            ok=view.observe(runtime,packet(snap,runtime.world,now,tick+1),fresh,WALL+timedelta(seconds=now))
            self.assertTrue(ok,(tick,runtime.events[-1:]))
            if not director.salvos.snapshot().ram:
                view.tick_view(runtime,io,ok,fresh)
            for e in director.salvos.drain():
                tracker.append(e['kind'])
                if e['kind']=='knife_release_pending':
                    self.assertIsNone(pending)
                    key=e['racks'][0]
                    self.assertNotIn(key,status)
                    pending=t+(.24 if duel else .2),key
                    q=next(q for q in targets if q.id==e['target'])
                    tube=next(r for r in tubes if r.key==key)
                    counts=trace_lanes(kit,q,state,cmd,tube,model)
                    self.assertGreaterEqual(min(counts),2 if fast else 3)
                    coverage.append(counts[1])
                    shot_times.append(t)
                    if duel:
                        self.assertGreater((q.pos-centre(state)).dot(unit(state.heading_deg)),0.)
                    fired.append((e['target'],director.salvos.layout[key]))
            for action in backend.events[last:]:
                if action[0]=='move_relative':
                    cam=(cam+degrees(SCALE*action[1]))%360
                elif action==('key_down','x'):
                    self.assertNotEqual(lock,selected)
                    lock=selected
                elif action[0]=='key_down':
                    self.assertEqual(action[1],'3')
                    self.assertEqual(slot,0)
                    slot=2
            last=len(backend.events)
            state=model.advance(state,cmd,dt)
        else:
            self.fail((pid,side,fast,fired,runtime.events[-4:]))
        if duel=='crossed':
            self.assertEqual(fired,[(22,side)]*2)
            self.assertLess(shot_times[0],11.)
            self.assertFalse(director.salvos.snapshot().ram)
            self.assertEqual(len(status),2)
            return
        second=22 if duel=='protected' else 44 if third else 33
        self.assertEqual(fired,[(22,side)]*2+[(second,-side)]*2)
        self.assertEqual(coverage,[3,3,3,3])
        self.assertEqual(tracker,['knife_release_pending','knife_reload_confirmed']*4+['knife_all_spent'])
        self.assertEqual(gate.scope.budget['reserved']['torpedo_clicks'],4)
        self.assertTrue(director.salvos.snapshot().ram)
        self.assertEqual(gate.scope.budget['reserved']['fire_events'],0)
        self.assertEqual(sum(e[0]=='mouse_down' for e in backend.events),4)
        self.assertEqual(backend.events.count(('key_down','x')),0 if duel else 1)

    def test_protected_bow_two_banks_before_crossing(self):
        self.exercise(KLEBER,-1,duel='protected')
        self.exercise(KLEBER,1,duel='protected')

    def test_no_time_wasted_turning_to_reload_passed_enemy(self):
        self.exercise(KLEBER,1,duel='crossed')
        self.exercise(KLEBER,-1,duel='crossed')

    def test_kleber_variants_starboard_port_then_contact(self):
        self.exercise(KLEBER_CLR,1)
        self.exercise(KLEBER_TE,1)

    def test_kleber_port_starboard_then_contact(self):
        self.exercise(KLEBER,-1)

    def test_opposite_bank_takes_the_cheaper_overtaking_pass(self):
        self.exercise(KLEBER,1,third=True)

    def test_mirrored_dual_bank_run_keeps_ship_moving(self):
        self.exercise(KLEBER,1)
        self.exercise(KLEBER_CLR,-1)

    def test_course_correction_does_not_blind_the_next_side(self):
        # At .30 km the two oriented capsules already have a safe
        # natural passage. .18 km actually requires a course correction.
        self.exercise(KLEBER_CLR,1,opening=(.18,2.,6.))

    def test_fast_targets_require_releasing_before_the_angular_limit(self):
        self.exercise(KLEBER_CLR,1,fast=True)
        self.exercise(KLEBER,-1,fast=True)
