from copy import deepcopy
from math import atan, radians, tan
import unittest

from tests import test_projection_geometry as geometry
from wows_autopilot.viewport_contract import ClientRect
from wows_autopilot.viewport_evidence import compare_views, ViewportEvidence


class ViewEvidenceTests(unittest.TestCase):
    def test_rounded_short_stage_requires_verified_full_mapping_at_capture_time(self):
        projection,rect=self.embedded((1920,1200),wide=False)
        stage=projection['target_reference']['stage']
        client=(1920,1200)
        # A non-integral scale makes 1920 x 1200 correspond to 1097 x 686.
        stage.update(width=1097,height=686,scale=1.75)
        for point in projection['points']:
            pos=point['screen']['position']
            pos.update(x=pos['x']*1097/1536,y=pos['y']*686/960)
        with self.assertRaises(ValueError):
            compare_views(projection,client,rect)
        mapping=dict(client_width_px=1920,client_height_px=1200,hud_rect_px=(0,0,1920,1200),
                     stage_width_ui=1097,stage_height_ui=686,ui_to_client_scale=1.75,
                     state='verified_stage_client_mapping',logical_size_rounded=True)
        reader=ViewportEvidence()
        reader.observe(dict(projection=projection,source_frame=7),mapping,defer=True)
        mapping['stage_width_ui']=1098
        with self.assertRaises(ValueError):
            compare_views(projection,client,rect,mapping=mapping)
        result,=reader.drain()
        self.assertEqual(result['source_frame'],7)
        self.assertFalse(result['inputs_allowed'])
        self.assertTrue(result['fits']['content']['consistent'])

    def embedded(self, client_size, *, wide):
        w,h=client_size
        k=1.25
        x,y=(w-1920)//2,(h-1080)//2
        rect=ClientRect(x,y,1920,1080)
        angle=2*atan(tan(radians(20))*16/9) if wide else .1381
        p,_,_=geometry.ProjectionGeometryTests().fixture(fov=angle)
        ref=p['target_reference']
        ref['camera'].update(isBinocular=not wide,
                             frustumAngle=radians(40)*16/9 if wide else angle)
        ref['stage'].update(width=w/k,height=h/k,scale=k)
        for point in p['points']:
            pos=point['screen']['position']
            pos.update(x=(pos['x']+x)/k,y=(pos['y']+y)/k)
        return p,rect

    def test_paired_top_bottom_bands_can_be_ambiguous(self):
        for wide in (False,True):
            p,rect=self.embedded((1920,1200),wide=wide)
            original=deepcopy(p)
            report=compare_views(p,(1920,1200),rect)
            self.assertFalse(report['inputs_allowed'])
            self.assertEqual(report['state'],'ambiguous')
            self.assertEqual(p,original)

    def test_paired_side_bands_reject_full_width_hypothesis(self):
        for wide in (False,True):
            p,rect=self.embedded((3840,1080),wide=wide)
            report=compare_views(p,(3840,1080),rect)
            self.assertEqual(report['state'],'content')
            self.assertFalse(report['inputs_allowed'])
            p['points'][-1]['screen']['position']['y']+=5
            self.assertEqual(compare_views(p,(3840,1080),rect)['state'],'inconsistent')

    def test_never_assume_offset_for_unconfirmed_hud(self):
        p,rect=self.embedded((1920,1080),wide=False)
        self.assertEqual(compare_views(p,(1920,1080),rect)['state'],'full')
        with self.assertRaises(ValueError):compare_views(p,(1920,1080),ClientRect(100,0,1700,1080))
        with self.assertRaises(ValueError):compare_views(p,(1920,1200),ClientRect(0,60,1920,1080))
        p['target_reference']['camera']['isAnimating']=True
        with self.assertRaises(ValueError):compare_views(p,(1920,1080),rect)

    def test_deferred_projection_work_is_bounded_and_drained_once(self):
        from unittest.mock import patch
        reader=ViewportEvidence()
        context=dict(client_width_px=3840,client_height_px=1080)
        p,_=self.embedded((3840,1080),wide=True)
        with patch('wows_autopilot.viewport_evidence.compare_views',side_effect=AssertionError):
            for i in range(6):
                reader.reset_viewport()
                for n in range(5):
                    self.assertIsNone(reader.observe(dict(projection=p,source_frame=i*5+n),context,defer=True))
        reviews=list(reader.drain())
        self.assertEqual(len(reviews),12)
        self.assertTrue(all(r['state']=='content' for r in reviews))
        self.assertEqual(list(reader.drain()),[])
        self.assertNotIn('world_position',str(reviews))

    def test_sampling_is_limited_per_mode_and_never_emits_raw_points(self):
        reader=ViewportEvidence()
        context=dict(client_width_px=1920,client_height_px=1200)
        self.assertIsNone(reader.observe({},context))
        for wide in (False,True):
            projection,_=self.embedded((1920,1200),wide=wide)
            samples=[reader.observe(dict(projection=projection,source_frame=n),context)
                     for n in (1,1,2,3,4)]
            self.assertEqual([s['source_frame'] for s in samples if s],[1,2,3])
            self.assertFalse(samples[0]['inputs_allowed'])
            self.assertEqual(samples[0]['state'],'ambiguous')
            self.assertNotIn('world_position',str(samples))
