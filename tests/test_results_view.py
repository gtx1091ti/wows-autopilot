"""Recorded ROI measurements and synthetic crops only. No desktop access."""
from importlib.util import find_spec
import json
from pathlib import Path
from types import SimpleNamespace as NS
from unittest import TestCase,skipUnless
from unittest.mock import Mock

from PIL import Image

from wows_autopilot.results_view import button_regions, check_pair, scan_buttons


class ResultButtonTests(TestCase):
    def setUp(self):
        data=json.loads((Path(__file__).parent/'fixtures/port-results-13699633.json').read_bytes())
        data['changes']=[next(c for c in data['changes'] if c['seq']==323)]
        self.sample=data
        self.binding=NS(width=1920,height=1080,dpi=96,coordinate_space='physical_client_pixels')
        self.regions=button_regions(data,self.binding)
        self.labels=[('继续战斗！',(1578,1000)),('回到港口',(960,1000))]
        self.rects=[[45,41,146,31,3937]]

    def test_measured_positions_require_the_two_distinct_controls(self):
        self.assertEqual([r.box for r in self.regions],[(1464,944,1700,1038),(840,944,1080,1038)])
        self.assertEqual(check_pair(self.labels,self.rects,self.regions),[('继续战斗',(1578,1000))])
        for labels in [self.labels[:1],self.labels*2,self.labels[::-1][:1],
                       [('继续战斗',(960,1000)),self.labels[1]],
                       [self.labels[0],('回到港口',(960,965))]]:
            self.assertFalse(check_pair(labels,self.rects,self.regions))
        for shapes in [[],self.rects*2,[[45,41,146,31,250]],[[15,41,146,31,3937]]]:
            self.assertFalse(check_pair(self.labels,shapes,self.regions))

    def test_unverified_stage_cannot_inherit_regions(self):
        self.assertIsNone(button_regions(dict(self.sample,in_battle=True),self.binding))
        self.binding.width=1600
        self.assertIsNone(button_regions(self.sample,self.binding))
        self.binding.width=1920
        stage=self.sample['changes'][-1]['fields']['stage']['rows'][0]
        stage.update(width=1536,height=864,scale=1.25)
        self.assertIsNone(button_regions(self.sample,self.binding))

    @skipUnless(find_spec('cv2'),'packaged vision environment')
    def test_native_resolution_regions_are_sufficient_and_low_confidence_fails(self):
        a=Image.new('RGB',(236,94))
        a.paste((180,60,0),(45,41,191,72))
        b=Image.new('RGB',(240,94))
        def response(text,x,score):
            return [([[x,56]]*4,text,score*len(text)/(len(text)+1))],None
        for confidence in (.9248,.8527):
            engine=Mock(side_effect=[response('继续战斗!',114,confidence),response('回到港口',120,.9788)])
            capture=Mock(side_effect=[a,b])
            result=scan_buttons(capture,engine,self.regions)
            self.assertEqual(result,[('继续战斗',(1578,1000))] if confidence>.90 else [])
            self.assertEqual([call.args[0] for call in capture.call_args_list],list(self.regions))
