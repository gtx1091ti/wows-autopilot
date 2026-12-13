"""Audit local firing sectors using independently published mount orientations."""
import json,sys
from pathlib import Path
from math import atan2,degrees,hypot
from dataclasses import asdict
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from wows_autopilot.firing_arcs import coverage
from wows_autopilot.control_rollout import MotionParameters,MotionState,Controls,step
bundle=json.loads((ROOT/'assets/parameters/13699633/PGSB210_Schlieffen.json').read_text())
reference=json.loads((ROOT/'output/shiptool-schlieffen-reference.json').read_text())['ships'][0]
ship=bundle['raw_ship'];orientation=reference['A_Hull']['ANGLES']
for component in ('A_Artillery','A_ATBA'):
    for key,mount in ship[component].items():
        if key.startswith('HP_') and mount.get('ammoList'):
            for field in ('horizSector','deadZone'):
                if mount[field]!=reference[component][key][field]:raise ValueError('reference/local sector mismatch: '+key)
secondary=[coverage(ship,bundle['ammunition'],orientation,a/4,'A_ATBA') for a in range(1440)]
peak=max(v['nominal_alpha_per_second'] for v in secondary);rows=[]
for angle in (15,20,25,30,35,40,45,55,57,90):
    sec=coverage(ship,bundle['ammunition'],orientation,angle,'A_ATBA')
    main=coverage(ship,bundle['ammunition'],orientation,angle,'A_Artillery')
    opposite=coverage(ship,bundle['ammunition'],orientation,-angle,'A_ATBA')
    if abs(opposite['nominal_alpha_per_second']-sec['nominal_alpha_per_second'])>1e-6:raise ValueError('port/starboard differ; report separately')
    rows.append({'bow_to_enemy_degrees':angle,'secondary_barrels':sec['barrels'],
                 'secondary_nominal_output_fraction':sec['nominal_alpha_per_second']/peak,'main_barrels':main['barrels']})
full_main=min(a/4 for a in range(361) if coverage(ship,bundle['ammunition'],orientation,a/4,'A_Artillery')['barrels']==8)
full_secondary=min(a/4 for a in range(361) if secondary[a]['nominal_alpha_per_second']>=peak-1e-6)

# Illustrative moving-enemy open/fire-window/close maneuver, not a live trial.
p=MotionParameters(**json.loads((ROOT/'output/live-motion-profile.json').read_text())['parameters'])
s=MotionState(0,0,155,25.575,0,0,p.propulsion.power_forward*(.75**2),3,False)
phase='open';events=[];maximum_angle=0;distance=0;previous=s;applied=Controls(3,0);next_input=.5
for tick in range(720):
    t=tick*.25;enemy_n=-10+20*.0026854*t
    bearing=degrees(atan2(-s.x,enemy_n-s.north));angle=abs((bearing-s.heading_deg+180)%360-180)
    maximum_angle=max(maximum_angle,angle)
    if phase=='open' and angle>=35:events.append({'phase':'fire_window_reached','seconds':t,'angle':angle});phase='close'
    if phase=='close' and angle<=25:events.append({'phase':'defensive_angle_reached','seconds':t,'angle':angle});phase='center'
    if phase=='center' and abs(s.rudder_fraction)<.001 and abs(s.yaw_rate_deg_s)<.05:break
    command=Controls(3,-1 if phase=='open' else 1 if phase=='close' else 0)
    if t>=next_input:
        if applied.rudder!=command.rudder:applied=Controls(3,applied.rudder+(1 if command.rudder>applied.rudder else -1))
        next_input=t+.5
    s=step(s,applied,p,.25);distance+=hypot(s.x-previous.x,s.north-previous.north);previous=s
report={'ship':bundle['parameter_name'],'build':bundle['build'],'angle_definition':'0 bow-on, 90 broadside, 180 stern-on',
        'orientation_source':'https://shiptool.st/api/data','sectors_source':'local GameParams, crosschecked against Ship Tool',
        'rows':rows,'first_forward_full_main_angle_degrees':full_main,
        'first_forward_full_secondary_angle_degrees':full_secondary,
        'maneuver_example':{'assumptions':'own 25.575 kn, heading155; enemy initially10km south,20kn north; open25→35→25 degrees; half rudder',
    'events':events,'final_state':asdict(s),'maximum_angle_degrees':maximum_angle,'travel_km':distance,'input_feedback_period_seconds':.5,
            'final_separation_km':hypot(s.x,enemy_n-s.north),'elapsed_seconds':t,'live_validated':False},
        'limitations':['far-field horizontal sectors only','mount parallax, vertical arcs and island occlusion not applied',
                       'nominal output fraction excludes accuracy, penetration, saturation, modules and reload phase',
                       'AP ricochet depends on individual armor-plate normal and overmatch, not ship yaw alone']}
(ROOT/'output/schlieffen-engagement-angles.json').write_text(json.dumps(report,indent=2))
print(json.dumps(report,indent=2))
