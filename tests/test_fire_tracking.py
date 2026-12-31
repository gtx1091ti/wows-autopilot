"""Independent same-build numerical receipts plus temporal and isolation checks."""
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace as NS
from tempfile import TemporaryDirectory
from unittest.mock import patch
import json
import math
import struct
import threading
import unittest

from wows_autopilot.artillery_packets import Round, Termination, aim_estimate, batch, gun_event
from wows_autopilot.enemy_battery import Battery, profiles
from wows_autopilot.fire_ledger import Contact, FireLedger, Flight, MotionHistory, exposure_point
from wows_autopilot.fire_watch import FireWatch, ObservationSession, hull_for
from wows_autopilot.game_visibility import TerrainColumns
from wows_autopilot.live_replay_stream import ReplayPacket
from wows_autopilot.shell_contact import Hull, Motion, Pose, approach, first_surface
from wows_autopilot.shell_path import ShellPath
from wows_autopilot.surface_ship_facts import load_surface_catalog
from wows_autopilot.sandbox_replay_codec import SandboxReplayWriter, iter_frames

ROOT=Path(__file__).resolve().parents[1]
FIXTURES=json.loads((ROOT/'tests/fixtures/fire-receipts-13699633.json').read_bytes())['fixtures']
BB=4181669840
ENEMY=Contact('4',77,BB,'Battleship',True)
SELF=Contact('2',11,3539908432,'Cruiser',False)


def raw(t,body,method,owner=77,k=8):
    return ReplayPacket(k,t,struct.pack('<III',owner,method,len(body))+body)


def shot(t=2.,sid=44,barrel=0,owner=77,group=20,extra=b'',ammo=4238328784):
    body=struct.pack('<BIIiB',1,ammo,owner,group,1)
    body+=struct.pack('<8fHH3f',100.,.7,200.,.06,836.,100.,.4,0.,sid,barrel,10.,0.,200.)
    return raw(t,body+extra,127,9)


def end(t=5.,sid=44,owner=77,flag=0):
    body=struct.pack('<BIBB3fHB',1,owner,97,1,100.,.45,2.,sid,flag)
    if flag==1:
        body+=struct.pack('<6fBf',100.,.3,2.,-400.,-80.,500.,1,1.4)
    return raw(t,body,131,9)


def mask(t=1.9,which=1):
    return raw(t,struct.pack('<BI',0,which),30)


def pose(t,x=100.,z=0.,yaw=0.):
    return ReplayPacket(44,t,struct.pack('<II6f',11,0,x,0.,z,yaw,0.,0.))


def actual(row):
    return Round(0.,77,row['ammo'],row['group'],47,row['gun'],tuple(row['origin_m']),
                 tuple(row['target_m']),row['angle_rad'],row['speed'],row['ttl'],0.,row['hit_distance_m'])


def make_path(s):
    return ShellPath(s,profiles()['shells'][str(s.ammo)])


def ledger():
    q=FireLedger(11,hull=Hull(254.,30.5,20.))
    q.bind([SELF,ENEMY],0.)
    return q


def world(sequence=9,serial=3,session='a'):
    def ship(spec):
        return NS(own=spec==SELF, alive=True, team_id=1 if spec.enemy else 0, entity_id=int(spec.uid),
                  parameter_id=spec.parameter,kind=spec.kind,replicated_entity_id=spec.vehicle,
                  native_xz=(100.,0.) if not spec.enemy else (100.,200.),map_xy=(.56,.5))
    return NS(source_session=session,battle_serial=serial,own_id=2,sequence=sequence,game_clock=30+sequence,
              age_seconds=.05,native_unit_km=.03,map_name='test-ocean',map_width_km=36,map_height_km=36,
              ships=(ship(SELF),ship(ENEMY)))


class PacketTests(unittest.TestCase):
    def test_layout_all_fields_and_optional_terminal_are_kept(self):
        s,=batch(shot())
        self.assertEqual((s.key,s.mount,s.start[0],s.hit_distance),((77,44),0,3000.,6000.))
        self.assertAlmostEqual(s.pitch,.06)
        self.assertAlmostEqual(s.start[1],21.,delta=1e-6)
        self.assertAlmostEqual(s.target[1],12.,delta=1e-6)
        self.assertEqual(s.bearing,180.)
        self.assertEqual((s.server_left,s.speed),(10.,836.))
        m,=batch(end(flag=1))
        self.assertIsInstance(m,Termination)
        self.assertEqual(m.key,s.key)
        self.assertTrue(m.terminal['detonator'])
        self.assertEqual(m.terminal['velocity_raw'],(-400.,-80.,500.))
        self.assertTrue(math.isclose(m.terminal['material_angle_rad'],1.4,abs_tol=.001))
        self.assertNotEqual(m.terminal['position_m'],m.point)
        self.assertIsNone(batch(shot(barrel=32767))[0].mount)
        self.assertIsNone(batch(shot(barrel=32768,group=-1))[0].mount)

    def test_round_trip_keeps_exact_spawn_values_even_after_terminal_information_exists(self):
        for group in FIXTURES:
            for r in group['rounds']:
                first=actual(r)
                stored=json.loads(json.dumps(dict(first.source_fields(),terminal=r['end_m'])))
                self.assertEqual(Round.from_record(stored),first)
                self.assertEqual(make_path(first).sea,make_path(Round.from_record(stored)).sea)

    def test_bad_group_cannot_leak_a_partial_salvo(self):
        for item in (shot(extra=b'!'),end(flag=2),raw(2.,b'\x01',127),
                     raw(2.,b'\xff\xff\xff\xff',131),raw(2.,b'\x01'+shot().payload[13:-1],127)):
            with self.assertRaises(ValueError):
                batch(item)
        p=shot()
        q=bytearray(p.payload)
        struct.pack_into('<f',q,26,float('nan'))
        with self.assertRaises(ValueError):
            batch(replace(p,payload=bytes(q)))
        stream=ledger()
        stream.update((shot(extra=b'!'),pose(2),shot()),2)
        self.assertEqual(stream.stats['malformed'],1)
        self.assertEqual(stream.stats['main_rounds'],1)

    def test_heading_aim_and_gun_are_independent(self):
        q=ledger()
        heading=ReplayPacket(10,1.,struct.pack('<II9fB',77,0,10,0,20,0,0,0,math.radians(35),0,0,0))
        yaw=raw(1.05,struct.pack('<BBffBfB',0,2,math.radians(-145),6.2,1,0.,0),69)
        target=raw(1.1,struct.pack('<H',128+60*256),20,k=7)
        self.assertEqual(gun_event(target),(77,'aim',128+60*256))
        q.update((heading,yaw,target),1.1)
        b=q.view(1.1)['batteries'][0]
        self.assertAlmostEqual(b['heading_deg'],35)
        self.assertAlmostEqual(b['mounts'][2]['sync']['bearing_deg'],70.,places=2)
        self.assertAlmostEqual(b['aim']['bearing_deg'],.706,places=2)
        self.assertAlmostEqual(b['aim']['range_m'],10588,delta=1.)
        self.assertNotIn('nominal_left_s',b['mounts'][2])
        stale=q.view(4)['batteries'][0]
        self.assertNotIn('sync',stale['mounts'][2])
        self.assertIsNone(stale['aim'])
        self.assertIsNone(aim_estimate(65535))
        q.update((raw(5.,struct.pack('<H',65535),20,k=7),),5)
        self.assertIsNone(q.enemies[77].target(5.))

    def test_validated_appearance_and_release_do_not_reuse_old_directions(self):
        p=bytearray(105)
        struct.pack_into('<I',p,0,77)
        struct.pack_into('<I',p,38,len(p)-42)
        p[42]=55;p[43:81:2]=bytes(range(19));p[81]=19;p[84]=20;p[85]=31
        incoming=ReplayPacket(5,2.,bytes(p))
        self.assertEqual(gun_event(incoming),(77,'appear',31))
        p[55]=1
        self.assertIsNone(gun_event(replace(incoming,payload=bytes(p))))
        q=ledger();q.update((incoming,),2.)
        q.bind([SELF],2.2)
        self.assertIsNone(q.enemies[77].target(2.2))
        q.bind([SELF,ENEMY],2.35)
        self.assertIsNone(q.enemies[77].target(2.35))


class ArcTests(unittest.TestCase):
    def test_measured_cross_sections_use_the_observed_identity(self):
        from wows_autopilot.ship_identity import PORT_SHIPS
        catalog=load_surface_catalog(ROOT)['ships']
        hulls={p:hull_for(p,catalog) for p in PORT_SHIPS}
        for p,hull in hulls.items():
            self.assertIsNotNone(hull.sections,p)
            self.assertTrue(hull.sections.contains(0,0,2))
            self.assertFalse(hull.sections.contains(10000,0,3))
        self.assertIs(hulls[4074714928].sections,hulls[3319740208].sections)
        self.assertIs(hulls[3760109296].sections,hulls[3676223216].sections)
        self.assertIsNot(hulls[4284429648].sections,hulls[3539908432].sections)
        self.assertIsNone(hull_for(0,catalog))

    def test_numerical_pairs_test_height_at_the_recorded_distance_not_hit_rate(self):
        n=0
        for group in FIXTURES:
            for row in group['rounds']:
                # All future observations are first accessed AFTER integration.
                path=make_path(actual(row))
                x,y,z=row['end_m']
                along,cross=path.project(x,z)
                point=path.at(along)
                self.assertLess(abs(cross),.1)
                self.assertLess(abs(y-point.height_m),3.)
                self.assertLess(abs(point.time_s+.067-row['end_s']),.16)
                self.assertLess(abs(path.sea.height_m),.01)
                self.assertLess(path.sea.tangent_deg,0.)
                self.assertAlmostEqual(path.at_time(point.time_s).distance_m,along,delta=.01)
                self.assertTrue(all(a[0]<b[0] and a[1]<b[1]
                                    for a,b in zip(path.knots(),path.knots()[1:])))
                self.assertGreaterEqual(path.apex.height_m,path.start.height_m-.001)
                self.assertTrue(math.isfinite(path.bearing))
                self.assertTrue(math.isfinite(point.physical_tangent_deg))
                n+=1
        self.assertEqual(n,10)

    def test_equal_elevations_can_have_different_displaced_water_points(self):
        a,b=map(actual,FIXTURES[0]['rounds'][:2])
        self.assertEqual(a.pitch,b.pitch)
        self.assertEqual(a.speed,b.speed)
        first,second=make_path(a),make_path(b)
        self.assertGreater(second.sea.distance_m-first.sea.distance_m,100.)
        self.assertGreater(second.sea.time_s,first.sea.time_s)
        with self.assertRaises(ValueError):first.at_time(-.001)
        with self.assertRaises(ValueError):make_path(replace(a,target=a.start))

    def test_late_replica_does_not_reverse_its_ray(self):
        s=actual(FIXTURES[0]['rounds'][3])
        self.assertEqual(s.hit_distance,0.)
        arc=make_path(s)
        self.assertIsNone(s.mount)
        self.assertAlmostEqual(abs((arc.bearing-s.bearing+180)%360-180),180.)
        self.assertIsNone(arc.reference_time_s)

    def test_shelf_preserves_an_incoming_branch_and_static_evidence(self):
        field=TerrainColumns(ROOT,'13699633')
        field.bind(NS(map_name='46_Estuary',map_width_km=42,map_height_km=42))
        s=actual(FIXTURES[0]['rounds'][0])
        arc=make_path(s)
        land=first_surface(arc,field)
        self.assertEqual(land.kind,'terrain')
        self.assertLess(land.point.distance_m,arc.sea.distance_m-1000)
        forecast=Flight(s,'4','main',arc,land).forecast(0.,Motion(Pose(s.target[0],s.target[2],0),0.,0.),Hull(254,31,20))
        self.assertEqual(forecast['kind'],'terrain')
        self.assertTrue(forecast['if_clear']['hull'])
        self.assertGreater(forecast['if_clear']['eta_s'],forecast['eta_s'])
        field.bind(NS(map_name='46_Estuary',map_width_km=30,map_height_km=30))
        self.assertEqual(first_surface(arc,field).kind,'unverified')

    def test_ap_waterline_review_uses_forward_direction_and_retains_first_surface(self):
        from wows_autopilot.shell_contact import waterline_review
        s=actual(FIXTURES[0]['rounds'][0])
        ap=make_path(s)
        px,_,pz=ap.point(ap.sea)
        h=Hull(250.,30.,20.)
        forward=Pose(px+ap.ux*42,pz+ap.uz*42,ap.bearing+90.)
        reverse=Pose(px-ap.ux*42,pz-ap.uz*42,ap.bearing+90.)
        self.assertIn(waterline_review(ap,forward,h),(12,13))
        self.assertIsNone(waterline_review(ap,reverse,h))
        other=ShellPath(s,dict(profiles()['shells'][str(s.ammo)],type='HE'))
        self.assertIsNone(waterline_review(other,forward,h))
        field=TerrainColumns(ROOT,'13699633')
        field.bind(NS(map_name='46_Estuary',map_width_km=42,map_height_km=42))
        flight=Flight(s,'4','main',ap,first_surface(ap,field))
        guess=flight.forecast(0.,Motion(forward,0.,0.),h)
        self.assertEqual(guess['kind'],'terrain')
        self.assertTrue(guess['possible_exposure'])
        self.assertEqual(exposure_point(guess),guess['if_clear'])
        no_ship=flight.forecast(0.,Motion(Pose(px+6000,pz+6000,0.),0.,0.),h)
        self.assertEqual(exposure_point(no_ship),no_ship)
        self.assertFalse(guess['if_clear']['hull'])
        self.assertLess(guess['eta_s'],guess['if_clear']['eta_s'])

    def test_pose_candidates_change_the_contact_not_the_observation(self):
        arc=make_path(actual(FIXTURES[1]['rounds'][0]))
        pt=arc.point(arc.sea)
        surface=first_surface(arc,None)
        motion=Motion(Pose(pt[0]-arc.ux*70,pt[2]-arc.uz*70,0.),0,0)
        hull=Hull(265,36,17)
        near=approach(arc,surface,motion,hull=hull)
        self.assertIsNotNone(near.intercept)
        across=replace(motion,vx=arc.uz*85,vz=-arc.ux*85)
        far=approach(arc,surface,across,hull=hull)
        self.assertIsNone(far.intercept)
        self.assertGreater(far.distance_m,300.)
        self.assertIsNone(approach(arc,surface,across,hull=hull,age_s=arc.sea.time_s))
        self.assertEqual(near,approach(arc,surface,motion,hull=hull))
        track=MotionHistory()
        track.push(1.,Pose(0,0,359))
        track.push(2.,Pose(0,50,1))
        self.assertAlmostEqual(track.at(2.).yaw_rate,2.)
        self.assertIsNone(track.at(4.))


class ProjectionTests(unittest.TestCase):
    def test_projected_motion_preserves_exact_origin_and_does_not_leak_future(self):
        from wows_autopilot.control_rollout import MotionState,Controls,MotionParameters,rollout
        from wows_autopilot.fire_projection import ProjectedRoute,IncomingScene
        # Cropped, non-square coordinates must not be mistaken for the
        # native origin. The actual observed point is the anchor.
        root=MotionState(29.,17.,90.,0.,0.,0.)
        held=rollout(root,[(Controls(0,0),8.)],MotionParameters())
        underway=rollout(replace(root,speed_knots=32.),[(Controls(4,0),8.)],MotionParameters())
        still=ProjectedRoute.from_rollout(root,held,(3100.,0.))
        fast=ProjectedRoute.from_rollout(root,underway,(3100.,0.))
        self.assertEqual(still(0),Pose(3100.,0.,90.))
        self.assertGreater(fast(4.).x,3300.)
        q=ledger()
        q.update((pose(1,x=3100/30),pose(2,x=3100/30),shot()),2.)
        frame=IncomingScene.snapshot(q,2.,still(0))
        stopped=frame.review(still)
        self.assertTrue(stopped['complete_projection'])
        self.assertTrue(stopped['rounds'][0]['contact'])
        self.assertFalse(frame.review(fast)['rounds'][0]['contact'])
        self.assertEqual(frame.review(still),stopped)
        self.assertIsNone(q.rounds[77,44].issued)
        q.update((end(),),5.)
        self.assertEqual(frame.review(still),stopped)
        self.assertEqual(len(frame.trajectories),1)
        with self.assertRaises(ValueError):
            frame.review(ProjectedRoute.from_rollout(root,held,(3100.,1.)))
        with self.assertRaises(ValueError):IncomingScene.snapshot(q,2.,still(0))

    def test_short_trajectory_is_incomplete_even_when_no_known_contact(self):
        from wows_autopilot.fire_projection import ProjectedRoute,IncomingScene
        route=ProjectedRoute((0.,.5),(Pose(3000,0,359),Pose(3000,0,1)))
        self.assertEqual(route(.25).heading,0.)
        with self.assertRaises(ValueError):route(.6)
        with self.assertRaises(ValueError):ProjectedRoute((0.,0.),route.positions)
        q=ledger();q.update((pose(1),pose(2),shot()),2.)
        result=IncomingScene.snapshot(q,2.,route(0)).review(route)
        self.assertFalse(result['complete_projection'])
        self.assertEqual(result['rounds'][0]['state'],'insufficient_horizon')
        self.assertNotIn('contact',result['rounds'][0])


class LedgerTests(unittest.TestCase):
    def test_every_surface_category_and_same_ship_names_are_distinct(self):
        data=profiles()['ships']
        self.assertGreaterEqual(len(data),1100)
        for p in [3539908432,BB,4181603536,4179507024]:
            self.assertTrue(any(r['role']=='main' for r in data[str(p)]['groups']))
        q=ledger()
        q.bind([SELF,ENEMY,replace(ENEMY,vehicle=78,uid='5')],1.)
        q.update((mask(),shot(),shot(owner=78)),2)
        self.assertEqual(len(q.rounds),2)
        self.assertEqual(q.enemies[77].guns[0].evidence,'mask_and_round')
        self.assertEqual(q.enemies[78].guns[0].evidence,'round')
        q.update((end(),),5.)
        self.assertEqual(list(q.rounds),[(78,44)])

    def test_two_barrels_one_turret_and_an_unknown_group(self):
        q=ledger()
        q.update((mask(),shot(),shot(sid=45,barrel=32),shot(sid=46,barrel=32767),shot()),2.)
        row=q.view(2.)['batteries'][0]
        self.assertEqual((row['fire_count'],row['main_rounds']),(1,3))
        self.assertEqual(row['mounts'][0]['nominal_left_s'],[24.9,24.9])
        self.assertEqual(row['mounts'][1]['evidence'],'unknown')
        self.assertNotIn('nominal_left_s',row['mounts'][2])
        self.assertEqual(q.stats['duplicate_rounds'],1)
        q.update((mask(16.,1),),16.)
        self.assertTrue(q.view(16.)['batteries'][0]['mounts'][0]['faster_cycle_seen'])

    def test_secondary_does_not_change_main_and_offscreen_does_not_claim_a_new_discharge(self):
        row=FIXTURES[1]['rounds'][1]
        obj=actual(row)
        d=profiles()['ships'][str(row['ship'])]
        b=Battery(4,77,row['ship'],d['kind'],d)
        self.assertEqual(b.projectile(obj),('secondary',False))
        self.assertFalse(any(g.count for g in b.guns))
        q=ledger()
        q.update((shot(barrel=32767),),2.)
        self.assertFalse(any(g.count for g in q.enemies[77].guns))
        self.assertEqual(q.stats['main_rounds'],1)

    def test_contact_after_shot_binds_without_replaying_time_or_claiming_ally(self):
        q=FireLedger(11);q.bind([SELF],1.)
        q.update((pose(1),pose(1.8),mask(),shot()),2.)
        self.assertEqual(q.view(2.)['batteries'],[])
        before=q.drain()
        self.assertEqual(before[0]['role'],'unbound')
        self.assertIsNone(before[0]['id'])
        q.bind([SELF,ENEMY],2.5)
        self.assertEqual(q.enemies[77].guns[0].count,1)
        self.assertEqual(q.rounds[77,44].uid,'4')
        self.assertEqual(q.drain()[-1]['event'],'source_confirmed')
        q.bind([SELF,ENEMY],2.9)
        self.assertEqual(q.drain(),[])
        with self.assertRaises(ValueError):q.bind([SELF,replace(ENEMY,uid='5')],3)
        v=FireLedger(11);v.update((shot(),),2.)
        v.bind([SELF,replace(ENEMY,enemy=False)],3.)
        self.assertFalse(v.rounds)
        self.assertFalse(v.enemies)

    def test_same_batch_end_cannot_be_claimed_as_a_prior_prediction(self):
        q=ledger()
        q.update((shot(),end()),5)
        events=q.drain()
        self.assertEqual([e['event'] for e in events],['fired','round','end'])
        self.assertIsNone(events[1]['prediction'])
        self.assertTrue(events[1]['terminal_on_arrival'])
        self.assertNotIn('horizontal_error_m',events[-1])
        q.update((shot(),),7)
        self.assertFalse(q.rounds)

    def test_aim_jump_is_not_an_immediate_turret_change(self):
        b=ledger().enemies[77]
        b.observe('heading',355.,2.)
        b.observe('sync',(2,185.,1.,True,0.),2.1)
        b.observe('aim',128+60*256,2.2)
        b.observe('heading',3.,2.8)
        b.observe('aim',200+60*256,2.8)
        view=b.snapshot(2.9)
        self.assertGreater(abs(view['aim']['last_change_deg']),95.)
        gun=view['mounts'][2]
        self.assertAlmostEqual(gun['sync']['bearing_deg'],0.)
        self.assertAlmostEqual(gun['traverse']['carried_bearing_deg'],8.)
        self.assertGreater(gun['traverse']['min_additional_s'],15.)
        self.assertNotIn('traverse',view['mounts'][0])
        b.lose_contact()
        self.assertNotIn('traverse',b.snapshot(3.)['mounts'][2])

    def test_ally_envelope_and_release_keep_the_further_path(self):
        friend=replace(ENEMY,vehicle=78,uid='5',enemy=False)
        q=ledger()
        q.bind([SELF,ENEMY,friend],0)
        # Put an allied hull in the path of a low shot just before our deck.
        def ally(t):
            return ReplayPacket(10,t,struct.pack('<II9fB',78,0,100.,0.,21.,0.,0.,0.,0.,0.,0.,0))
        q.update((pose(1),ally(1),pose(1.9),ally(1.9),shot()),2)
        r=q.view(2)['nearby'][0]
        self.assertEqual(r['kind'],'ally_envelope')
        self.assertEqual(r['contact'],'5')
        self.assertIn('if_clear',r)
        self.assertGreater(r['if_clear']['eta_s'],r['eta_s'])
        q.bind([SELF,ENEMY],2.2)
        self.assertNotIn(78,q.allies)
        self.assertNotEqual(q.view(2.2)['nearby'][0]['kind'],'ally_envelope')

    def test_departure_keeps_airborne_projectile_but_expires_direction(self):
        q=ledger()
        q.update((pose(1),pose(2),raw(2.,struct.pack('<H',15488),20,k=7),shot()),2)
        self.assertIsNotNone(q.enemies[77].target(2.))
        q.update((ReplayPacket(4,2.1,struct.pack('<I',77)),),2.1)
        self.assertIsNone(q.enemies[77].target(2.1))
        self.assertIn((77,44),q.rounds)
        q.update((end(),),5)
        self.assertFalse(q.rounds)

    def test_resync_hides_angles_and_releases_pending_only_for_same_scope(self):
        ctx=ObservationSession(ROOT,load_surface_catalog(ROOT)['ships'])
        ctx.accept(world(),2.,(pose(1.),pose(2.),shot()),0.)
        ctx.pause(world(sequence=10),'synchronizing')
        view,log=ctx.accept(world(sequence=11),5.,(end(),),0.)
        self.assertEqual(log[-1]['event'],'end')
        ctx.pause(world(sequence=12,serial=4),'synchronizing')
        self.assertIsNone(ctx.ledger)
        self.assertTrue(view['counts']['matched_ends'])

    def test_legacy_request_never_contains_a_replay_packet_and_stale_scope_has_no_delivery(self):
        from wows_autopilot.salvo_observation import SalvoObserver
        def wire(p):return struct.pack('<IIf',len(p.payload),p.kind,p.clock)+p.payload
        with TemporaryDirectory() as directory:
            path=Path(directory)/'temp'
            path.write_bytes(wire(pose(1.))+wire(shot(t=1.)))
            obs=SalvoObserver(path,load_surface_catalog(ROOT)['ships'])
            self.assertEqual(obs.observe(world(),{})['state'],'synchronizing')
            self.assertIsNone(obs.delivery)
            with path.open('ab') as stream:stream.write(wire(pose(2.)))
            old=obs.observe(world(sequence=10),{})
            self.assertEqual(old['state'],'observed')
            self.assertEqual([r.kind for r in obs.delivery[1]],[44,8,44])
            recovered,=old['shells']
            self.assertEqual((recovered['sourceVehicle'],recovered['shotId']),(77,44))
            self.assertTrue(recovered['confirmedLate'])
            self.assertFalse(old['sources'])
            self.assertNotIn('payload',json.dumps(old))
            self.assertEqual(obs.observe(world(sequence=10),{})['state'],'out_of_order')
            self.assertIsNone(obs.delivery)
            with path.open('ab') as stream:stream.write(wire(pose(3.)))
            obs.observe(world(sequence=11),dict(game_version='15,11,0,00000000'))
            self.assertIsNone(obs.delivery)

    def test_stale_session_and_real_archive_codec(self):
        a=ObservationSession(ROOT,load_surface_catalog(ROOT)['ships'])
        first,events=a.accept(world(),2.,(pose(1.),pose(2.),shot()),0.)
        self.assertEqual(first['counts']['main_rounds'],1)
        self.assertEqual(first['nearby'][0]['sid'],44)
        self.assertIn('path',first['focus'])
        second,more=a.accept(world(sequence=10),2.4,(),.4)
        self.assertFalse(more)
        self.assertLess(second['nearby'][0]['eta_s'],first['nearby'][0]['eta_s'])
        with TemporaryDirectory() as d:
            dest=Path(d)/'observed.jsonl.zst'
            payload=[dict(source_frame=n,fire_watch=dict(view,events=rows)) for n,(view,rows)
                     in enumerate(((first,events),(second,more)),1)]
            with SandboxReplayWriter(dest) as log:
                for frame in payload:log.write_frame(frame)
            stored=list(iter_frames(dest,with_tracks=False,strict=True))
            self.assertEqual(stored,json.loads(json.dumps(payload)))
        with self.assertRaises(ValueError):
            a.accept(world(),2.5,(),2.)
        third,_=a.accept(world(serial=4),.5,(),0.)
        self.assertFalse(third['nearby'])
        self.assertFalse(third['counts'])

    def test_eventual_end_is_numerically_distinct_from_earlier_estimates(self):
        s=actual(FIXTURES[0]['rounds'][0])
        q=FireLedger(11)
        q.bind([Contact('16',77,FIXTURES[0]['rounds'][0]['ship'],'Cruiser',True)],0.)
        q._received(s,0.)
        q.update((),0.)
        q.view(0.)
        early=q.drain()
        emitted=next(row for row in early if row['event']=='round')
        self.assertNotIn('hit_type',emitted)
        arc=make_path(s)
        X,_,Z=arc.point(arc.sea)
        downstream=Termination(6.,77,s.serial,(X+arc.ux*15,-1.,Z+arc.uz*15),99,None)
        q._finished(downstream,6.)
        final=q.drain()
        self.assertEqual(final[0]['past_projected_sea_m'],15.)
        self.assertNotIn('past_projected_sea_m',emitted)
        self.assertEqual(Round.from_record(emitted),s)

    def test_same_build_profiles_cover_compatible_duty_boats_and_classify_no_main_battery(self):
        from wows_autopilot.ship_identity import DUTY_DESTROYERS, PORT_SHIPS
        p=profiles()
        self.assertEqual(p['build'],'13699633')
        for pid in PORT_SHIPS:
            rec=p['ships'][str(pid)]
            b=Battery(2,43,pid,rec['kind'],rec)
            self.assertTrue(b.guns)
            self.assertTrue(b.ammo['main'])
            if pid in DUTY_DESTROYERS:
                self.assertEqual(rec['kind'],'Destroyer')
                self.assertFalse(b.ammo['secondary'])
            else:
                self.assertTrue(b.ammo['secondary'])
        pid,rec=next((pid,rec) for pid,rec in p['ships'].items() if rec['kind']=='AirCarrier'
                     and rec['groups'] and not any(g['role']=='main' for g in rec['groups']))
        cv=Battery(8,52,int(pid),rec['kind'],rec)
        self.assertFalse(cv.guns)
        self.assertFalse(cv.ammo['main'])
        self.assertNotIn('nominal_left_s',cv.snapshot(5))

    def test_worker_never_waits_for_terrain_and_reports_backpressure(self):
        gate=threading.Event()
        entered=threading.Event()
        w=FireWatch(ROOT,{})
        self.addCleanup(w.close)
        self.addCleanup(gate.set)
        def delayed(*args):
            entered.set()
            gate.wait(2)
            return dict(state='observed'),[]
        with patch.object(w.session,'accept',side_effect=delayed):
            w.submit(world(),{'state':'observed'},(2.,(),0.))
            self.assertTrue(entered.wait(2))
            for n in range(2,10):
                w.submit(world(sequence=10+n),{'state':'observed'},(2.+n,(),0.))
            self.assertGreater(w.dropped,0)
            self.assertFalse(gate.is_set())
            self.assertEqual(w.take(world())['state'],'pending')
            gate.set()
            w.close()
        self.assertFalse(w.thread.is_alive())
        self.assertNotIn('nearby',w.take(world(serial=6)))


if __name__=='__main__':
    unittest.main()
