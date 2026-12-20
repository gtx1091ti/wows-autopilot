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


def salvo(t,gun=0,ammo=4238328784,shooter=47):
    b=struct.pack('<BIIiB',1,ammo,shooter,20,1)
    b+=SHELL.pack(100.,.6,210.,.1,836.,10.,.5,20.,9,gun,12.,0.,215.)
    return packet(t,127,b)


class ObservationTests(unittest.TestCase):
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
