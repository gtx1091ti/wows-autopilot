import json, unittest
from pathlib import Path
from wows_autopilot.fleet_motion import resolve, from_frame, reference_equivalent, catalogue, prior
from wows_autopilot.control_rollout import MotionState, Controls

SCH=4074714928
LIB=4284429648
NAP=3760109296
BLACK=3676223216
LAT=3539908432
DARING=4179507152
STEER='PCM025_SteeringGear_Mod_II'
HEAVY='PCM035_SteeringGear_Mod_III'
ENGINE='PCM024_Engine_Mod_II'
FLAG='PCEF005_SM_SignalFlag'


def frame(ship,mods,signals=(),boost=False):
    return dict(game_version='15,11,0,13699633',own_ship=dict(
        parameter_binding=dict(parameter_id=ship),
        consumables=[dict(icon='PCY015_SpeedBoosterPremium',currentState=3 if boost else 4)],
        loadout=dict(modernizations=[dict(iconPath='url:../modernization_icons/icon_modernization_'+m+'.png') for m in mods],
                     signals=[dict(iconPath='url:../signal_flags/'+s+'.png',id=catalogue()['equipment'][s]['id']) for s in signals])))


class FleetMotionTests(unittest.TestCase):
    def test_equipment_combinations_are_physical(self):
        for ship,extra in [(LIB,ENGINE),(DARING,ENGINE),(SCH,HEAVY),(LIB,HEAVY)]:
            with self.assertRaisesRegex(ValueError,'incompatible'):
                resolve(ship,[extra])
        for items in ([STEER,ENGINE],[STEER,STEER],[FLAG,FLAG]):
            with self.assertRaises(ValueError):resolve(NAP,items)
        a=resolve(NAP).inputs()
        for items,factor in (([STEER],.8),([HEAVY],.6),([STEER,HEAVY],.48),([ENGINE,HEAVY],.6)):
            b=resolve(NAP,items).inputs()
            self.assertAlmostEqual(b.actuator['center_to_full_seconds'],a.actuator['center_to_full_seconds']*factor)
            self.assertAlmostEqual(b.propulsion.spool_forward,a.propulsion.spool_forward*(.5 if ENGINE in items else 1.))
            self.assertAlmostEqual(b.propulsion.boost_limit_forward,6 if ENGINE in items else 2.5)
        self.assertAlmostEqual(resolve(LIB).inputs().propulsion.boost_limit_forward,10.5)
        self.assertAlmostEqual(resolve(DARING).inputs().propulsion.boost_limit_forward,32.55)
        self.assertEqual(resolve(NAP).inputs(),resolve(BLACK).inputs())

    def test_observed_signals_engine_and_active_boost(self):
        active=from_frame(frame(LAT,[ENGINE],[FLAG],True)).inputs().propulsion
        inactive=from_frame(frame(LAT,[ENGINE],[FLAG])).inputs().propulsion
        self.assertAlmostEqual(active.max_forward,34.5*1.25)
        self.assertAlmostEqual(inactive.max_forward,34.5*1.05)
        self.assertEqual(active.boost_limit_forward,10.)
        self.assertEqual(inactive.boost_limit_forward,6.)
        self.assertEqual(active.boost_limit_reverse,12.)
        self.assertEqual(active.boost_reverse,4.)
        with self.assertRaises(ValueError):resolve(NAP,boost=True)
        f=frame(NAP,[],[FLAG]);f['own_ship']['loadout']['signals'][0]['id']+=1
        with self.assertRaisesRegex(ValueError,'signal'):from_frame(f)
        f=frame(SCH,[ENGINE]);f['own_ship']['loadout'].pop('modernizations')
        with self.assertRaisesRegex(ValueError,'modernizations'):from_frame(f)

    def test_ambiguous_hull_or_engine_cannot_be_inferred(self):
        ship,d=next((int(s),r) for s,r in catalogue()['ships'].items()
                    if r['group']=='upgradeable' and len(r['hull'])==2 and len(r['engine'])==1)
        with self.assertRaisesRegex(ValueError,'explicit hull'):resolve(ship)
        a,b=d['hull']
        unit=d['hull'][a]['units'][0]
        self.assertEqual(resolve(ship,units=[unit]).hull_name,a)
        with self.assertRaisesRegex(ValueError,'conflicting'):resolve(ship,units=[unit],hull=b)

    def test_equal_schlieffen_loadout_is_exact_reference(self):
        from wows_autopilot.fleet_motion import fleet_model,ROOT,REFERENCE_PATH
        from wows_autopilot.motion_runtime import load_shared_motion
        expected,bundle=load_shared_motion(ROOT,candidate_path=REFERENCE_PATH)
        for n in (SCH,3319740208):
            actual,export=fleet_model(resolve(n,[ENGINE]))
            self.assertEqual(export['kinematics'],bundle['kinematics'])
            self.assertEqual(actual.parameters,expected.parameters)
            self.assertEqual(export['identity']['ship_parameter_id'],n)
        changed,export=fleet_model(resolve(SCH,[STEER]))
        self.assertNotEqual(changed.parameters,expected.parameters)
        self.assertIsNone(changed.alternative_platform(Controls(3,2),15.))
        self.assertNotEqual(export['identity']['candidate_sha256'],bundle['identity']['candidate_sha256'])

    def test_speed_modifier_changes_only_the_full_ahead_turn_drag(self):
        from wows_autopilot.fleet_motion import fleet_model, replay_motion_model
        from wows_autopilot.fleet_response import full_power_turn_loss
        self.assertEqual(full_power_turn_loss(.204,'Cruiser',36.225,34.5),.204)
        self.assertEqual(full_power_turn_loss(.15,'Destroyer',50.,35.),.15)
        self.assertAlmostEqual(full_power_turn_loss(.245,'Battleship',35.4,30.),.257)
        self.assertAlmostEqual(full_power_turn_loss(.204,'Cruiser',46.,34.5),.239)
        for boosted in (False,True):
            c=resolve(LAT,[ENGINE,HEAVY,FLAG],boost=boosted)
            model,new=fleet_model(c)
            previous,old=fleet_model(c,legacy_turn_loss=True)
            self.assertEqual(previous.parameters,model.parameters)
            diff={k for k,v in new['kinematics'].items() if old['kinematics'][k]!=v}
            self.assertEqual(diff,{'full_ahead_turn_drag_loss'} if boosted else set())
            initial=MotionState(1.,2.,348.,29.,0.,0.,2.)
            for gear,rudder in ((4,0),(2,-2),(4,2)):
                a=b=initial
                for _ in range(60):
                    a=previous.advance(a,Controls(gear,rudder),.25)
                    b=model.advance(b,Controls(gear,rudder),.25)
                if boosted and (gear,rudder)==(4,2):
                    self.assertLess(b.speed_knots,a.speed_knots)
                else:self.assertEqual(a,b)
            for profile in (new,old):
                r=dict(profile['identity'],mobility=[None,None,boosted])
                self.assertEqual(replay_motion_model(r).kinematics,profile['kinematics'])
                with self.assertRaises(ValueError):
                    replay_motion_model(dict(r,candidate_sha256='0'*64))

    def test_cross_language_hold_helm_changes_and_reverse(self):
        import subprocess
        from dataclasses import asdict
        from wows_autopilot.fleet_motion import fleet_model,ROOT
        start=MotionState(1.,2.,348.,0.,0.,0.,0.)
        ticks=[[gear,rudder,.25] for gear,rudder,n in
               ((4,0,50),(4,2,60),(2,-1,42),(4,-2,55),(0,0,55),(-1,1,76),(3,2,75)) for _ in range(n)]
        for c in [resolve(LIB),resolve(NAP,[FLAG,ENGINE]),resolve(BLACK,[STEER,HEAVY]),
                  resolve(LAT,[HEAVY,FLAG],boost=True),resolve(DARING,[STEER]),resolve(SCH,[ENGINE])]:
            model,bundle=fleet_model(c)
            data=dict(bundle=bundle,cases=[dict(id=c.name,ticks=ticks,initial=asdict(start))])
            traces=json.loads(subprocess.check_output(['node','tools/check_shared_motion.cjs'],cwd=ROOT,
                                                      input=json.dumps(data).encode(),timeout=12))[0]
            s=start
            for j,(g,r,dt) in enumerate(ticks):
                s=model.advance(s,Controls(g,r),dt)
                for path in ('trace','board_trace'):
                    for k in ('x','north','heading_deg','speed_knots','rudder_fraction','yaw_rate_deg_s',
                              'engine_power','engine_previous_gear','turn_drag_fraction','course_slip_deg'):
                        self.assertAlmostEqual(getattr(s,k),traces[path][j][k],delta=1e-8,msg=(c.name,j,k,path))

    def test_relative_trajectory_replay_with_recorded_interventions(self):
        """No future gear acknowledgement, ship position or speed inside the forecast."""
        import math
        import statistics
        from wows_autopilot.fleet_motion import effective_config,fleet_model
        from tools.evaluate_fleet_trials import run
        path=Path(__file__).parent/'fixtures/fleet-trajectory-13699633.json'
        data=json.loads(path.read_bytes())
        self.assertEqual(len(data['battles']),6)
        self.assertEqual(sum(len(b['samples']) for b in data['battles']),204)
        for battle in data['battles']:
            c=resolve(battle['own'],battle['gear'])
            fleet=[];unadjusted=[]
            for row in battle['samples']:
                controls=[(0.,s,Controls(g,r)) for s,g,r in row['commands']]
                self.assertAlmostEqual(sum(a[1] for a in controls),30.,delta=1.)
                state=MotionState(0.,0.,*row['initial'])
                current=effective_config(c,row['mobility'])
                x,n,h,v=row['truth']
                for model,results in [(fleet_model(current)[0],fleet),(prior(c)[0],unadjusted)]:
                    pred=run(model,state,controls)
                    results.append((1000*math.hypot(pred.x-x,pred.north-n),abs((pred.heading_deg-h+180)%360-180),abs(pred.speed_knots-v)))
            metric=lambda r,k:statistics.median(a[k] for a in r)
            for k,limit in enumerate((40.,1.3,.55)):
                self.assertLess(metric(fleet,k),limit,(battle['own'],battle['program'],k))
            self.assertLess(metric(fleet,0),metric(unadjusted,0))
            self.assertLess(statistics.quantiles([a[0]for a in fleet],n=10,method='inclusive')[8],80.)

    def test_skill_never_becomes_a_permanent_libertad_modifier(self):
        from wows_autopilot.fleet_motion import bind_motion_profile,FleetModels
        from types import SimpleNamespace
        f=frame(LIB,[])
        f['own_ship'].update(uiId=9,mobility=dict(maxSpeed=dict(owner=9,currentValue=33.75)))
        modes=FleetModels(bind_motion_profile(f))
        start=modes.for_world(None)[0]
        end=modes.for_world(SimpleNamespace(mobility=(30.,13.571,False)))[0]
        self.assertAlmostEqual(start.parameters.propulsion.max_forward,33.75)
        self.assertAlmostEqual(end.parameters.propulsion.max_forward,30.)
        self.assertEqual(start.parameters.propulsion.boost_limit_forward,end.parameters.propulsion.boost_limit_forward)
        self.assertEqual(start.identity['installed_sha256'],end.identity['installed_sha256'])
        self.assertNotEqual(start.identity['configuration_sha256'],end.identity['configuration_sha256'])

    def test_native_replay_rotation_backup_preserves_both_generations(self):
        import tempfile
        from tools.run_fleet_motion_trial import preserve_native_replays
        with tempfile.TemporaryDirectory() as tmp:
            folder=Path(tmp)/'game';backup=Path(tmp)/'backups'
            folder.mkdir()
            active=folder/'temp.wowsreplay';active.write_bytes(b'live')
            completed=folder/'practice.wowsreplay';completed.write_bytes(b'prior')
            previous=preserve_native_replays(folder,backup)
            self.assertEqual(list(previous),[completed.name])
            completed.write_bytes(b'next')
            after=preserve_native_replays(folder,backup)
            self.assertEqual((backup/previous[completed.name]['copy']).read_bytes(),b'prior')
            self.assertEqual((backup/after[completed.name]['copy']).read_bytes(),b'next')
            self.assertEqual(len(list(backup.iterdir())),2)
