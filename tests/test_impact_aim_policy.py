import unittest
from math import pi,cos,sin
from wows_autopilot.impact_aim_policy import impact_pose,candidate_groups,select_impact_region
from wows_autopilot.structured_lead import relative_lead
from wows_autopilot.coarse_aim_points import ShipDimensions,region_anchors


def pose(angle=0.,distance=12.,end='bow'):
    return {'aspect_degrees':angle,'range_km':distance,'exposed_end':end,'incoming_local_xz':(1.,-.2)}


class GeometryFixture:
    source_hash='synthetic-angle-fixture'
    def evaluate(self,incoming,parts):
        # Aft half has a more favorable modeled plate angle in this fixture.
        return [{'part':p,'clear_angle_scenarios':4,'unknown_scenarios':0,'auto_ricochet_scenarios':0,
            'scenarios':[{'contacts':[{'impact_angle_from_normal_degrees':10. if p.startswith('aft') else 20.}]}]} for p in parts]


class ImpactAimPolicyTests(unittest.TestCase):
    def state(self):
        return {'context':('s',1),'target_id':7,'observed_at':100.,'position_km':(0.,10.),
            'velocity_km_s':(0.,0.),'heading_radians':0.,'turn_rate_rad_s':0.,
            'net_longitudinal_acceleration_km_s2':0.,'speed_cap_km_s':.1,
            'acceleration_evidence':{'acceleration_supported':False}}

    def test_battleship_angle_and_distance_boundaries(self):
        for distance in (4.001,16.,25.):
            for angle in (0.,30.,45.):
                self.assertEqual(candidate_groups('Battleship',pose(angle,distance))[0],('superstructure',))
        self.assertIn('forward_waterline_belt',candidate_groups('Battleship',pose(45.01,16.))[0])
        self.assertIn('forward_upper_belt',candidate_groups('Battleship',pose(60.,16.001))[0])
        self.assertFalse(any('waterline' in p for g in candidate_groups('Battleship',pose(80.,20.)) for p in g))

    def test_cruiser_and_carrier_ends_are_low_at_all_ranges(self):
        for kind in ('Cruiser','AirCarrier','AircraftCarrier'):
            for distance in (2.,16.,25.):
                for end in ('bow','stern'):
                    self.assertEqual(candidate_groups(kind,pose(20.,distance,end))[0],(end+'_low',))
                self.assertIn('forward_waterline_belt',candidate_groups(kind,pose(70.,distance))[0])

    def test_destroyer_never_uses_waterline_or_high_superstructure(self):
        for angle in (0.,45.,90.):
            for end in ('bow','stern'):
                result=select_impact_region('Destroyer',pose(angle,12.,end),None)
                self.assertEqual(result['selected_part'],'mid_upper_hull')
        anchors=region_anchors(ShipDimensions(130,3))
        self.assertEqual(anchors['mid_upper_hull'][2],0.)
        self.assertGreater(anchors['mid_upper_hull'][1],anchors['waterline_belt'][1])
        self.assertLess(anchors['mid_upper_hull'][1],anchors['superstructure'][1])

    def test_geometry_can_choose_farther_half_with_better_incidence(self):
        result=select_impact_region('Battleship',pose(60.,12.,'bow'),GeometryFixture())
        self.assertEqual(result['selected_part'],'aft_waterline_belt')
        self.assertFalse(result['expected_damage_modelled'])
        self.assertFalse(result['exact_citadel_location_known'])

    def test_coarse_history_holds_only_a_still_eligible_anchor(self):
        def choose(angle,distance,end,previous=None):
            observed=dict(pose(angle,distance,end),half_anchor_km=.090864)
            result=select_impact_region('Battleship',observed,None,
                previous_part=previous,coarse_dimensions_only=True)
            self.assertFalse(result['weapon_release_authorized'])
            self.assertTrue(any(result['selected_part'] in g for g in result['candidate_groups']))
            return result['selected_part']
        # Consecutive samples of 40474. The chosen half remains usable when
        # the centre moves a few degrees across either decision boundary.
        self.assertEqual(choose(89.3,2.604,'stern','forward_waterline_belt'),'forward_waterline_belt')
        self.assertEqual(choose(43.01,1.495,'stern','aft_waterline_belt'),'aft_waterline_belt')
        self.assertEqual(choose(43.01,1.495,'stern'),'superstructure')
        self.assertEqual(choose(43.01,1.495,'stern','forward_waterline_belt'),'superstructure')
        self.assertEqual(choose(18.,1.495,'stern','aft_waterline_belt'),'superstructure')
        self.assertEqual(choose(59.5,2.47,'bow','superstructure'),'forward_waterline_belt')
        self.assertEqual(choose(89.,16.1,'bow','forward_waterline_belt'),'forward_upper_belt')
        self.assertEqual(candidate_groups('Cruiser',pose(0.,2.))[0],('bow_low',))

    def test_future_heading_changes_end_on_decision(self):
        state=self.state();state['heading_radians']=50*pi/180;state['turn_rate_rad_s']=-2*pi/180
        future=impact_pose(state,(0.,20.),5.)
        self.assertAlmostEqual(future['aspect_degrees'],40.)
        self.assertEqual(candidate_groups('Battleship',future)[0],('superstructure',))

    def test_firing_origin_is_fixed_and_future_range_is_used(self):
        state=self.state();state['position_km']=(0.,16.2);state['velocity_km_s']=(0.,-.1)
        future=impact_pose(state,(0.,0.),5.)
        self.assertAlmostEqual(future['range_km'],15.7)
        self.assertEqual(future['exposed_end'],'stern')

    def test_half_anchor_rotates_with_impact_pose(self):
        state=self.state();state['turn_rate_rad_s']=pi/10
        lead=relative_lead(state,ShipDimensions(200,6),5.,native_unit_km=.03,aim_part='forward_waterline_belt')
        self.assertAlmostEqual(lead['offset_native_world'][0],.18*200/15)
        self.assertAlmostEqual(lead['offset_native_world'][2],0.,places=7)

    def test_unknown_ship_kind_is_not_assumed_battleship(self):
        self.assertIsNone(select_impact_region('Unknown',pose(60),GeometryFixture())['selected_part'])

    def test_recorded_des_moines_small_angle_advantage_does_not_reverse_region(self):
        class RecordedGeometry:
            source_hash='recorded-incidence-summary'
            angles={'forward_waterline_belt':14.112744690464211,'aft_waterline_belt':14.827900500942327}
            def evaluate(self,incoming,parts):
                return [{'part':p,'clear_angle_scenarios':4,'unknown_scenarios':0,'auto_ricochet_scenarios':0,
                    'scenarios':[{'contacts':[{'impact_angle_from_normal_degrees':self.angles[p]}]}]} for p in parts]
        geometry=RecordedGeometry()
        first=select_impact_region('Cruiser',pose(80.2543),geometry)
        self.assertEqual(first['selected_part'],'forward_waterline_belt')
        geometry.angles={'forward_waterline_belt':13.581128507963559,'aft_waterline_belt':11.253099862923603}
        next_=select_impact_region('Cruiser',pose(85.6039),geometry,previous_part=first['selected_part'])
        self.assertEqual(next_['selected_part'],'forward_waterline_belt')
        self.assertEqual(next_['reason'],'held_region_with_equivalent_angle_support')

    def test_region_hold_yields_to_policy_changes_and_material_angle_gain(self):
        previous='forward_waterline_belt'
        self.assertEqual(select_impact_region('Battleship',pose(30),GeometryFixture(),previous_part=previous)['selected_part'],
                         'superstructure')
        self.assertIn('upper_belt',select_impact_region('Battleship',pose(70,17),GeometryFixture(),previous_part=previous)['selected_part'])
        self.assertEqual(select_impact_region('Cruiser',pose(70),GeometryFixture(),previous_part=previous)['selected_part'],
                         'aft_waterline_belt')

    def test_region_hold_does_not_keep_a_worse_categorical_score(self):
        class ImprovedGeometry(GeometryFixture):
            def evaluate(self,incoming,parts):
                reports=super().evaluate(incoming,parts)
                for r in reports:
                    if r['part'].startswith('forward'):r['clear_angle_scenarios']=1
                return reports
        result=select_impact_region('Cruiser',pose(70),ImprovedGeometry(),previous_part='forward_waterline_belt',switch_margin_degrees=90)
        self.assertEqual(result['selected_part'],'aft_waterline_belt')


if __name__=='__main__':unittest.main()
