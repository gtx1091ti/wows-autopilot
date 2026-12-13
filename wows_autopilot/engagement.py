"""Global angle/range trade-offs. No camera inputs or armor safety guarantees."""
from math import atan2,degrees,hypot
from .contact_memory import contact_geometry

def angle_off_axis(bearing,heading):
    angle=abs((bearing-heading+180)%360-180)
    return min(angle,180-angle)

def defensive_orientations(state,contacts,limit_degrees=30):
    regions=[contact_geometry(state,c) for c in contacts if c['kind']=='Battleship']
    nearby=[r for r in regions if r['nearest_possible_distance_km']<12]
    return [h for h in range(360) if all(min(90,angle_off_axis(r['bearing_degrees'],h)+r['angular_radius_degrees'])<=limit_degrees for r in nearby)]

def evaluate_trajectory(trajectory,contacts,firing_envelope=None,secondary_range=12.5):
    duration=trajectory[-1][0];previous=0.;secondary_time=main_time=angle_pressure=0.;by_enemy={}
    for elapsed,state in trajectory:
        dt=elapsed-previous;previous=elapsed
        for index,c in enumerate(contacts):
            region=contact_geometry(state,c,elapsed)
            distance=region['nearest_possible_distance_km'];bearing=region['bearing_degrees'];angle=region['worst_axis_angle_degrees']
            if c['kind']=='Battleship' and distance<12:
                # This is an exposure preference, not a whole-ship ricochet
                # guarantee: armor normals, overmatch and shell type are unresolved.
                pressure=max(0,(angle-c.get('preferred_axis_limit',30))/60)*dt
                angle_pressure+=pressure;by_enemy[c.get('id',index)]=by_enemy.get(c.get('id',index),0)+pressure
            if index==0 and c.get('currently_visible',True) and firing_envelope is not None and c.get('line_of_fire_known_clear') is True:
                access=firing_envelope.at(bearing-state.heading_deg)
                if region['center_distance_km']+region['position_uncertainty_km']<=secondary_range:secondary_time+=access['secondary']*dt
                # Main access is diagnostic only until a firing solution exists.
                main_time+=access['main']*dt
    return {'secondary_nominal_access_fraction':secondary_time/duration,
            'main_horizontal_access_fraction':main_time/duration,
            'side_exposure_pressure':angle_pressure/duration,'enemy_pressure':by_enemy,
            'damage_prediction_verified':False,'weapon_release_authorized':False}
