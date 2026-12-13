import unittest
from wows_autopilot.structured_lead import relative_lead,place_relative_lead
from wows_autopilot.coarse_aim_points import ShipDimensions


class StructuredLeadTests(unittest.TestCase):
    def test_translation_does_not_recompute_or_double_count_lead(self):
        state={'context':('s',1),'target_id':7,'observed_at':100.,'velocity_km_s':(.06,0.),'heading_radians':0.,
            'turn_rate_rad_s':0.,'acceleration_evidence':{'acceleration_supported':False},'net_longitudinal_acceleration_km_s2':0.,'speed_cap_km_s':.1}
        lead=relative_lead(state,ShipDimensions(280,6),6.,native_unit_km=.03)
        measurement={'target_ui_id':7,'observed_game_clock':100.5,'position_native':[1,0,10]}
        point=place_relative_lead(measurement,lead,100.5)
        self.assertAlmostEqual(point[0],13.)
        self.assertFalse(lead['waiting_travel_added'])
        measurement['position_native'][0]=3
        self.assertAlmostEqual(place_relative_lead(measurement,lead,100.5)[0],15.)
        with self.assertRaisesRegex(ValueError,'expired'):place_relative_lead(measurement,lead,102.)
        measurement['target_ui_id']=8
        with self.assertRaisesRegex(ValueError,'target changed'):place_relative_lead(measurement,lead,100.5)


if __name__=='__main__':unittest.main()
