import json,struct,unittest
from math import cos,sin,radians
from pathlib import Path
from wows_autopilot.armor_geometry import parse_armor,geometric_normal,ap_angle_result
from wows_autopilot.armor_raycast import ArmorMesh


def plate(z,thickness,key):
    return {'vertices':[(-1,-1,z),(1,-1,z),(0,1,z)],'thickness_mm':thickness,'material_key':key}


class ArmorGeometryTests(unittest.TestCase):
    def test_exact_layer_keys_not_sum_of_material(self):
        blob=bytes(32)
        for layer in (1,2):
            head=bytearray(32);struct.pack_into('<I',head,0,(layer<<16)|46);struct.pack_into('<I',head,28,3)
            blob+=head+b''.join(struct.pack('<3f4B',*p,127,127,255,0) for p in ((0,0,0),(1,0,0),(0,1,0)))
        name=b'hull';header=struct.pack('<6I6q',0,0,0,0,0,1,0,0,0,0,0,72)
        prototype=struct.pack('<QQqq',len(blob),len(name),24+len(blob),32)
        raw=header+prototype+blob+name
        model=parse_armor(raw,{(1<<16)|46:100,(2<<16)|46:60})[0]
        self.assertEqual([t['thickness_mm'] for t in model['triangles']],[100,60])
        self.assertEqual(parse_armor(raw,{})[0]['triangles'][0]['thickness_mm'],None)
        for truncated in (raw[:50],raw[:-1]):
            with self.assertRaises(ValueError):parse_armor(truncated,{})

    def test_overmatch_checked_before_angle_ricochet(self):
        self.assertEqual(ap_angle_result(27,(1,0,0),(0,0,-1),406)['category'],'overmatch_bypasses_ricochet')
        self.assertEqual(ap_angle_result(32,(1,0,0),(0,0,-1),406)['category'],'angle_auto_ricochet')
        self.assertEqual(ap_angle_result(32,(1,0,0),(0,0,-1),460)['category'],'overmatch_bypasses_ricochet')

    def test_impact_angle_is_from_plate_normal_not_ship_bow(self):
        for angle,category in ((30,'no_angle_ricochet'),(45,'angle_possible_ricochet'),(60,'angle_auto_ricochet')):
            direction=(sin(radians(angle)),0,cos(radians(angle)))
            result=ap_angle_result(100,(0,0,3),direction,380)
            self.assertAlmostEqual(result['impact_angle_from_normal_degrees'],angle)
            self.assertEqual(result['category'],category)

    def test_nearest_surface_wins_regardless_of_input_order(self):
        mesh=ArmorMesh([plate(0,350,1),plate(2,27,2)])
        hit=mesh.first_hits((0,0,5),(0,0,-4))[0]
        self.assertEqual(hit['triangle_index'],1);self.assertEqual(hit['position'],(0,0,2))
        self.assertEqual(hit['distance_model_units'],3)

    def test_zero_and_unknown_front_surfaces_are_not_silently_skipped(self):
        for thickness in (0,None):
            mesh=ArmorMesh([plate(0,350,1),plate(2,thickness,2)])
            self.assertEqual(mesh.first_hits((0,0,5),(0,0,-1))[0]['triangle_index'],1)

    def test_coincident_materials_remain_ambiguous(self):
        mesh=ArmorMesh([plate(2,27,1),plate(2,32,2)])
        self.assertEqual(len(mesh.first_hits((0,0,5),(0,0,-1))),2)

    def test_miss_parallel_backwards_and_tree_nearest(self):
        mesh=ArmorMesh([plate(z,100,z) for z in range(30)])
        self.assertEqual(mesh.first_hits((0,0,40),(0,0,-1))[0]['triangle_index'],29)
        for origin,direction in (((3,0,40),(0,0,-1)),((0,0,40),(0,0,1)),((0,0,40),(1,0,0))):
            self.assertEqual(mesh.first_hits(origin,direction),[])

    def test_real_resource_matches_independent_count_and_exact_armor_keys(self):
        root=Path(__file__).resolve().parents[1]
        resource=root/'assets/armor/13699633/GSB038_Schlieffen_1944.geometry'
        if not resource.exists():self.skipTest('local copyrighted game resource unavailable')
        bundle=json.loads((root/'assets/parameters/13699633/PGSB210_Schlieffen.json').read_text())
        parsed=parse_armor(resource.read_bytes(),bundle['raw_ship']['A_Hull']['armor'])
        triangles=[t for model in parsed for t in model['triangles']]
        self.assertEqual(len(triangles),6217)
        self.assertEqual({t['thickness_mm'] for t in triangles if t['material_id']==46},{60,100})
        self.assertTrue(all(geometric_normal(t['vertices']) for t in triangles))
