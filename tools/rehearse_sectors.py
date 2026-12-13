"""Sector-first target selection, route commitment and concealed-turn rehearsal."""
import json,sys
from dataclasses import asdict
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from tools.rehearse_tactics import load,contact
from wows_autopilot.control_rollout import MotionState,Controls,rollout
from wows_autopilot.engagement_sector import AttackSector,choose_sector_target,choose_lane,ConcealedReposition
from wows_autopilot.tactical_rehearsal import evaluate
from wows_autopilot.contact_memory import contact_geometry


def main():
    p,mounts,envelope=load();original=json.loads((ROOT/'output/tactical-rehearsal.json').read_text(encoding='utf-8'))
    sector=AttackSector('east-advance',50.,30.,1)
    opportunities=[dict(id='A',world_bearing=40.,priority=1,traverse_s=0.,all_required_mounts_can_bear=True,visible=True,path_clear=True),
        dict(id='B',world_bearing=60.,priority=2,traverse_s=3.25,all_required_mounts_can_bear=True,visible=True,path_clear=True),
        dict(id='opposite',world_bearing=-40.,priority=100,traverse_s=46.75,all_required_mounts_can_bear=True,visible=True,path_clear=True)]
    regular=choose_sector_target(sector,0.,opportunities,reload_remaining_s=20.)
    emergency=choose_sector_target(sector,0.,[dict(o,imminent_threat=True,response_deadline_s=20.,traverse_s=13.5,
        all_required_mounts_can_bear=False) if o['id']=='opposite' else o for o in opportunities],reload_remaining_s=0.)
    too_late=choose_sector_target(sector,0.,[dict(o,imminent_threat=True,response_deadline_s=3.) if o['id']=='opposite' else o for o in opportunities])
    kite=AttackSector('east-kite',45.,35.,-1,'kite');lane_candidates=[]
    for name in ('wedge-pursue','wedge-exit'):
        case=next(c for c in original['cases'] if c['id']==name)
        trace=[(r['t'],MotionState(r['x'],r['north'],r['heading'],r['speed'],0.,0.),r['phase']) for r in case['result']['rows']]
        lane_candidates.append({'id':name,'trace':trace,'sector':kite,'navigation_clear':True,'escape_available':True})
    contacts=next(c for c in original['cases'] if c['id']=='wedge-exit')['contacts']
    lane=choose_lane(lane_candidates,contacts,envelope,map_bounds=(-18.,18.,-18.,18.))
    initial=MotionState(0,0,180,25.575,0,0,p.propulsion.power_forward*.75**2,3,False)
    program=[(Controls(3,2),45),(Controls(3,-2),7),(Controls(3,0),20)]
    trace=[(0.,initial,'turn')]+[(t,s,'turn') for t,s in rollout(initial,program,p,initial_controls=Controls(3,0))]
    spotter=contact('远方战列舰',0,20.,position_uncertainty_km=.5,max_assumed_speed_km_s=.03)
    spotter.update(currently_visible=False,velocity_known=False)
    # This is a conditional reachability scenario, not a claim about actual hidden enemies.
    clearance=min(contact_geometry(s,spotter,t)['nearest_possible_distance_km'] for t,s,_ in trace)
    navigation_clear=all(-30<s.x<30 and -30<s.north<30 for _,s,_ in trace)
    turn_forecast_clear=clearance>12.5 and navigation_clear
    sm=ConcealedReposition(kite.identity);sm.request();timeline=[]
    base=dict(detected=False,observation_age_s=.1,turn_forecast_clear=turn_forecast_clear,incoming_clear=True,escape_valid=True)
    stages=[(0,{'detected':True}),(20,{'detected':True}),(21,{'detected':None}),
            (22,{'incoming_clear':False}),(24,{'incoming_clear':False}),
            (26,{'turn_forecast_clear':False}),(27,{}),(28,{'detected':True}),
            (32,{'detected':True,'turn_complete':True}),(33,{}),(35,{}),
            (107,{'turn_complete':True,'next_sector':sector.identity}),
            (112,{'turrets_ready':True})]
    for t,changes in stages:timeline.append({'t':t,'observed':dict(base,**changes),**sm.observe(t,**dict(base,**changes))})
    main_contact=contact('后续交战扇面',45,24.,kind='Cruiser')
    visual=evaluate(trace,[dict(spotter,currently_visible=True,velocity_known=True)],main_contact,main_contact,mounts,envelope,ready_at=100.)
    turn_case={'id':'concealed-turn','label':'确认灭点后转向：保持停主炮，重建交战舷侧',
        'contacts':[dict(spotter,currently_visible=True,velocity_known=True),main_contact],'result':visual,
        'concealment_is_synthetic':True,'assumed_detection_range_km':12.5,'minimum_possible_spotter_distance_km':clearance}
    checks={'ordinary_high_value_opposite_target_rejected':regular['target_id']=='B',
        'same_side_switch_uses_reload_time':regular['additional_traverse_wait_s']==0.,
        'feasible_emergency_can_override_side':emergency['target_id']=='opposite' and emergency['reason']=='emergency_override',
        'unreachable_emergency_does_not_trigger_useless_traverse':too_late['target_id']=='B',
        'line_avoids_future_crossfire':lane['selected_lane']=='wedge-exit',
        '20_seconds_is_not_proof_of_concealment':timeline[1]['phase']=='wait_hidden',
        'unknown_detection_cannot_start_turn':timeline[2]['phase']=='wait_hidden',
        'inbound_shells_delay_concealed_turn':timeline[4]['phase']=='wait_hidden',
        'future_respot_blocks_turn':timeline[5]['phase']=='wait_hidden',
        'fresh_hidden_state_and_forecast_allow_turn':timeline[6]['phase']=='turn',
        'respot_aborts_existing_hidden_turn_plan':timeline[7]['phase']=='abort_turn',
        'turrets_pretrain_before_resuming':timeline[-2]['phase']=='pretrain' and timeline[-1]['phase']=='engage',
        'new_sector_committed':timeline[-1]['sector_id']==sector.identity,
        'finite_turn_fits_clearance_hypothesis':turn_forecast_clear,
        'no_main_fire_during_reposition':all(x['cease_main_fire'] for x in timeline[:-1])}
    report={'game_inputs_sent':0,'live_validated':False,'sector':asdict(sector),'target_choices':{
        'ordinary':regular,'emergency':emergency,'too_late_emergency':too_late},'line_selection':lane,
        'transition_timeline':timeline,'concealed_turn':{'duration_s':72.,'map_bounds_km':[-30,30,-30,30],
            'initial':asdict(initial),'final':asdict(trace[-1][1]),'minimum_possible_spotter_distance_km':clearance,
            'assumed_surface_detectability_km':12.5,'inputs_program':[{'controls':asdict(c),'seconds':t} for c,t in program],
            'assumptions':['No aircraft, radar, hydro, proximity spotting or incoming shells; declared spotter speed bound .03 km/s.',
                'Current own detected flag is a synthetic input. Its live decoder is not yet validated.',
                'A lost spotting icon does not guarantee enemies cannot blind-fire the last-known track.']},
        'visual_case':turn_case,'checks':checks,'sources':['https://wiki.worldofwarships.com/Ship:Detection']}
    (ROOT/'output/sector-rehearsal.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps({'checks':checks,'line':lane['selected_lane'],'minimum_spotter_distance_km':clearance,'target':regular['target_id']},ensure_ascii=False))
    if not all(checks.values()):raise SystemExit(1)


if __name__=='__main__':main()
