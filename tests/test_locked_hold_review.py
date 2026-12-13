import copy,unittest
from tools.review_locked_hold import review

class LockedHoldReviewTests(unittest.TestCase):
    def fixture(self):
        rows=[]
        for n,distance in enumerate((10,12,15)):
            rows.append({'part':'bow','placement_state':'holding','target_id':2,'locked_ids':[2],
                'hold_observation':{'native_marker':{'behindCamera':False,'position':{'x':960+1200/distance,'y':530}},
                    'stage_size_ui_pixels':[1920,1080],'target_distance_km':distance,'target_heading_degrees':n*10,
                    'camera_frustum_angle':.14,'projected_part_error_ui_pixels':[30,0],
                    'input_events_total':10,'input_packets_since_hold':0}})
        summary={'capture_id':'fixture','parts':[{'part':'bow','hold_input_packets':0,'hold_seconds':12}]}
        return rows,summary

    def test_offset_stability_is_not_the_same_as_successful_initial_placement(self):
        rows,summary=self.fixture();part=review(rows,summary)['parts'][0]
        self.assertTrue(part['controller_input_free_hold_verified'])
        self.assertEqual(part['first_observed_placement_residual_ui_pixels'],30)
        self.assertEqual(part['horizontal_screen_offset_times_range']['relative_peak_to_peak'],0)
        self.assertEqual(part['native_marker_offset_peak_to_peak_ui_pixels'][0],40)
        self.assertFalse(review(rows,summary)['actual_weapon_hits_verified'])

    def test_changed_input_count_and_lost_lock_cannot_pass_a_hold_audit(self):
        rows,summary=self.fixture();rows[1]['hold_observation']['input_events_total']=11;rows[1]['locked_ids']=[]
        part=review(rows,summary)['parts'][0]
        self.assertFalse(part['controller_input_free_hold_verified'])
        self.assertFalse(part['correct_target_lock_throughout_observations'])

    def test_empty_recording_is_not_a_successful_hold(self):
        self.assertEqual(review([],{'parts':[]})['state'],'no_hold_observations')
