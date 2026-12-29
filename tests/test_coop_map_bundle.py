"""Exercise the distributed data, not a developer's extra client resources."""
from contextlib import ExitStack
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
from unittest import TestCase
from zipfile import ZipFile

import numpy as np
from PIL import Image

from wows_autopilot.duty_plan import ASYM,COOP
from wows_autopilot.training_scope import validate_asymmetric_battle_binding

ROOT=Path(__file__).resolve().parents[1]
BUILD='13699633'
EXTRA={'01_solomon_islands':30,'04_Archipelago':30,'10_NE_big_race':30,
       '33_new_tierra':24,'34_OC_islands':24,'37_Ridge':48,'55_Seychelles':48,
       '56_AngelWings':48,'58_RidgeNew':48}


class SurfaceMapDistributionTests(TestCase):
    @classmethod
    def setUpClass(cls):
        packs=ROOT/'runtime-data'
        stack=ExitStack()
        cls.addClassCleanup(stack.close)
        cls.index={}
        for name,entries in json.loads((packs/'files.json').read_bytes()).items():
            archive=stack.enter_context(ZipFile(packs/name))
            if set(archive.namelist())!=set(entries) or len(entries)!=len(archive.namelist()):
                raise ValueError('invalid archive index '+name)
            for key,digest in entries.items():
                if key in cls.index:raise ValueError('duplicate distribution path '+key)
                cls.index[key]=(archive,digest)

    def raw(self,name):
        archive,digest=self.index[name]
        raw=archive.read(name)
        self.assertEqual(sha256(raw).hexdigest(),digest,name)
        return raw

    def test_supplement_matches_images_fields_and_ballistic_sources(self):
        catalog=json.loads(self.raw('output/map-catalog.json'))
        dims=json.loads(self.raw(f'assets/maps/{BUILD}/static-map-dimensions.json'))['maps']
        fields=json.loads(self.raw('output/wp-reports/C1-field-cache-bindings.json'))
        self.assertEqual(set(catalog['maps']),set(dims))
        self.assertEqual(len(dims),40)
        self.assertEqual(sum(len(e['variants']) for e in catalog['maps'].values()),52)
        names={e['map'] for e in fields}
        self.assertEqual(len(fields),len(names))
        self.assertEqual(names,{'IDS_'+k.upper() for k in dims if k!='spaces/00_co_ocean'})
        for name,width in EXTRA.items():
            with self.subTest(name=name):
                folder=f'assets/maps/{BUILD}/{name}/'
                key='spaces/'+name.lower()
                entry=catalog['maps'][key]
                self.assertEqual(entry['resource_space'],'spaces/'+name)
                self.assertEqual(entry['variants'],[])
                self.assertEqual(entry['terrain']['sha256'],sha256(self.raw(folder+'space.settings')).hexdigest())
                self.assertEqual((dims[key]['width_km'],dims[key]['height_km']),(width,width))
                data=json.loads(self.raw(folder+'visualization-manifest.json'))
                for part in ('minimap.png','minimap_water.png','space.settings'):
                    self.assertEqual(data['resources'][part]['sha256'],sha256(self.raw(folder+part)).hexdigest())
                columns=json.loads(self.raw(folder+'terrain-columns.json'))
                self.assertEqual((columns['space'],columns['build']),(name,BUILD))
                self.assertEqual(columns['sourceSha256'],json.loads(self.raw(folder+'manifest.json'))['resources']['terrain.bin']['sha256'])
                coast=json.loads((ROOT/f'assets/ballistics/{BUILD}/coasts/{name}.json').read_bytes())
                self.assertEqual(coast['source'],columns['digest'])
                field,=[e for e in fields if e['map']=='IDS_'+key.upper()]
                self.assertEqual(field['source_image_sha256'],data['resources']['minimap.png']['sha256'])
                payload=self.raw(field['field'])
                self.assertEqual(sha256(payload).hexdigest(),field['sha256'])
                with np.load(BytesIO(payload),allow_pickle=False) as grid, Image.open(BytesIO(self.raw(folder+'minimap.png'))) as image:
                    self.assertEqual((float(grid['width']),float(grid['height'])),(width,width))
                    values=grid['field']
                    self.assertTrue(np.isfinite(values).all())
                    # At every minimap pixel centre, verify the sign of the
                    # exact distance field independently of shell heights.
                    np.testing.assert_array_equal(values[1::2,1::2]<=0,np.asarray(image.getchannel('A'))>0)

    def test_real_ridge_identity_and_no_cross_mode_approval(self):
        catalog=json.loads(self.raw('output/map-catalog.json'))
        native=dict(battleType='CooperativeBattle',battleTypeGameParamsId=0,
                    mapName='IDS_SPACES/58_RIDGENEW',scenario='armsrace_coop',isReplayPlaying=False)
        def bind(mode,**changes):
            return validate_asymmetric_battle_binding(dict(native,**changes),build=BUILD,
                  map_name=native['mapName'],duty_mode=mode,catalog=catalog)
        actual=bind(COOP)
        self.assertEqual(actual['terrain_sha256'],catalog['maps']['spaces/58_ridgenew']['terrain']['sha256'])
        for invalid in (dict(scenario='asymm_3point_coop'),dict(isReplayPlaying=True),
                        dict(battleType='TrainingBattle'),dict(mapName='IDS_SPACES/37_RIDGE')):
            with self.assertRaises(ValueError):bind(COOP,**invalid)
        with self.assertRaises(ValueError):
            bind(ASYM,battleType='AsymBattles',battleTypeGameParamsId=4273843120,scenario='asymm_3point_coop')
