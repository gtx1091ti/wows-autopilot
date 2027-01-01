"""No client, game inputs or absolute game paths. Use one existing physical measurement."""
from contextlib import closing
from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

from wows_autopilot import aim_policies,plate_views
from wows_autopilot.client_data import armor,catalogue,roster,task
from wows_autopilot.client_data.profile import ROOT,SCHEMA_BUILD
from wows_autopilot.duty_plan import COOP
from wows_autopilot.fixed_ammo import sap_pair,fixed_round
from wows_autopilot.fleet_weapons import battery
from wows_autopilot.ship_identity import MARCEAU,BARBIANO
from verify_local_preheat import compare_cells


class ContactCache(unittest.TestCase):
    def setUp(self):
        temp=TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        work=Path(temp.name)
        self.workspace=work
        self.pid=4276041424
        self.db=catalogue.Catalogue(work/'registry.sqlite')
        atlas=plate_views.manifest(ROOT)
        name,key=next(iter(atlas['ships'][str(self.pid)]['variants'].items()))
        spec=dict(key=key,geometry=atlas['planes'][key]['geometry'])
        meta=dict(atlas['planes'][key])
        panels=plate_views._panels(ROOT)[meta.pop('section')].tobytes()
        with (ROOT/'assets/fleet/plate-views'/(key[0]+'.bin')).open('rb') as f:
            f.seek(meta.pop('offset'))
            content=f.read(meta['size'])
        meta.update(panel_sha256=catalogue.digest(panels),key=key)
        with closing(self.db.connect()) as db,db:
            db.execute('INSERT INTO armor VALUES(?,?,?,?)',
                       (armor.fingerprint(spec),catalogue.encoded(meta),content,panels))
        fact=json.loads((ROOT/'output/live-expanded-ship-catalog.json').read_bytes())['ships'][str(self.pid)]
        row=dict(id=self.pid,status='candidate',kind=fact['kind'],group='upgradeable',
                 recipes={name:spec},fact=fact)
        other=dict(id=7777,status='excluded',group='event')
        self.rev=self.db.activate(SCHEMA_BUILD,'test',atlas['source_sha256'],{self.pid:row,7777:other})
        self.client=SimpleNamespace(build=SCHEMA_BUILD,stamp=lambda payload:'test',parameter_file=lambda:b'')
        self.match=roster.Match(SCHEMA_BUILD,'stable',1,COOP,MARCEAU,(self.pid,self.pid,7777,999))
        self.he=fixed_round(MARCEAU,battery(MARCEAU)['shells']['HE']['id'])

    def create(self):
        return task.Task(self.db,self.client,self.workspace,revision=self.rev)

    def test_only_bound_hulls_warm_and_fitted_blocks_never_leak(self):
        with self.create() as duty:
            first=duty.warm(self.match,(self.he,))
            self.assertEqual(set(first.dimensions),{self.pid})
            self.assertEqual(first.stats['built'],1)
            self.assertEqual(first.stats['plates']['reused'],1)
            self.assertGreater(compare_cells(first),0)
            second=duty.warm(replace(self.match,serial=2),(replace(self.he,range_km=self.he.range_km+.001),))
            self.assertFalse(first.root.exists())
            self.assertEqual((second.stats['built'],second.stats['reused']),(0,1))
            changed=replace(self.he,spread=self.he.spread*.93)
            last=duty.warm(replace(self.match,serial=3),(changed,))
            self.assertEqual(last.stats['built'],1)
            self.assertGreater(compare_cells(last),0)
            with self.assertRaises(ValueError):duty.warm(self.match,(self.he,))
            duty.end_match()
            self.assertFalse(last.root.exists())
            self.assertEqual(len(duty.blocks),2)
        self.assertFalse(duty.path.exists())
        self.assertFalse(duty.blocks or duty.recipes)
        with self.assertRaises(RuntimeError):duty.warm(self.match,(self.he,))
        with self.create() as fresh:
            self.assertEqual(fresh.warm(self.match,(self.he,)).stats['built'],1)

    def test_alternate_sap_both_modes_and_no_fictitious_he_columns(self):
        with self.create() as duty:
            both=sap_pair(BARBIANO)
            battle=replace(self.match,own=BARBIANO)
            with self.assertRaises(ValueError):duty.warm(battle,both[:1])
            result=duty.warm(battle,both)
            self.assertGreater(compare_cells(result),0)
            doc=aim_policies.manifest(result.root)
            self.assertEqual(doc['he_count'],0)
            self.assertEqual(len(doc['batteries']),2)
            self.assertGreater(doc['sap_count'],0)

    def test_unfamiliar_fit_keeps_original_exact_integration_path(self):
        with self.create() as duty:
            odd=replace(self.he,spread=self.he.spread*.955)
            result=duty.warm(self.match,(odd,))
            self.assertIsNone(aim_policies._binding(ROOT,odd))
            self.assertIsNone(aim_policies._binding(result.root,odd))
            self.assertTrue(plate_views.hull_keys(result.root,self.pid,'Battleship'))

    def test_cancelled_partial_work_is_never_selected(self):
        with self.create() as duty:
            with self.assertRaises(InterruptedError):
                duty.warm(self.match,(self.he,),cancelled=lambda:True)
            self.assertTrue(duty.closed)
            self.assertFalse(duty.path.exists())
            self.assertIsNone(duty.current)
            self.assertFalse(duty.blocks or duty.recipes)

    def test_reject_wrong_source_and_owner_before_computing(self):
        with self.create() as duty:
            with self.assertRaises(ValueError):duty.warm(replace(self.match,build='99999999'),(self.he,))
            with self.assertRaises(ValueError):duty.warm(replace(self.match,own=BARBIANO),(self.he,))
        self.client.stamp=lambda data:'changed'
        with self.assertRaises(ValueError),self.create():
            self.fail('changed resource silently reused')
