"""Finite-horizon exit checks against named enemy branches; no global guarantee."""
from math import atan2,degrees,hypot
from .engagement import angle_off_axis
from .enemy_hypotheses import BRANCHES,predict

def evaluate_exit(trajectory,contacts,bounds,blocked=None,clear_range_km=14):
    collision_at=next((t for t,s in trajectory if blocked and blocked(s.x,s.north)),None)
    reports=[]
    for contact in contacts:
        for branch in BRANCHES:
            prediction=predict(contact,trajectory,branch,bounds[contact['id']]);distances=[];exposure=0;previous=0;ship_collision=None
            for (t,own),enemy in zip(trajectory,prediction['path']):
                dx,dn=enemy['x']-own.x,enemy['north']-own.north;distance=hypot(dx,dn)
                distances.append((t,distance))
                if distance<.45 and ship_collision is None:ship_collision=t
                bearing=degrees(atan2(dx,dn));angle=angle_off_axis(bearing,own.heading_deg)
                if contact['kind']=='Battleship' and distance<12 and angle>55:exposure+=t-previous
                previous=t
            end_t,end_distance=distances[-1];start_t,start_distance=min(distances,key=lambda row:abs(row[0]-(end_t-10)))
            trend=(end_distance-start_distance)/(end_t-start_t) if end_t>start_t else 0
            reports.append({'enemy_id':contact['id'],'branch':branch,'probability':None,
                            'min_distance_km':min(d for _,d in distances),'end_distance_km':end_distance,
                            'last_10s_separation_rate_km_s':trend,'severe_side_exposure_seconds':exposure,
                            'ship_collision_at_seconds':ship_collision,
                            'exit_condition_met':end_distance>=clear_range_km and trend>=0 and exposure==0 and ship_collision is None,
                            'assumption_source':bounds[contact['id']].source})
    terminal=trajectory[-1][1]
    settled=abs(terminal.rudder_fraction)<.05 and abs(terminal.yaw_rate_deg_s)<.3
    supported=bool(reports) and collision_at is None and settled and all(r['exit_condition_met'] for r in reports)
    return {'horizon_seconds':trajectory[-1][0],'terrain_collision_at_seconds':collision_at,'terminal_steering_settled':settled,
            'check_type':'finite_program_reaches_clearance_condition; not a complete viability proof',
            'exit_supported_in_tested_branches':supported,'branches':reports,
            'nonclosing_at_end_in_all_branches':bool(reports) and all(r['last_10s_separation_rate_km_s']>=0 for r in reports),
            'minimum_terminal_separation_km':min((r['end_distance_km'] for r in reports),default=None),
            'maximum_severe_exposure_seconds':max((r['severe_side_exposure_seconds'] for r in reports),default=0),
            'guaranteed_safe':False,'search_completeness_proven':False,
            'failed_condition_does_not_prove_no_escape':True,
            'not_modeled':['enemy interactions with islands/other ships','incoming shell damage','future unobserved torpedo launches',
                           'enemy damage/consumable changes','behavior outside supplied bounds']}
