"""Compare an anchor and a fixed sampled hoop point in the same camera frame."""
from math import hypot,dist
from .world_state import vector

def compare_projection_pair(projection,anchor_name,sampled_hoop,current_hoop,*,tolerance_pixels=4.,max_point_drift=.05):
    rows={p['name']:p for p in projection.get('points',[])}
    a=rows.get(anchor_name,{});b=rows.get('predicted_hit',{})
    pa=vector(a.get('screen',{}).get('position'),('x','y'))
    pb=vector(b.get('screen',{}).get('position'),('x','y'))
    sampled=vector(sampled_hoop,('x','y','z'));current=vector(current_hoop,('x','y','z'))
    if pa is None or pb is None or sampled is None or current is None:
        return {'state':'unavailable','reason':'missing point projection or hoop geometry'}
    if any(p.get('screen',{}).get('behindCamera') is not False for p in (a,b)):
        return {'state':'unavailable','reason':'point behind camera'}
    separation=hypot(pa[0]-pb[0],pa[1]-pb[1]);drift=dist(sampled,current)
    return {'state':'observed' if drift<=max_point_drift else 'hoop_changed_during_projection',
        'anchor_screen_xy':pa,'sampled_hoop_screen_xy':pb,'separation_ui_pixels':separation,
        'current_hoop_drift_native':drift,'same_screen_ray_within_tolerance':drift<=max_point_drift and separation<=tolerance_pixels,
        'tolerance_ui_pixels':tolerance_pixels,'max_point_drift_native':max_point_drift,
        'physical_impact_or_target_surface_verified':False}
