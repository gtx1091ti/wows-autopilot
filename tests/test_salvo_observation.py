"""Synthetic plain-packet observations. Never attach to a running client."""
from pathlib import Path
import struct
import tempfile
from types import SimpleNamespace as Item
import unittest

from wows_autopilot.salvo_observation import SalvoObserver, SHELL, decode_groups, battery


def packet(t,method=None,body=b'',vehicle=93):
    if method is None:
        payload=struct.pack('<IIfff12x',vehicle,0,10.,0.,20.)
        return struct.pack('<IIf',len(payload),44,t)+payload
    payload=struct.pack('<III',vehicle,method,len(body))+body
    return struct.pack('<IIf',len(payload),8,t)+payload


def salvo(t,gun=0,ammo=4238328784,shooter=47,*,sid=9,speed=836.):
    b=struct.pack('<BIIiB',1,ammo,shooter,20,1)
    b+=SHELL.pack(100.,.6,210.,.1,speed,10.,.5,20.,sid,gun,12.,0.,215.)
    return packet(t,127,b)


class ObservationTests(unittest.TestCase):
    def test_only_a_unique_current_battery_group_is_exported_for_friendly_coverage(self):
        def distant(t,barrel,sid,speed=836.,x=300.):
            b=struct.pack('<BIIiB',1,4238328784,47,20,1)
            b+=SHELL.pack(100.,.6,210.,.1,speed,x,.5,20.,sid,barrel,12.,0.,215.)
            return packet(t,127,b)
        self.tick(1)
        sample=self.tick(2,distant(2,0,1)+distant(2,32,2))
        p,=sample['distantGroups']
        self.assertEqual((p['id'],p['group'],p['mount'],p['x'],p['n']),('512',20,0,9.,.6))
        self.assertFalse(sample['shells'])
        self.assertEqual(len(sample['sources'][0]['fired']),1)
        for i,items in enumerate([[],[(0,3),(0,4)],[(0,5),(32,5)],
                                  [(0,6),(32,7,770.)],[(0,8),(32,9,836.,380.)]],3):
            self.assertNotIn('distantGroups',self.tick(i,b''.join(distant(i,*row)for row in items)))
        self.world.ships=(self.own,)
        self.assertNotIn('distantGroups',self.tick(8,distant(8,0,10)+distant(8,32,11)))

    def test_lost_shooter_needs_every_verified_muzzle_and_never_becomes_a_target(self):
        self.tick(1);self.tick(2)
        self.world.ships=(self.own,)
        a=self.tick(3,salvo(3,0,sid=1)+salvo(3,32,sid=2)+salvo(3,1,sid=3))
        self.assertEqual(a['unseenBatteries'],[])
        b=self.tick(4,salvo(4,2,sid=4,speed=670.)+salvo(4,32767,sid=5)+salvo(4,98,sid=6))
        self.assertEqual(b['unseenBatteries'],[])
        q=self.tick(5,salvo(5,2,sid=7))
        self.assertFalse(q['sources'] or q['aimHints'] or q['turretHints'])
        source,=q['unseenBatteries']
        self.assertEqual((source['id'],source['sourceVehicle']),('512',47))
        self.assertEqual([r['index']for r in source['fired']],[0,1,2])
        self.assertEqual([r['age']for r in source['fired']],[2.75,2.75,.75])
        self.assertTrue(all(not r['sourceVisible'] for r in q['shells']))
        self.world.ships=(self.own,self.enemy)
        self.assertFalse(self.tick(6)['unseenBatteries'])
        self.world.ships=(self.own,)
        self.assertFalse(self.tick(7)['unseenBatteries'])

    def test_missing_shooter_cannot_mix_periods_or_owners(self):
        self.tick(1);self.tick(2)
        self.world.ships=(self.own,)
        self.tick(3,salvo(3,0,sid=1))
        for i in range(4,12):
            self.tick(i)
        v=self.tick(12,salvo(12,1,sid=2)+salvo(12,2,sid=3)+salvo(12,0,shooter=41,sid=4))
        self.assertFalse(v['unseenBatteries'])
        self.assertTrue(self.tick(13,salvo(13,0,sid=5))['unseenBatteries'])
        self.enemy.team_id=self.own.team_id
        self.world.ships=(self.own,self.enemy)
        self.assertFalse(self.tick(14)['unseenBatteries'])
        self.assertFalse(self.observer.unseen_mounts)

    def test_nearby_round_before_vehicle_can_only_be_used_after_confirmation(self):
        self.tick(1);self.world.ships=(self.own,)
        self.assertFalse(self.tick(2,salvo(2))['shells'])
        self.assertFalse(self.tick(3)['sources'])
        self.world.ships=(self.own,self.enemy)
        accepted=self.tick(4)
        shot,=accepted['shells']
        self.assertTrue(shot['confirmedLate'])
        self.assertEqual(shot['sourceVehicle'],47)
        self.assertEqual(shot['shotId'],9)
        self.assertAlmostEqual(shot['eta'],12/2.7754324584-2,places=3)
        self.assertGreaterEqual(accepted['sources'][0]['fired'][0]['age'],2)
        self.assertEqual(len(shot['terminal']['knots']),9)

    def test_excluded_friends_allow_only_defensive_flight_until_shooter_is_observed(self):
        # Match 39, Hawke had already delivered both front turrets before
        # the ship appeared. Shift the recorded ray onto the fixture pose.
        self.own.entity_id=101
        self.own.parameter_id=3539908432
        allies=tuple(Item(entity_id=102+j,team_id=2,replicated_entity_id=51+j,parameter_id=3539908432,
                          own=False,alive=True) for j in range(4))
        self.world.ships=(self.own,*allies)
        roster=[dict(team_id=2 if j<5 else 1,ui_id=101+j,
                     binding=dict(source='avatar.ship.ref.ship.id',ui_id=101+j,
                                  parameter_id=3539908432 if j<5 else 4076812240)) for j in range(17)]
        state={'roster_parameters':roster,'components':{'global':{'battleInfo':[
            {'data':{'isReplayPlaying':False,'battleTypeGameParamsId':4266503088}}]}}}
        def step(t,extra=b'',info=state):
            self.world.game_clock=30.+t
            self.world.sequence+=1
            with self.path.open('ab') as stream:
                stream.write(packet(t)+extra)
            return self.observer.observe(self.world,info)
        def shot(source=47,sid=9,gun=0,speed=747.):
            body=struct.pack('<BIIiB',1,4159685584,source,0,1)
            body+=SHELL.pack(10.-9269.735/30,.6537,20.+889.544/30,.0903547,
                            speed,10.,.32572,20.,sid,gun,13.80279,0.,9344.176/30)
            return packet(2,127,body)
        self.assertEqual(step(1)['state'],'synchronizing')
        result=step(2,shot()+shot(51,10)+shot(gun=32767,sid=11)+shot(speed=701.,sid=12))
        one,=result['shells']
        self.assertEqual(one['shotId'],9)
        self.assertTrue(one['defenseOnly'])
        self.assertFalse(one['sourceVisible'])
        self.assertTrue(one['source'].startswith('incoming/'))
        self.assertEqual(result['sources'],[])
        self.assertFalse(result['unseenBatteries'] or result['aimHints'] or result['turretHints'])
        self.assertFalse(self.observer.turrets or self.observer.identified)
        self.assertEqual(step(2.5,info=dict(state,roster_parameters=roster[:-1]))['shells'],[])
        self.world.ships=self.world.ships[:-1]
        self.assertEqual(step(3)['shells'],[])
        self.world.ships=(self.own,*allies)
        one,=step(3.5)['shells']
        self.assertAlmostEqual(one['eta'],13.80279/2.7754324584-1.5,places=3)
        end=struct.pack('<BIBB3fHB',1,47,100,1,10.,.5,20.,9,0)
        self.assertFalse(step(4,packet(4,131,end))['shells'])
        self.assertNotIn((47,9),self.observer.defense_rays)
        self.assertFalse(step(5)['shells'])
        self.assertFalse(step(6)['shells'])
        self.assertFalse(step(7)['shells'])
        self.assertFalse(step(8)['shells'])
        self.assertFalse(self.observer.defense_rays)

    def test_terminated_late_and_friendly_sources_cannot_reappear(self):
        self.tick(1);self.world.ships=(self.own,)
        self.tick(2,salvo(2))
        end=struct.pack('<BIBB3fHB',1,47,100,1,10.,.5,20.,9,0)
        self.tick(3,packet(3,131,end))
        self.world.ships=(self.own,self.enemy)
        self.assertFalse(self.tick(4)['shells'])
        self.enemy.team_id=self.own.team_id
        self.tick(5,salvo(5))
        self.enemy.team_id=1
        self.assertFalse(self.tick(6)['shells'])

    def test_cruiser_main_shell_does_not_claim_a_battleship_clock_or_include_secondaries(self):
        self.enemy.parameter_id=3539908432
        self.enemy.kind='Cruiser'
        self.observer.catalog['3539908432']={'kind':'Cruiser'}
        self.tick(1)
        self.assertFalse(self.tick(2,salvo(2,ammo=4147102544))['shells'])
        q=self.tick(3,salvo(3,ammo=4149199696))
        self.assertTrue(q['shells'][0]['light'])
        self.assertFalse(q['sources'])
        self.assertFalse(q['aimHints'])

    def test_light_mounts_only_with_the_observed_gunboat_and_bound_shell(self):
        self.own.parameter_id=3550361328
        self.enemy.parameter_id=3539908432
        self.enemy.kind='Cruiser'
        self.observer.catalog['3539908432']={'kind':'Cruiser'}
        self.tick(1)
        def shot(t,gun,sid):
            return salvo(t,gun=gun,sid=sid,speed=905.,ammo=4149199696)
        first=self.tick(2,shot(2,0,9)+shot(2,32,10)+shot(2,1,11))
        one,=first['sources']
        self.assertEqual((one['light'],one['mounts'],one['baseReload']),(True,3,27.))
        self.assertEqual([m['index'] for m in one['fired']],[0,1])
        missing=self.tick(3,salvo(3,2,sid=12,ammo=4149199696,speed=870.)+shot(3,130,13))
        self.assertEqual(len(missing['sources'][0]['fired']),2)
        all_guns=self.tick(4,shot(4,2,14))
        self.assertEqual([m['index'] for m in all_guns['sources'][0]['fired']],[0,1,2])
        self.world.ships=(self.own,)
        self.assertFalse(self.tick(5,shot(5,0,15))['sources'])

    def test_aim_word_expires_and_cannot_prove_discharge(self):
        self.tick(1)
        b=struct.pack('<IIIH',47,20,2,0x337f)
        q=self.tick(2,struct.pack('<IIf',len(b),7,2.)+b)
        self.assertEqual(q['aimHints'][0]['id'],'512')
        self.assertFalse(q['sources'])
        self.tick(3);self.tick(4)
        self.assertFalse(self.tick(5)['aimHints'])

    def test_bound_shell_remains_actionable_after_source_disappears_without_creating_a_target(self):
        self.tick(1)
        self.tick(2)
        self.world.ships=(self.own,)
        result=self.tick(3,salvo(3)+salvo(3,shooter=49))
        self.assertEqual(result['sources'],[])
        self.assertEqual(len(result['shells']),1)
        self.assertFalse(result['shells'][0]['sourceVisible'])
        self.assertNotIn('ownBurning',result)
        self.world.ships=(self.own,self.enemy)
        self.assertEqual(self.tick(4)['sources'],[])
        self.world.ships=(self.own,)
        self.tick(10)
        self.assertEqual(self.tick(11,salvo(11))['shells'],[])

    def test_vehicle_reuse_and_unknown_own_fire_state(self):
        self.tick(1)
        self.tick(2)
        self.enemy.team_id=self.own.team_id
        self.assertFalse(self.tick(3,salvo(3))['shells'])
        self.world.ships=(self.own,)
        for clock,value in [(4,False),(5,2),(6,None)]:
            with self.path.open('ab') as stream:
                stream.write(packet(clock)+salvo(clock))
            self.world.sequence+=1
            self.world.game_clock=clock+30
            view=self.observer.observe(self.world,{'own_ship':{'status':{'burning':value}}})
            self.assertFalse(view['shells'])
            self.assertIs(view.get('ownBurning'),None if value is None else bool(value))

    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path=Path(temp.name)/'temp.wowsreplay'
        self.fact={'kind':'Battleship','batteries':{'artillery':[{'mounts':[{'reload_s':25.}]*3}]}}
        self.observer=SalvoObserver(self.path,{'4181669840':self.fact})
        self.own=Item(own=True,team_id=2,replicated_entity_id=93,native_xz=(10.,20.),alive=True)
        self.enemy=Item(own=False,team_id=1,entity_id=512,alive=True,replicated_entity_id=47,
                        kind='Battleship',map_xy=(.55,.65),parameter_id=4181669840)
        self.world=Item(source_session='session',battle_serial=3,sequence=0,age_seconds=.05,
                        game_clock=0.,ships=(self.own,self.enemy),native_unit_km=.03)

    def tick(self,t,extra=b'',vehicle=93):
        self.world.game_clock=30.+t
        self.world.sequence+=1
        with self.path.open('ab') as stream:
            stream.write(packet(t,vehicle=vehicle)+extra)
        return self.observer.observe(self.world,{})

    def test_clock_recovery_replays_fresh_projectiles_once_without_a_cooldown(self):
        self.assertEqual(self.tick(10,salvo(10))['state'],'synchronizing')
        sample=self.tick(11)
        self.assertFalse(sample['sources'])
        shell,=sample['shells']
        self.assertTrue(shell['confirmedLate'])
        self.assertAlmostEqual(shell['eta'],12/2.7754324584-1,places=3)
        self.assertAlmostEqual(self.tick(12)['shells'][0]['eta'],shell['eta']-1,places=3)
        self.assertFalse(self.observer.turrets)
        self.assertFalse(self.observer._review_pending)

    def test_sync_shot_then_visibility_return_has_original_timing_only(self):
        self.world.ships=(self.own,)
        self.assertEqual(self.tick(10,salvo(10))['state'],'synchronizing')
        self.assertFalse(self.tick(11)['shells'])
        self.world.ships=(self.own,self.enemy)
        fresh=self.tick(12)
        self.assertFalse(fresh['sources'])
        self.assertAlmostEqual(fresh['shells'][0]['eta'],12/2.7754324584-2,places=3)

    def test_sync_rejects_ended_rounds_wrong_pose_and_stale_packets(self):
        end=struct.pack('<BIBB3fHB',1,47,100,1,10.,.5,20.,9,0)
        self.tick(1,salvo(1))
        self.assertFalse(self.tick(2,packet(2,131,end))['shells'])
        self.assertEqual(self.tick(5,salvo(5))['state'],'synchronizing')
        self.own.native_xz=(60.,20.)
        self.assertEqual(self.tick(6)['state'],'position_mismatch')
        self.own.native_xz=(10.,20.)
        # Include a current pose after the delayed firing event, so the
        # batch can align but the three-second-old projectile cannot.
        self.assertEqual(self.tick(7,salvo(4)+packet(7))['state'],'synchronizing')
        self.assertFalse(self.tick(8)['shells'])

    def test_one_mount_is_not_a_salvo_and_ends_retire_only_the_projectile(self):
        self.assertEqual(self.tick(10)['state'],'synchronizing')
        r=self.tick(11,packet(11,30,struct.pack('<BI',0,1),47)+salvo(11))
        self.assertEqual(r['sources'][0]['mounts'],3)
        self.assertEqual(r['sources'][0]['fired'],[{'index':0,'age':0.,'interval':25.}])
        shell=r['shells'][0]
        self.assertEqual(shell['source'],'512')
        self.assertAlmostEqual(shell['heightM'],15.)
        self.assertAlmostEqual(shell['eta'],12/2.7754324584,places=3)
        end=struct.pack('<BIBB3fHB',1,47,100,1,10.,.5,20.,9,0)
        r=self.tick(12,packet(12,131,end))
        self.assertFalse(r['shells'])
        self.assertEqual(len(r['sources'][0]['fired']),1)

    def test_barrel_group_deduplicated_and_unknown_index_does_not_grant_reload(self):
        self.tick(1)
        r=self.tick(2,salvo(2,0)+salvo(2,32)+salvo(2,64)+salvo(2,32767))
        self.assertEqual(len(r['sources'][0]['fired']),1)
        r=self.tick(3,salvo(3,32767))
        self.assertEqual(len(r['sources'][0]['fired']),1)

    def test_stale_or_mismatched_identity_never_proves_a_cooldown(self):
        self.tick(0)
        self.assertEqual(self.tick(1,salvo(1,ammo=1)+salvo(1,shooter=48))['sources'],[])
        self.assertEqual(self.tick(2,salvo(2))['sources'][0]['id'],'512')
        self.world.game_clock+=2.
        self.world.sequence+=1
        self.assertEqual(self.observer.observe(self.world,{})['state'],'stale')
        self.world.battle_serial=4
        self.assertNotIn('sources',self.tick(5,vehicle=5))
        self.own.native_xz=(150.,10.)
        self.assertEqual(self.tick(6)['state'],'position_mismatch')
        self.own.native_xz=(10.,20.)
        self.tick(7)
        self.assertEqual(self.tick(8)['sources'],[])

    def test_mismatched_position_drops_turrets_and_impacts_on_reacquisition(self):
        self.tick(10)
        first=self.tick(11,salvo(11))
        self.assertTrue(first['sources'] and first['shells'])
        self.assertEqual(first['nativeOwnKm'],[.3,.6])
        self.own.native_xz=(25.,20.)
        self.assertEqual(self.tick(11.5)['state'],'position_mismatch')
        self.own.native_xz=(10.,20.)
        self.assertEqual(self.tick(12)['state'],'synchronizing')
        resumed=self.tick(12.5)
        self.assertEqual((resumed['sources'],resumed['shells']),([],[]))

    def test_gap_without_poll_and_disappearing_vehicle_drop_previous_evidence(self):
        self.tick(10)
        self.assertTrue(self.tick(11,salvo(11))['sources'])
        self.assertEqual(self.tick(13.5)['state'],'synchronizing')
        self.assertEqual(self.tick(14)['sources'],[])
        self.assertTrue(self.tick(14.5,salvo(14.5))['shells'])
        self.own.alive=False
        self.assertEqual(self.tick(15)['state'],'unbound')
        self.own.alive=True
        self.tick(15.5)
        self.assertEqual(self.tick(16)['sources'],[])

    def test_unknown_mount_projectile_implies_no_reload(self):
        self.tick(10)
        r=self.tick(11,salvo(11,gun=32767))
        self.assertEqual(r['sources'],[])
        self.assertEqual(len(r['shells']),1)

    def test_packet_errors_or_missing_file_do_not_block_the_director(self):
        self.assertEqual(self.observer.observe(self.world,{})['state'],'unavailable')
        self.tick(1)
        r=self.tick(2,packet(2,127,b'\x01'))
        self.assertEqual(r['malformed'],1)
        self.assertFalse(r['sources'])
        self.path.write_bytes(b'')
        self.assertEqual(self.tick(3)['state'],'unavailable')
        with self.assertRaises(ValueError):decode_groups(salvo(0)[12:-2])
        self.fact['batteries']['artillery'].append({'mounts':[{'reload_s':20.}]*2})
        self.assertIsNone(battery(self.fact))
