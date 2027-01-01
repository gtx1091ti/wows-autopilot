"""Read-only sandbox/record translation and archive evidence boundaries."""
from contextlib import ExitStack
import json
import os,stat
from pathlib import Path
import tempfile
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

from wows_autopilot.battle_status import BattleSandbox
from wows_autopilot.battle_archive import snapshot_sources, finalize_archive, verify_archive
from tools import build_sandbox_replay as replay_tool
from tools import serve_battle_status as status_server

ROOT = Path(__file__).resolve().parents[1]
TEMP_ROOT = ROOT/'output'


class BattleSandboxEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.patches = ExitStack()
        self.addCleanup(self.patches.close)
        self.patches.enter_context(patch('wows_autopilot.battle_status.ship_names', return_value={1:'Own',2:'Enemy',3:'Unseen'}))
        self.patches.enter_context(patch('wows_autopilot.battle_status.MapVisualizationAssets',
            return_value=NS(resolve=lambda *a, **k: {'available':False,'reason':'synthetic test map'})))

    def world(self, sequence=10, *, enemy=True, session='session', battle=1, clock=None):
        own = NS(entity_id=1, own=True, team_id=0, parameter_id=1, kind='Battleship', alive=True,
                 hp=100., max_hp=100., map_xy=(.5,.5), heading_degrees=0., metric_xz_km=(24.,18.), distance_km=0.)
        target = NS(entity_id=2, own=False, team_id=1, parameter_id=2, kind='Battleship', alive=True,
                    hp=80., max_hp=100., map_xy=(.6,.25), heading_degrees=180., metric_xz_km=(28.8,27.), distance_km=10.)
        return NS(source_session=session, battle_serial=battle, sequence=sequence,
                  game_clock=100.+sequence if clock is None else clock, ships=[own,target] if enemy else [own],
                  own_id=1, map_name='synthetic-48x36', mode='TrainingBattle', map_width_km=48., map_height_km=36.,
                  speed_knots=12., telegraph=2, rudder_command=0)

    def frame(self, sequence=10):
        return {'sequence':sequence,'game_clock':100.+sequence,
                'utc':'2026-12-05 12:00:%02d.000000'%sequence,
                'components':{'global':{'battleInfo':[{'data':{'scenario':'ST_Test'}}],
                    'capturePoint':[{'data':{'id':4,'label':'A','active':True,'map_position':{'position':{'x':.4,'y':.3}}}}]}},
                'roster_parameters':[{'ui_id':1,'team_id':0,'binding':{'parameter_id':1}},
                                     {'ui_id':2,'team_id':1,'binding':{'parameter_id':2}},
                                     {'ui_id':3,'team_id':1,'binding':{'parameter_id':3}}]}

    def proposal(self):
        return {'battleId':'session/1','sourceSequence':8,'issuedAt':108.,'expiresAt':109.5,
                'strategy':{'mode':'sustain_duel','reason':'effective_intervention_remains_limited',
                            'navigation':{'route':[{'x':0.,'n':0.},{'x':24.,'n':18.}]}},
                'tactical':{'side':1,'angle':38.,'gear':2},
                'execution':{'fireTarget':'2','steeringProposal':{'gear':2,'rudder':0}}}

    def test_delayed_battery_snapshot_preserves_the_actual_mounts_and_lock_separately(self):
        from wows_autopilot.director_training_bridge import planning_battery_sample
        p=self.proposal()
        packet={'sequence':8,'trainedBattery':{'sourceSequence':8,'alignedMounts':[0],'target':'3'},
                'bank':[dict(yaw=-156.568,readyAt=116.34,reloadSeconds=22.2,available=True),
                        dict(yaw=38.71,readyAt=109.,reloadSeconds=21.3,available=False)]}
        board=BattleSandbox()
        sample=planning_battery_sample(packet)
        self.assertEqual(sample,dict(source=8,trained='3',mounts=[[-156.568,116.34,22.2,True],[38.71,109.,21.3,False]]))
        p['diagnostics']={'planningBattery':sample}
        r=board.update('test',p,self.world(),self.frame(),{})
        self.assertEqual(r['planning_battery']['trained'],'3')
        self.assertEqual(r['target_id'],'2')
        self.assertEqual(r['decision_source']['sourceSequence'],8)
        self.assertEqual(r['source_frame'],10)
        p['sourceSequence']=9
        self.assertNotIn('planning_battery',board.update('test',p,self.world(),self.frame(),{}))
        del p['diagnostics']
        self.assertNotIn('planning_battery',board.update('test',p,self.world(),self.frame(),{}))
        packet['trainedBattery']['sourceSequence']=7
        self.assertIsNone(planning_battery_sample(packet)['trained'])
        packet['bank'][0]['readyAt']=float('nan')
        self.assertIsNone(planning_battery_sample(packet))

    def test_watch_torpedo_and_camera_evidence_survive_target_loss(self):
        from math import pi
        board=BattleSandbox();world=self.world(enemy=False);world.native_unit_km=.03
        frame=self.frame();proposal=self.proposal()
        proposal['execution']['fireTarget']=None
        proposal['strategy'].update(watchBearing={'heading':270,'source':'last_seen'},
            torpedoMobility={'reason':'already_manoeuvring'})
        frame['components']['global'].update(camera=[{'data':{'yaw':-pi/2,'isBinocular':False}}],
            gun=[{'entity_id':8,'data':{'type':0,'index':0,'yaw':pi}}],
            gunTarget=[{'entity_id':8,'data':{'rotated':True}}],
            battleTimer=[{'data':{'battleTime':0}}])
        frame['visible_torpedoes']=[{'uiId':5,'shotId':9,'ownerTeamId':1,'position':{'x':10,'z':12}}]
        snapshot=board.update('capture',proposal,world,frame,{})
        self.assertEqual(snapshot['aim_view'],{'cam':270,'bino':False,'guns':[[180,0]]})
        self.assertEqual(snapshot['battle_time'],0)
        self.assertEqual(snapshot['watch_bearing']['source'],'last_seen')
        self.assertEqual(snapshot['torpedo_mobility']['reason'],'already_manoeuvring')
        self.assertEqual(snapshot['sandbox']['torpedoes']['5:9']['team'],'enemy')
        self.assertIsNone(snapshot['target_id'])

    def test_raw_height_preserves_zero_and_missing_values(self):
        board=BattleSandbox()
        for value,expected in [(None,None),(0,0),(.0018256,.0018256),(float('nan'),None)]:
            frame=self.frame()
            frame.setdefault('own_ship',{})['position']={'y':value}
            result=board.update('capture',self.proposal(),self.world(),frame,{})
            self.assertEqual(result['own_position_y_raw'],expected)

    def test_veto_displays_latched_controls_only_with_matching_no_pending_evidence(self):
        board=BattleSandbox()
        v={'allowed':False,'source_sequence':10,'validation_game_clock':110.1,
           'observed_controls':{'telegraph':4,'rudder':0},'confirmed_controls_projection':[
               dict(x=24,north=18,seconds=0,heading_degrees=0,speed_knots=27,rudder_fraction=0,yaw_rate_deg_s=0)]}
        nav={'latest_execution_validation':v,'confirmed_hold_forecast':True}
        def paths():
            return board.update('capture',self.proposal(),self.world(),self.frame(),{'navigation':nav})['sandbox']['predicted_paths']
        self.assertEqual(paths()[0]['controls'],v['observed_controls'])
        nav['confirmed_hold_forecast']=False
        self.assertEqual(paths(),[])
        nav['confirmed_hold_forecast']=True
        v['source_sequence']=9
        self.assertEqual(paths(),[])

    def test_heading_prediction_is_scoped_to_accepted_controls_and_live_lease(self):
        board=BattleSandbox()
        p=self.proposal()
        p['tactical']['mode']='heading'
        controls={'telegraph':2,'rudder':0}
        p['execution']['intentFeedback']={'executed':controls}
        p['diagnostics']={'headingForecast':{'sourceSequence':8,'issuedAt':108.,'points':[
            {'x':12.,'n':9.,'seconds':5.,'gear':2,'rudder':0}]}}
        v={'allowed':True,'source_sequence':10,'desired_controls':controls}
        def paths(clock):
            return board.update('capture',p,self.world(clock=clock),self.frame(),{
                'navigation':{'latest_execution_validation':v}})['sandbox']['predicted_paths']
        self.assertEqual(paths(109)[0]['points'][0]['x'],.75)
        self.assertEqual(paths(109)[0]['points'][0]['y'],.25)
        self.assertEqual(paths(110),[])
        v['desired_controls']={'telegraph':4,'rudder':2}
        self.assertEqual(paths(109),[])
        v['desired_controls']=controls
        p['tactical']['mode']='track'
        self.assertEqual(paths(109),[])

    def test_sunk_position_expires_from_last_observation_and_resets_across_battles(self):
        board=BattleSandbox()
        def observe(seq,clock,dead=False,battle=1):
            frame=self.frame(sequence=seq)
            entities={'2':{'health':{'isAlive':False},'mapPosition':{'position':{'x':.4,'y':.6}}}} if dead else {}
            frame['components']['visible_entities']=entities
            result=board.update('capture',self.proposal(),self.world(seq,clock=clock,battle=battle),frame,{})
            return result['sandbox']['sunk_ship_last_positions']
        self.assertEqual(observe(10,10,True)[0]['source_sequence'],10)
        self.assertEqual(observe(11,130)[0]['age_seconds'],120)
        self.assertEqual(observe(12,130.5),[])
        self.assertTrue(observe(13,131,True))
        self.assertEqual(observe(1,1,battle=2),[])

    def test_rectangular_map_forecast_and_route_are_not_observed_tracks(self):
        board = BattleSandbox()
        validation = {'source_sequence':9,'observed_game_clock':109.,'validation_game_clock':109.2,
            'trajectories':[{'mode':'ack_paced_convergence','points':[
                {'x':24.,'north':18.,'seconds':0.},{'x':48.,'north':36.,'seconds':16.}]}]}
        result = board.update('capture',self.proposal(),self.world(),self.frame(),
            {'navigation':{'latest_execution_validation':validation}},secondary_range_km=12.5)
        sandbox = result['sandbox']
        self.assertEqual((sandbox['map']['width_km'],sandbox['map']['height_km']),(48.,36.))
        prediction = sandbox['predicted_paths'][0]
        self.assertTrue(prediction['model_prediction'])
        self.assertEqual(prediction['points'][0],{'x':.5,'y':.5,'seconds':0.})
        self.assertEqual(prediction['points'][1],{'x':1.,'y':0.,'seconds':16.})
        self.assertEqual(sandbox['planned_route'],[{'x':.5,'y':.5},{'x':1.,'y':0.}])
        self.assertEqual(sandbox['tracks']['1'],[{'x':.5,'y':.5,'at':110.}])
        self.assertEqual(sandbox['capture_zones'][0]['y'],.3)

    def test_observation_decision_and_forecast_keep_separate_source_times(self):
        validation={'source_sequence':9,'observed_game_clock':109.,'validation_game_clock':109.2,
                    'trajectories':[{'mode':'next_pulse_then_latched_hold','points':[]}]}
        result=BattleSandbox().update('capture',self.proposal(),self.world(),self.frame(),
                                     {'navigation':{'latest_execution_validation':validation}})
        self.assertEqual((result['source_frame'],result['game_clock']),(10,110.))
        self.assertEqual(result['decision_source']['sourceSequence'],8)
        self.assertEqual(result['decision_source']['issuedAt'],108.)
        self.assertEqual(result['decision_source']['expiresAt'],109.5)
        forecast=result['sandbox']['predicted_paths'][0]
        self.assertEqual((forecast['source_frame'],forecast['observed_game_clock'],forecast['validation_game_clock']),
                         (9,109.,109.2))

    def test_first_seen_is_explicitly_not_spawn_and_unseen_roster_has_no_position(self):
        result=BattleSandbox().update('capture',{},self.world(),self.frame(),{})
        sandbox=result['sandbox']
        self.assertFalse(sandbox['spawn_positions_verified'])
        self.assertTrue(all(p['source']=='first_observed_position_not_verified_spawn'
                            for p in sandbox['first_observed_positions']))
        unseen=next(s for s in sandbox['roster'] if s['id']=='3')
        self.assertFalse(unseen['position_observed'])
        self.assertNotIn('x',unseen)
        self.assertNotIn('3',{s['id'] for s in sandbox['ships']})

    def test_reload_defensive_angle_is_distinct_from_base_salvo_and_range_source_is_explicit(self):
        proposal=self.proposal()
        proposal['strategy']['engagementBasis']={'activePurposeAngle':25.,'baseSalvoAngle':38.}
        proposal['strategy']['reloadHullCycle']={'phase':'reload_closed','openingAt':120.,'returnAt':130.}
        ranges={'state':'decoded_own_weapon_ranges','main_range_km':19.2,'secondary_range_km':12.7,
                'binding':{'source_frame':10}}
        with patch('wows_autopilot.battle_status.decode_own_weapon_ranges',return_value=ranges):
            result=BattleSandbox().update('capture',proposal,self.world(),self.frame(),{},secondary_range_km=12.5)
        self.assertEqual(result['tactic']['desired_relative_angle'],25.)
        self.assertEqual(result['tactic']['base_salvo_angle'],38.)
        self.assertEqual(result['reload_hull_cycle']['phase'],'reload_closed')
        self.assertEqual(result['sandbox']['secondary_range_km'],12.7)
        self.assertEqual(result['sandbox']['range_source'],'current_frame_observed')
        self.assertEqual(result['weapon_ranges']['binding']['source_frame'],10)
        # Removing a current observation never relabels the configured fallback.
        result=BattleSandbox().update('capture',proposal,self.world(),self.frame(),{},secondary_range_km=12.5)
        self.assertEqual(result['sandbox']['secondary_range_km'],12.5)
        self.assertEqual(result['sandbox']['range_source'],'configured_execution_range')
        self.assertIsNone(result['weapon_ranges']['main_range_km'])

    def test_lost_contact_is_explicit_memory_not_current_targetable_ship(self):
        board=BattleSandbox()
        board.update('capture',self.proposal(),self.world(),self.frame(),{})
        result=board.update('capture',{},self.world(11,enemy=False),self.frame(11),
            {'contacts':[{'id':2,'x':28.8,'north':27.,'currently_visible':False,
                          'last_seen_age_s':1.,'position_uncertainty_km':.2}]})
        sandbox=result['sandbox']
        self.assertNotIn('2',{s['id'] for s in sandbox['ships']})
        remembered=sandbox['last_seen'][0]
        self.assertEqual((remembered['x'],remembered['y']),(.6,.25))
        self.assertEqual(remembered['observation'],'last_seen')
        self.assertFalse(remembered['can_target'])
        self.assertEqual(sandbox['tracks']['2'][-1]['at'],110.)

    def test_repeated_frame_does_not_duplicate_tracks_and_new_battle_clears_them(self):
        board=BattleSandbox()
        for _ in range(2):board.update('capture',{},self.world(),self.frame(),{})
        self.assertEqual(len(board.tracks['1']),1)
        result=board.update('new-capture',{},self.world(1,enemy=False,session='new-session'),self.frame(1),{})
        self.assertEqual(set(result['sandbox']['tracks']),{'1'})
        self.assertEqual(len(result['sandbox']['first_observed_positions']),1)

    def test_replay_retains_recorded_frames_before_first_strategy(self):
        with tempfile.TemporaryDirectory(dir=TEMP_ROOT) as directory:
            folder=Path(directory).resolve()
            self.assertTrue(folder.is_relative_to(TEMP_ROOT.resolve()))
            frames=[self.frame(i) for i in (1,2,3)]
            (folder/'director-frames.jsonl').write_text(''.join(json.dumps(f)+'\n' for f in frames),encoding='utf8')
            proposal=self.proposal();proposal.update(sourceSequence=1,issuedAt=101.,expiresAt=102.5)
            (folder/'director-training.jsonl').write_text(json.dumps({'kind':'director_strategy','observed_sequence':2,
                                                                    'proposal':proposal})+'\n',encoding='utf8')
            destination=folder/'replay.jsonl'
            with patch.object(replay_tool,'WorldBuilder',return_value=NS(build=lambda f,*a:self.world(f['sequence']))):
                count=replay_tool.build(folder,destination)
            replay=[json.loads(line) for line in destination.read_text(encoding='utf8').splitlines()]
            self.assertEqual(count,3)
            self.assertEqual([r['source_frame'] for r in replay],[1,2,3])
            self.assertIsNone(replay[0]['target_id'])
            self.assertEqual(replay[0]['sandbox']['first_observed_positions'][0]['at'],101.)
            self.assertEqual(replay[0]['updated_utc'],frames[0]['utc'])
            self.assertTrue(all(r['sandbox']['predicted_paths']==[] for r in replay))

    def test_replay_feedback_arrives_at_observation_time_and_terminal_tail_keeps_last_world(self):
        with tempfile.TemporaryDirectory(dir=TEMP_ROOT) as directory:
            folder=Path(directory)
            frames=[self.frame(i) for i in (1,2,3)]
            (folder/'director-frames.jsonl').write_text(''.join(json.dumps(f)+'\n' for f in frames),encoding='utf8')
            events=[{'kind':'shot_input','number':1,'input_game_clock':101.,'flight_time_s':1.},
                    {'kind':'shot_outcome','number':1,'input_game_clock':101.,'feedback_observed_game_clock':103.,'observed_hp_loss':50.},
                    {'kind':'shot_outcome','number':2,'input_game_clock':102.,'feedback_observed_game_clock':104.,'observed_hp_loss':12.},
                    {'kind':'director_training_finished','completion':'battle_inactive_outcome_unverified'}]
            (folder/'director-training.jsonl').write_text(''.join(json.dumps(e)+'\n' for e in events),encoding='utf8')
            destination=folder/'replay.jsonl'
            with patch.object(replay_tool,'WorldBuilder',return_value=NS(build=lambda f,*a:self.world(f['sequence']))):
                self.assertEqual(replay_tool.build(folder,destination),4)
            replay=[json.loads(line) for line in destination.read_text(encoding='utf8').splitlines()]
            self.assertEqual([op['kind'] for op in replay[0]['operations']],['shot_input'])
            self.assertEqual(replay[1]['operations'],[])
            self.assertEqual(replay[2]['operations'][0]['number'],1)
            self.assertEqual(replay[3]['operations'][0]['number'],2)
            self.assertEqual((replay[3]['source_frame'],replay[3]['game_clock']),(3,103.))
            self.assertTrue(replay[3]['replay_tail_events_after_last_observation'])
            self.assertEqual(replay[3]['state'],'ended')

    def test_archive_preserves_code_and_data_but_never_claims_full_battle_from_finalization(self):
        with tempfile.TemporaryDirectory(dir=TEMP_ROOT) as directory:
            root=Path(directory).resolve()
            self.assertTrue(root.is_relative_to(TEMP_ROOT.resolve()))
            folder=root/'capture';folder.mkdir()
            (root/'code.py').write_text('version=1',encoding='utf8')
            (root/'facts.json').write_text('{"range":12.5}',encoding='utf8')
            snapshot_sources(root,folder,['code.py','facts.json'])
            (folder/'frames.jsonl').write_text('{"sequence":100}\n',encoding='utf8')
            manifest=finalize_archive(folder)
            (root/'code.py').write_text('version=2',encoding='utf8')
            (root/'facts.json').write_text('{"range":99}',encoding='utf8')
            verified=verify_archive(folder)
            self.assertTrue(verified['hashes_match'])
            self.assertFalse(verified['complete_battle_coverage_proven'])
            self.assertFalse(manifest['prediction_is_observation'])
            self.assertEqual((folder/'source-snapshot/facts.json').read_text(encoding='utf8'),'{"range":12.5}')
            # CAS snapshots are read-only shared bytes. Simulate replacement
            # of this capture's directory entry, not corruption of every link.
            victim=folder/'source-snapshot/facts.json'
            os.chmod(victim,stat.S_IWRITE|stat.S_IREAD);victim.unlink()
            victim.write_text('{"range":0}',encoding='utf8')
            self.assertIn('source-snapshot/facts.json',verify_archive(folder)['mismatches'])

    def test_source_snapshot_rejects_outside_workspace_source(self):
        with tempfile.TemporaryDirectory(dir=TEMP_ROOT) as directory:
            parent=Path(directory).resolve()
            self.assertTrue(parent.is_relative_to(TEMP_ROOT.resolve()))
            root=parent/'repository';root.mkdir()
            folder=root/'capture';folder.mkdir()
            (parent/'outside.py').write_text('private=1',encoding='utf8')
            with self.assertRaises(ValueError):snapshot_sources(root,folder,['../outside.py'])

    def test_readonly_server_rejects_traversal_and_serves_recorded_json_without_controls(self):
        with tempfile.TemporaryDirectory(dir=TEMP_ROOT) as directory:
            root=Path(directory).resolve()
            self.assertTrue(root.is_relative_to(TEMP_ROOT.resolve()))
            folder=root/'evidence/telemetry/trials/capture';folder.mkdir(parents=True)
            payload={'capture_id':'capture','source_frame':1,'state':'ended','display_only':True}
            (folder/'battle-sandbox.jsonl').write_text(json.dumps(payload)+'\n',encoding='utf8')
            responses=[]
            request=NS(path='/replay?capture=capture',send_data=lambda data,*args:responses.append(json.loads(data)),
                       send_error=lambda status:responses.append(status))
            with patch.object(status_server,'ROOT',root):
                status_server.Handler.do_GET(request)
                self.assertEqual(responses[-1]['frames'],[payload])
                request.path='/replay?capture=capture&index=1'
                status_server.Handler.do_GET(request)
                self.assertEqual(responses[-1]['sequences'],[1])
                request.path='/replay?capture=capture&frame=0'
                status_server.Handler.do_GET(request)
                self.assertEqual(responses[-1],payload)
                request.path='/replay?capture=../outside'
                status_server.Handler.do_GET(request)
                self.assertEqual(responses[-1],400)
            self.assertFalse(hasattr(status_server.Handler,'do_POST'))


if __name__=='__main__':unittest.main()
