"""Reproduce two Kléber co-op observations without any client or OS input."""
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

from tools import run_director_training as host
from tests.test_knife_duty import boat,contact
from wows_autopilot.knife_geometry import XY, difference, unit
from wows_autopilot.knife_navigation import desired_bow
from wows_autopilot.knife_policy import Order
from wows_autopilot.ship_identity import KLEBER_FAMILY, KLEBER, SCHLIEFFEN


def frame():
    # Build 13699633, Ice Islands co-op. Identity values relabelled.
    return dict(own_ship=dict(alive=1,uiId=10,health={},status=dict(vehicle_id=88),
                    parameter_binding=dict(parameter_id=KLEBER,ui_id=10)),
                components={'global':dict(selfVehicle=[dict(entity_id=10,data={})]),
                            'visible_entities':{'10':dict(vehicle=dict(id=88),
                                health=dict(isAlive=True,value=26700.,max=26700.))}})


class KnifeLiveFrames(TestCase):
    def read(self,row,path='snapshot.json'):
        with patch.object(host,'_read_json',return_value=deepcopy(row)):
            return host.read(host.SOURCE/path)['own_ship']

    def test_full_frame_matches_own_ui_only(self):
        raw=frame()
        for pid in KLEBER_FAMILY:
            raw['own_ship']['parameter_binding']['parameter_id']=pid
            got=self.read(raw)
            self.assertEqual(got['health'],dict(health=26700.,maxHealth=26700.))
            self.assertEqual(got['health_source'],'own_ui_health_same_frame')
        self.assertEqual(self.read(raw,'projection-snapshot.json')['health'],{})
        self.assertEqual(self.read(raw,'paused-status.json')['health'],{})

    def test_unrelated_dead_or_invalid_health_never_authorizes(self):
        for variant in ('other_ship','wrong_entity','duplicate','wrong_vehicle','other_owner',
                        'dead','no_health','overflow','partial','direct','nan','not_alive'):
            raw=frame()
            ship=raw['own_ship']
            cells=raw['components']['visible_entities']['10']
            rows=raw['components']['global']['selfVehicle']
            if variant=='other_ship':ship['parameter_binding']['parameter_id']=SCHLIEFFEN
            if variant=='wrong_entity':rows[0]['entity_id']=11
            if variant=='duplicate':rows.append(rows[0])
            if variant=='wrong_vehicle':cells['vehicle']['id']=99
            if variant=='other_owner':ship['parameter_binding']['ui_id']=11
            if variant=='dead':cells['health']['isAlive']=False
            if variant=='no_health':cells['health']['value']=0.
            if variant=='overflow':cells['health']['value']=28000.
            if variant=='nan':cells['health']['value']=float('nan')
            if variant=='partial':ship['health']={'maxHealth':26700.}
            if variant=='direct':ship['health']=dict(health=10900.,maxHealth=26700.)
            if variant=='not_alive':ship['alive']=0
            with self.subTest(variant=variant):
                result=self.read(raw)
                self.assertEqual(ship['health'],result['health'])
                self.assertNotIn('health_source',result)
