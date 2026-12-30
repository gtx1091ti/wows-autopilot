import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from wows_autopilot.received_fire import ReceivedFire, SHELL, LOSS, projectile
from wows_autopilot.sandbox_replay_codec import SandboxReplayWriter, iter_frames


def event(index, name, args, **patch):
    return {**dict(capture_id='case',sequence=index,game_clock=12+index/10,session='A',
                   battle_serial=6,event=name,payload=dict(args=args)), **patch}


def frame(*items, own=101, actor=202, ui=42, pid=3539908432, session='A', serial=6):
    return dict(game_version='15,11,0,13699633',session=session,battle_serial=serial,
        sequence=13,probe_sampling=dict(capture_limits=dict(id='case')),
        own_ship=dict(teamId=0,status=dict(vehicle_id=own)),
        visible_ships=[dict(uiId=ui,teamId=1,parameter_binding=dict(ui_id=ui,parameter_id=pid))],
        components=dict(visible_entities={str(ui):dict(vehicle=dict(id=actor))}),
        battle_feedback=dict(enabled=True,handlers_available={SHELL:True,LOSS:True},
            last_sequence=max([e['sequence'] for e in items] or [0]),events=list(items)))


def shell(seq, attacker=202, victim=101, ammo=4149199696, amount=1403, **patch):
    return event(seq,SHELL,[victim,attacker,ammo,89,78,32768,amount,dict(x=8,y=.5,z=-5)],**patch)


class ReceiptTests(unittest.TestCase):
    def test_own_source_and_projectile_and_zero_contact_are_distinct(self):
        r=ReceivedFire('case')
        items=[shell(1,victim=202,attacker=101),shell(2),shell(3,amount=0,ammo=4147102544),
               event(4,LOSS,[101,dict(items=[dict(fields=dict(damage=1402.56,vehicleID=202))])])]
        r.observe(frame(*items))
        a=r.take(True)
        p,q,d=a['events']
        self.assertEqual((p['source_id'],p['source_vehicle'],p['parameter_id']),('42',202,3539908432))
        self.assertEqual((p['weapon'],p['ammo'],p['battery'],p['receipt_id']),('Artillery','HE','main',78))
        self.assertNotIn('shot_id',p)
        self.assertEqual(p['point_native_m'],[240.,15.,-150.])
        self.assertEqual((q['battery'],q['reported_damage']),('secondary',0))
        self.assertEqual(d['damage'],1402.56)
        self.assertNotIn('ammo',d)
        self.assertTrue(a['summary']['overlapping_reports'])
        self.assertEqual(a['summary']['contacts'],2)
        self.assertEqual(a['summary']['losses'][0]['damage'],1402.56)
        r.observe(frame(*items));self.assertEqual(r.take()['events'],[])

    def test_wrong_scope_does_not_consume_receipt_number(self):
        r=ReceivedFire('case')
        r.observe(frame(shell(1,capture_id='old'),shell(2,battle_serial=4)))
        r.observe(frame(shell(1),own=303))
        r.observe(frame(shell(1),session='prior'))
        r.observe(frame(shell(1),serial=7))
        self.assertEqual(r.take()['events'],[])
        r.observe(frame(shell(1),shell(2)))
        self.assertEqual(len(r.take()['events']),2)

    def test_late_source_and_identity_reuse_cannot_rewrite_event(self):
        r=ReceivedFire('case')
        r.observe(frame(shell(1,attacker=909),actor=202))
        a=r.take()['events'][0]
        self.assertEqual(a['relation'],'unknown')
        r.observe(frame(actor=909))
        self.assertEqual(r.take(True)['summary']['impacts'][0]['relation'],'enemy')
        self.assertNotIn('source_id',a)
        r.observe(frame(shell(2,attacker=909),actor=909,ui=77))
        b=r.take(True)
        self.assertEqual(b['events'][0]['relation'],'unknown')
        self.assertNotIn('source_id',b['summary']['impacts'][0])

    def test_direct_projectiles_have_distinct_classes(self):
        for shot,kind,ammo in ((4293346096,'Rocket','AP'),(4055843824,'Bomb','HE'),
                (4252386096,'Torpedo','torpedo'),(4283417584,'Artillery','AP'),(1,'unknown','unknown')):
            self.assertEqual(projectile(None,shot),(kind,ammo,None))

    def test_archive_recovers_missing_only_and_replay_includes_final_totals(self):
        r=ReceivedFire('case')
        with TemporaryDirectory() as temp:
            file=Path(temp)/'battle.jsonl.zst'
            records=Path(temp)/'full.jsonl'
            rows=[frame(shell(i)) for i in range(1,4)]
            records.write_text(''.join(json.dumps(s)+'\n' for s in rows),'utf8')
            with SandboxReplayWriter(file) as writer:
                for i in [0,2]:
                    r.observe(rows[i])
                    writer.write_frame(dict(received_fire=r.take()))
                r.finish(records);r.finish(records)
                writer.write_frame(dict(received_fire=r.take(True)))
            a,b,c=[q['received_fire']for q in iter_frames(file,strict=True)]
        self.assertEqual([len(t['events'])for t in [a,b,c]],[1,1,1])
        self.assertEqual((b['missing_sequences'],c['missing_sequences']),(1,0))
        self.assertEqual([c['events'][0]['sequence'],c['events'][0]['recovered']],[2,True])
        self.assertEqual(c['summary']['contacts'],3)
        self.assertEqual(c['summary']['recovered'],1)
        self.assertEqual(c['summary']['impacts'][0]['reported_damage'],4209)

    def test_missing_or_ambiguous_sources_and_bad_input_do_not_create_gun_permission(self):
        r=ReceivedFire('case')
        r.observe(frame(shell(1,amount=-13),shell(2,attacker=0),shell(3,ammo=1),
                        event(4,LOSS,[101,dict(items=[dict(fields=dict(damage=20))])])))
        result=r.take()
        self.assertEqual(result['rejected'],1)
        self.assertEqual(result['events'][0]['relation'],'unknown')
        self.assertEqual(result['events'][1]['weapon'],'unknown')
        self.assertEqual(result['events'][2]['relation'],'unknown')
        self.assertNotIn('aim',result)
