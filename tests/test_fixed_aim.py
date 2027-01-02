"""Recorded build 13699633 policy checks, no game processes or input."""
import math
from dataclasses import replace
import unittest
from unittest.mock import patch

import numpy as np

from wows_autopilot import aim_policies
from wows_autopilot.client_data import task
from wows_autopilot.coarse_aim_points import ShipDimensions, region_anchors
from wows_autopilot.fixed_aim import (POINTS, _projected, _scores, plate_value, plate_field,
        select_region, weighted_area)
from wows_autopilot.fixed_ammo import fixed_round, observed_round, sap_pair
from wows_autopilot.fleet_weapons import ROOT, weapons_catalog
from wows_autopilot.main_factory import load_fixed_aim, load_main_models
from wows_autopilot.plate_views import (contact_plane, hull_keys, plane, manifest, FALL, SPACING)
from wows_autopilot.section_evidence import FRESH,STRUCTURE_REDUCED,CASEMATE,BOW,STERN
from wows_autopilot.ship_identity import PORT_SHIPS

ARNO,MARCEAU,KHABA,DELNY=3550361328,4074649424,4179506640,3864933840
CASTILLA,HENRI,YAMATO,SCHLIEFFEN,NAPOLI=4179539376,4179539792,4276041424,4074714928,3760109296
REGULAR,HIGH=sap_pair(ARNO)
HE=fixed_round(MARCEAU,4222600016)


def pose(deg,km):
    a=math.radians(deg)
    return dict(aspect_degrees=math.degrees(math.atan2(abs(math.sin(a)),abs(math.cos(a)))),
                exposed_end='bow' if math.cos(a)>=0 else 'stern',flight_time_s=.65*km,
                incoming_local_xz=(-math.sin(a)*km,-math.cos(a)*km),range_km=km)


def shell_frame(shot):
    return dict(game_version='15,11,0,13699633',own_ship=dict(
        parameter_binding=dict(parameter_id=shot.ship),fire_control=dict(
            selected_ammo_ids=dict(main=shot.ammo),ammo_parameters=dict(main=dict(
                id=shot.ammo,ammoType=shot.kind,bulletSpeed=shot.physics[0])))))


class Profiles(unittest.TestCase):
    def test_registered_he_and_explicit_sap_modes(self):
        self.assertEqual((REGULAR.penetration_mm,HIGH.penetration_mm),(26,34))
        self.assertEqual(REGULAR.physics,HIGH.physics)
        self.assertEqual((REGULAR.ricochet_start,REGULAR.ricochet_always),(60.,75.))
        self.assertNotEqual(REGULAR.reload_s,HIGH.reload_s)
        self.assertEqual(REGULAR.arc_id,HIGH.arc_id)
        self.assertEqual(REGULAR.pattern(8.),HIGH.pattern(8.))
        self.assertIsNone(fixed_round(MARCEAU,REGULAR.ammo))
        self.assertIsNone(fixed_round(ARNO,HE.ammo))
        self.assertTrue({ARNO,MARCEAU,KHABA,DELNY}<=set(PORT_SHIPS))
        self.assertEqual({s.ammo for s in sap_pair(ARNO)},
                         {a['id'] for a in weapons_catalog()[str(ARNO)]['shells'].values()})
        for pid in set(PORT_SHIPS)-{ARNO}:
            shot=fixed_round(pid,weapons_catalog()[str(pid)]['shells']['HE']['id'])
            self.assertEqual(shot.kind,'HE')
            self.assertFalse(sap_pair(pid))
            for fit in ({},{'GMPenetrationCoeffHE':1.25,'GMIdealRadius':.93}):
                # The release prepares its own tables before each battle, on this grid.
                shell=shot.fitted(modifiers=fit)
                reaches=task._grids()[aim_policies.signature(shell)]
                self.assertIn(task.grid_profile(shell).range_km,reaches)
                self.assertLess(min(abs(r-shell.range_km) for r in reaches),.05001)

    def test_development_batteries_have_matching_flight_tables(self):
        for pid,aid,pen in ((MARCEAU,4222600016,21),(KHABA,4227842512,22),
                            (DELNY,4092576208,22),(ARNO,HIGH.ammo,34)):
            core=load_fixed_aim(ROOT,pid,aid)
            self.assertEqual(core.surface_round.penetration_mm,pen)
            self.assertEqual(core.visibility.ammo_id,aid)
        with self.assertRaises(ValueError):
            load_fixed_aim(ROOT,MARCEAU,HIGH.ammo)

    def test_installed_penetration_and_observed_override_only_once(self):
        gear=dict(ship=MARCEAU,effects=dict(GMPenetrationCoeffHE=1.25,GMIdealRadius=.93))
        fitted=HE.fitted(gear)
        self.assertAlmostEqual(fitted.penetration_mm,26.25)
        self.assertGreater(fitted.pattern(4)[0],0.)
        self.assertLess(fitted.pattern(8)[0],HE.pattern(8)[0])
        f=shell_frame(HE)
        f['own_ship']['fire_control']['ammo_modifiers']=dict(GMPenetrationCoeffHE=1.)
        self.assertEqual(observed_round(f,gear).penetration_mm,21.)
        self.assertEqual(HIGH.fitted(modifiers=gear['effects']).penetration_mm,34.)
        with self.assertRaises(ValueError):
            HIGH.fitted(gear)
        f['own_ship']['fire_control']['ammo_parameters']['main']['bulletSpeed']=100.
        self.assertIsNone(observed_round(f,gear))

    def test_module_and_range_skill_never_stack_over_observed_range(self):
        pid=4076812080
        shell=fixed_round(pid,weapons_catalog()[str(pid)]['shells']['HE']['id'])
        proof=dict(ship=pid,fire_control_unit=3535187760,effects={'GMMaxDist':1.16,'GMIdealRadius':.93})
        self.assertAlmostEqual(shell.fitted(proof).range_km,shell.range_km*1.16*1.10)
        self.assertEqual(shell.fitted(proof,range_km=18.2).range_km,18.2)
        self.assertEqual(shell.fitted(proof,modifiers={'GMIdealRadius':.89}).spread,.89)
        with self.assertRaises(ValueError):shell.fitted(dict(proof,fire_control_unit=42))

    def test_nominal_thickness_ricochet_and_overmatch(self):
        self.assertEqual(plate_value(HE,21,90),1.)
        self.assertEqual(plate_value(HE,22,0),0.)
        self.assertEqual(plate_value(REGULAR,26,60),1.)
        self.assertEqual(plate_value(REGULAR,26,67.5),.5)
        self.assertEqual(plate_value(REGULAR,26,75),0.)
        self.assertEqual(plate_value(HIGH,6,89),1.)
        self.assertEqual(plate_value(HIGH,35,0),0.)
        self.assertEqual(plate_value(HIGH,0,0),0.)
        grid=np.array([25.,26.,27.,30.,35.,6.])
        angles=np.array([90,60,0,63,45,87])
        for shot in [REGULAR,HIGH,HE]:
            np.testing.assert_allclose(plate_field(shot,grid,angles),
                    [plate_value(shot,m,angle)for m,angle in zip(grid,angles)])

    def test_ellipse_counts_misses_and_respects_sigma(self):
        image=np.zeros((37,37))
        image[15:22,15:22]=1.
        centre=np.array([18.])
        a=weighted_area(image,centre,centre,12.,9.,1.5)[0]
        b=weighted_area(image,centre,centre,12.,9.,2.5)[0]
        self.assertTrue(0.<a<b<1.)
        self.assertEqual(weighted_area(image,np.array([-30.]),centre,12.,9.,2.)[0],0.)
        self.assertAlmostEqual(weighted_area(np.ones_like(image),centre,centre,12.,9.,2.)[0],1.)


class HullPlans(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.models=load_main_models(ROOT)
        cls.ships=manifest(ROOT)['ships']
        cls.base=replace(REGULAR,spread=.93,range_km=13.68)
        cls.alt=replace(HIGH,spread=.93,range_km=13.68)

    def point(self,target,shot,deg=90.,km=8.,**kwargs):
        return select_region(shot,self.ships[str(target)]['kind'],pose(deg,km),
                             self.models[target].dimensions,**kwargs)

    def test_policy_registry_and_no_live_spread_scan_on_known_fit(self):
        book=aim_policies.manifest(ROOT)
        self.assertSetEqual(set(book['targets']),set(self.ships))
        self.assertTrue(len(self.ships)>=800)
        with patch('wows_autopilot.fixed_aim._direct',side_effect=AssertionError):
            for pid,entry in self.ships.items():
                for shot in (self.base,self.alt,HE):
                    result=self.point(int(pid),shot)
                    if result is not None:
                        self.assertEqual(result['source'],'compiled_hull_policy')
                        self.assertIn(result['selected_part'],POINTS)
                        self.assertFalse(result['weapon_release_authorized'])

    def test_real_first_layers_both_flanks(self):
        for pid,outer,inside in [(HENRI,30,140),(CASTILLA,40,150)]:
            key=hull_keys(ROOT,pid,'Cruiser')[0]
            for b in (9,27):
                x,y,mm,ang,protected,_,rear=contact_plane(ROOT,key,b,0)
                j=round(2/SPACING[0][1])-y
                self.assertTrue(protected[j,-x])
                self.assertEqual((mm[j,-x],rear[j,-x]),(outer,inside))
                self.assertEqual(plane(ROOT,key,b,0)[2][j,-x],0.)
                self.assertEqual(plane(ROOT,key,b,0)[2][round(8/SPACING[0][1])-y,-x],30.)
                region=self.point(pid,self.base,b*10.,details=True)
                self.assertNotIn('waterline_belt',region['mode_choice']['unlocked_parts'])
                self.assertEqual(region['panels'][0]['upper_belt'][0],30.)

    def test_actual_centre_ray_hits_named_material_at_descent(self):
        for pid,expected in ((HENRI,(30,25,25)),(CASTILLA,(30,25,25)),
                             (YAMATO,(32,32,32)),(SCHLIEFFEN,(150,27,27))):
            key=hull_keys(ROOT,pid,self.ships[str(pid)]['kind'])[0]
            for b in (9,27):
                f=FALL.index(10)
                x,y,mm,_,shield,group=contact_plane(ROOT,key,b,f,compartments=True)
                xs,ys=_projected(self.models[pid].dimensions,b,f)
                for name,t,zone in zip(('upper_belt','bow','stern'),expected,(CASEMATE,BOW,STERN)):
                    u=POINTS.index(name)
                    pixel=round(ys[u])-y,round(xs[u])-x
                    self.assertEqual((mm[pixel],group[pixel],shield[pixel]),(t,zone,False))

    def test_compare_same_area_and_independent_aim_points(self):
        for pid in (HENRI,CASTILLA,YAMATO):
            for b in (90.,270.):
                at=self.point(pid,self.base,b,details=True)
                alt=self.point(pid,self.alt,b,details=True)
                mode=at['mode_choice']
                self.assertIn('upper_belt',mode['unlocked_parts'])
                self.assertTrue(mode['switch'])
                self.assertFalse(alt['mode_choice']['switch'])
                self.assertEqual(mode['desired_ammo'],self.alt.ammo)
                self.assertGreater(mode['alternate_best'],mode['normal_best'])
                self.assertGreater(mode['alternate_at_evidence'],mode['normal_at_evidence'])
                self.assertGreater(mode['wide_advantage'],0.)
                self.assertEqual(at['selected_part'],mode['normal_point'])
                self.assertEqual(alt['selected_part'],alt['mode_choice']['alternate_point'])
        expected=self.point(HENRI,self.alt)
        self.assertEqual(expected['selected_part'],'upper_belt')
        self.assertNotEqual(expected['anchor_m'][0],0.)
        self.assertEqual(self.point(CASTILLA,replace(self.base,reload_s=.1,alpha=1.))['mode_choice'],
                         self.point(CASTILLA,self.base)['mode_choice'])

    def test_slivers_are_not_a_reason_to_switch(self):
        s=self.point(SCHLIEFFEN,self.base)
        self.assertIn('bow',s['mode_choice']['unlocked_parts'])
        self.assertIn('stern',s['mode_choice']['unlocked_parts'])
        self.assertFalse(s['mode_choice']['switch'])
        self.assertEqual(s['selected_part'],'superstructure')
        self.assertTrue(self.point(SCHLIEFFEN,self.alt)['mode_choice']['switch'])
        self.assertFalse(self.point(NAPOLI,self.base)['mode_choice']['switch'])

    def test_bow_stern_near_and_plunging_deck(self):
        for pid in (CASTILLA,HENRI):
            for b in (0.,180.):
                near=self.point(pid,self.base,b,4.)
                self.assertEqual(near['selected_part'],'superstructure')
                self.assertFalse(near['mode_choice']['switch'])
                self.assertEqual(near['flat_deck_ricochet'],1.)
                far=self.point(pid,self.base,b,12.)
                self.assertTrue(0.<far['flat_deck_ricochet']<1.)
                self.assertIn('deck',far['mode_choice']['unlocked_parts'])
                # Head-on Henri's deck is in the ricochet band, but
                # the available high point gains only ~2 pp at this range.
                if pid==HENRI and b==0.:
                    self.assertFalse(far['mode_choice']['switch'])
                else:
                    self.assertTrue(far['mode_choice']['switch'])
        self.assertFalse(self.point(YAMATO,self.base,180.,12.)['mode_choice']['switch'])

    def test_endpoints_require_spent_centre_and_robust_direct_hits(self):
        motion=dict(history_qualification=dict(velocity_error_km_s=.001,turn_error_rad_s=.0002),
                    fit_residual_game_m=.5)
        spent=(1.,.5,.5,.5,1.,1.)
        for shot in (self.alt,HE.fitted(modifiers={'GMPenetrationCoeffHE':1.25})):
            pid=YAMATO if shot.kind=='CS' else CASTILLA
            for wear,obs in ((FRESH,motion),(spent,None),(spent,dict(motion,fit_residual_game_m=1000.))):
                p=self.point(pid,shot,90.,1.,factors=wear,motion=obs)
                self.assertNotIn(p['selected_part'],('bow','stern'))
            far=self.point(pid,shot,90.,8.,factors=spent,motion=motion)
            self.assertNotIn(far['selected_part'],('bow','stern'))
            close=self.point(pid,shot,90.,1.,factors=spent,motion=motion)
            self.assertIn(close['selected_part'],('bow','stern'))
            self.assertGreaterEqual(close['direct_end_support'][close['selected_part']],.70)
        self.assertNotIn(self.point(YAMATO,self.alt,90.,1.,factors=STRUCTURE_REDUCED,motion=motion)
                         ['selected_part'],('bow','stern'))

    def test_cached_integral_and_compiled_sap_agree_at_knots(self):
        for factors in (FRESH,STRUCTURE_REDUCED):
            for deg,km in ((90.,8.),(40.,6.),(270.,3.),(180.,12.)):
                fast=self.point(CASTILLA,self.alt,deg,km,details=True,factors=factors)
                direct=self.point(CASTILLA,self.alt,deg,km,details=True,factors=factors,reference=True)
                for name,value in fast['scores'].items():
                    self.assertLessEqual(abs(direct['scores'][name]-value),.5/255.+1e-8)

    def test_flight_uncertainty_changes_weights_not_the_underlying_pose(self):
        from wows_autopilot.fixed_aim import spread_weight
        short=spread_weight(dict(flight_time_s=1.),2.,25.,12.)
        long=spread_weight(dict(flight_time_s=6.),2.,25.,12.)
        self.assertTrue(0.<short<long<1.)
        self.assertEqual(spread_weight(dict(flight_time_s=12.),2.,25.,20.),1.)
        self.assertEqual(spread_weight({},2.,25.,20.),0.)
        # Even on the wide limit, the narrow comparator must still be
        # checked independently before a mode change.
        out=self.point(HENRI,self.base,0.,12.,details=True)
        self.assertEqual(out['wide_weight'],1.)
        self.assertLess(out['mode_choice']['centre_advantage'],.02)
        self.assertFalse(out['mode_choice']['switch'])

    def test_pose_sweep_no_mode_flip_from_near_tie_preferences(self):
        # A mode must not reverse on the next 1-3 degree sample when
        # another point continues to win the comparison.
        for target,km in ((HENRI,2.),(3539908432,8.),(CASTILLA,8.)):
            current=self.base
            changes=[]
            previous=None
            for deg in range(361):
                obs=self.point(target,current,deg,km,previous=previous)
                if obs['mode_choice']['switch']:
                    current=self.base if current.alternate else self.alt
                    changes.append(deg)
                    obs=self.point(target,current,deg,km)
                    self.assertFalse(obs['mode_choice']['switch'])
                previous=obs['selected_part']
            self.assertTrue(changes)
            self.assertTrue(all(y-x>3 for x,y in zip(changes,changes[1:])))

    def test_connected_belt_and_structure_aim_tracks_reduced_compartment(self):
        result=self.point(CASTILLA,self.alt)
        self.assertTrue(result['mode_choice']['want_alternate'])
        self.assertIn(result['selected_part'],('upper_belt','aft_mix'))
        reduced=self.point(CASTILLA,self.alt,factors=STRUCTURE_REDUCED)
        self.assertEqual(reduced['selected_part'],'upper_belt')
        self.assertGreater(reduced['mode_choice']['alternate_best'],reduced['mode_choice']['normal_best'])
        self.assertEqual(reduced['section_factors'],STRUCTURE_REDUCED)

    def test_unknown_fit_uses_bounded_cached_cells_without_assuming_a_hull(self):
        custom=replace(self.base,spread=.887)
        self.assertEqual(self.point(HENRI,custom)['source'],'cached_plate_cells')
        dims=ShipDimensions(231.,6.,parameter_id=12345)
        for kind in ('Cruiser','Battleship','Destroyer'):
            self.assertIsNone(select_region(HE,kind,pose(90.,8.),dims))
        self.assertIsNone(select_region(HE,'Destroyer',pose(90.,8.),self.models[CASTILLA].dimensions))
        self.assertIsNone(self.point(CASTILLA,self.base,90.,30.))
        self.assertAlmostEqual(region_anchors(self.models[YAMATO].dimensions)['upper_belt'][1],3.9)
