"""Finite offline battle scenarios; never opens the game or starts sampling."""
import hashlib,json,sys
from dataclasses import replace
from math import sin,cos,radians
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from wows_autopilot.control_rollout import MotionParameters,MotionState,Controls,rollout
from wows_autopilot.firing_arcs import FiringEnvelope,compile_envelope
from wows_autopilot.tactical_rehearsal import Turret,evaluate,opening_trace,switch_rehearsal,salvo_gate


def load():
    bundle=json.loads((ROOT/'assets/parameters/13699633/PGSB210_Schlieffen.json').read_text())
    ref=json.loads((ROOT/'output/shiptool-schlieffen-reference.json').read_text())['ships'][0]
    mounts=[Turret(name,ref['A_Hull']['ANGLES'][name],tuple(m['horizSector']),tuple(map(tuple,m['deadZone'])),
                   m['rotationSpeed'][0],m['numBarrels']) for name,m in bundle['raw_ship']['A_Artillery'].items()
            if name.startswith('HP_') and m.get('ammoList')]
    return MotionParameters(**json.loads((ROOT/'output/live-motion-profile.json').read_text())['parameters']),mounts,FiringEnvelope(compile_envelope(bundle,ref))


def contact(name,bearing,distance=10.,kind='Battleship',**kw):
    return dict(id=name,kind=kind,x=distance*sin(radians(bearing)),north=distance*cos(radians(bearing)),
        vx=0.,vn=0.,velocity_known=True,currently_visible=True,line_of_fire_known_clear=True,
        incoming_lane_clear=True,main_range_km=20.,**kw)


def main():
    p,mounts,envelope=load()
    def initial(heading=155.,speed=25.575):
        gear=3 if speed>20 else 2
        return MotionState(0.,0.,heading,speed,0.,0.,p.propulsion.power_forward*(speed/p.propulsion.max_forward)**2,gear,False)
    def straight(s,control,duration=30):
        return [(0.,s,'hold')]+[(t,x,'hold') for t,x in rollout(s,[(control,duration)],p,initial_controls=Controls(s.engine_previous_gear,0))]
    cases=[]
    def add(key,label,trace,contacts,main,secondary,**kwargs):
        result=evaluate(trace,contacts,main,secondary,mounts,envelope,**kwargs)
        cases.append({'id':key,'label':label,'contacts':contacts,'result':result})
        return result
    # A fixed-heading, moving ship can keep a small angle and fire its bearing pair.
    bb=contact('大和',180);bb['vn']=20*.0026854
    add('partial','小角度：四炮齐射与副炮持续输出',straight(initial(),Controls(3,0),10),[bb],bb,bb,required_barrels=4)
    # The primary target and the dangerous battleship need not be the same ship.
    front=contact('战列舰',25,distance=10.)
    cruiser=contact('巡洋舰',40,distance=10.,kind='Cruiser')
    add('split','对战列舰摆角：副炮打它，八炮打巡洋舰',straight(initial(0.,17.05),Controls(2,0),20),[front,cruiser],cruiser,front)
    trace,events=opening_trace(initial(),bb,p)
    known=dict(bb,earliest_possible_impact_s=45.,all_main_mounts_timing_known=True,incoming_shells_accounted=True,
               incoming_impact_windows_s=[])
    opening=add('open-confirmed','已知敌方空窗：展开齐射后收角',trace,[known],known,known,recovery_by=35.)
    cases[-1]['events']=events
    add('open-unknown','敌方装填未知：拒绝同一展开动作',trace,[bb],bb,bb,recovery_by=35.)
    shell=dict(known,incoming_impact_windows_s=[[8.,10.]])
    add('shell-inbound','敌炮虽在装填，但来弹未落：拒绝展开',trace,[shell],shell,shell,recovery_by=35.)
    # 90-degree BB crossfire has no heading within 30 degrees of both axes.
    east=contact('东侧战列舰',90,distance=8.);north=contact('北侧战列舰',0,distance=8.)
    add('crossfire','已处交叉火力：不能声称存在安全角',straight(initial(225.,25.575),Controls(4,0),60),
        [east,north],north,north,required_barrels=4)
    # Same initial pose, two feasible throttle programs: backing toward an
    # opening enemy wedge versus moving away without an exposed 180-degree turn.
    left=contact('左翼战列舰',-25,distance=8.);left['vx']=-.04
    right=contact('右翼战列舰',25,distance=8.);right['vx']=.04
    start=initial(180.,17.05)
    pursuit=add('wedge-pursue','追近张开的敌群：未来交叉角消失',straight(start,Controls(-1,0),40),
        [left,right],right,right,required_barrels=4)
    retreat=add('wedge-exit','提前正车拉开：保留共同防御角',straight(start,Controls(4,0),40),
        [left,right],right,right,required_barrels=4)
    sensitivity=[]
    for factor in (.8,1.,1.2):
        alternative=replace(p,turning_radius_km=p.turning_radius_km*factor)
        branch,_=opening_trace(initial(),known,alternative)
        review=evaluate(branch,[known],known,known,mounts,envelope,recovery_by=35.)
        sensitivity.append({'turning_radius_factor':factor,**{k:v for k,v in review.items() if k!='rows'}})
    countersteer_search=[]
    for trigger in (29.,30.,31.,32.,33.,34.,35.):
        branches=[]
        for factor in (.8,1.,1.2):
            alternative=replace(p,turning_radius_km=p.turning_radius_km*factor)
            branch,_=opening_trace(initial(),known,alternative,open_at=trigger)
            review=evaluate(branch,[known],known,known,mounts,envelope,recovery_by=35.)
            branches.append({'turning_radius_factor':factor,'supported':review['supported_in_scenario'],
                'peak_exposure_degrees':review['max_exposure_angle'],'salvo':review['planned_salvo']})
        countersteer_search.append({'countersteer_trigger_degrees':trigger,'branches':branches,
            'all_branches_supported':all(b['supported'] for b in branches),
            'worst_peak_exposure_degrees':max(b['peak_exposure_degrees'] for b in branches)})
    eligible=[r for r in countersteer_search if r['all_branches_supported']]
    selected=min(eligible,key=lambda r:r['worst_peak_exposure_degrees']) if eligible else None
    if selected:
        optimized_trace,optimized_events=opening_trace(initial(),known,p,open_at=selected['countersteer_trigger_degrees'])
        add('early-counter','提前反舵：压低齐射期间的最大暴露角',optimized_trace,[known],known,known,recovery_by=35.)
        cases[-1]['events']=optimized_events
    switch_cases=[{'id':key,'label':label,**switch_rehearsal(mounts,40.,new,**kw)} for key,label,new,kw in [
        ('same-side','同舷换靶 40° → 60°',60.,{}),('opposite-side','跨舷换靶 40° → −40°',-40.,{}),
        ('turning-hull','船体持续右转时，同舷跟踪',60.,{'hull_yaw_rate':1.,'target_bearing_rate':.2})]]
    gate=dict(camera_owner='main',lock_confirmed=True,fresh_solution=True,path_clear=True,exposure_supported=True,
              ready_and_aligned_mounts=[m.name for m in mounts],expected_mounts=[m.name for m in mounts])
    camera_sequence=[{'phase':name,**salvo_gate(**dict(gate,**changes))} for name,changes in [
        ('main_tracking',{}),('secondary_free_look',{'camera_owner':'secondary'}),
        ('main_restored_unverified',{'lock_confirmed':False}),('main_verified',{})]]
    checks={'moving_partial_salvo':cases[0]['result']['planned_salvo'] is not None,
        'separate_threat_and_attack_target':cases[1]['result']['planned_salvo'] is not None,
        'main_and_secondary_can_target_different_ships':cases[1]['result']['rows'][0]['main_target']!=cases[1]['result']['rows'][0]['secondary_target'],
        'confirmed_gap_supports_opening':opening['planned_salvo'] is not None,
        'unknown_enemy_reload_blocks_opening':cases[3]['result']['planned_salvo'] is None,
        'inbound_shell_blocks_opening':cases[4]['result']['planned_salvo'] is None,
        'crossfire_has_no_initial_safe_heading':cases[5]['result']['first_empty_heading_corridor_s']==0.,
        'pursuit_predicts_lost_corridor':pursuit['first_empty_heading_corridor_s'] is not None,
        'withdrawal_preserves_corridor':retreat['first_empty_heading_corridor_s'] is None,
        'cross_side_switch_costs_more':switch_cases[1]['all_mounts_on_target_s']>switch_cases[0]['all_mounts_on_target_s'],
        'secondary_camera_cannot_release_main':camera_sequence[1]['decision']=='hold',
        'restoring_view_requires_lock':camera_sequence[2]['decision']=='hold',
        'early_countersteer_reduces_peak_without_losing_salvo':selected is not None and selected['worst_peak_exposure_degrees']<max(s['max_exposure_angle'] for s in sensitivity),
        'no_inputs':all(c['result']['game_inputs_sent']==0 for c in cases)}
    files=['assets/parameters/13699633/PGSB210_Schlieffen.json','output/live-motion-profile.json','output/shiptool-schlieffen-reference.json']
    report={'kind':'offline_tactical_rehearsal','build':'13699633','game_inputs_sent':0,'live_validated':False,
        'source_hashes':{f:hashlib.sha256((ROOT/f).read_bytes()).hexdigest() for f in files},
        'assumptions':{'axis_limit_degrees':30,'temporary_exposure_limit_degrees':42,'enemy_impact_margin_s':2,
            'secondary_range_km':12.5,'turret_horizontal_speed_deg_s':6,'turret_angle_tolerance_degrees':.5},
        'cases':cases,'turret_switches':switch_cases,'camera_ownership':camera_sequence,
        'opening_sensitivity':sensitivity,'countersteer_search':countersteer_search,'selected_countersteer':selected,'checks':checks,
        'limitations':['Synthetic positions, enemy firing windows, clear water and intact modules.',
            'A 30-degree hull-axis preference is not an armor-plate ricochet or overmatch guarantee.',
            'Current own-ship motion profile is not live-validated over this complete maneuver domain.',
            'Nominal turret rates and initial angles; model hardpoints are not yet joined to observed UI gun IDs.',
            'No dispersion, hit probability, damage, vertical firing arcs or island shell clearance simulation.',
            'Finite scenarios and sensitivity branches cannot guarantee safety against arbitrary enemy maneuvers.',
            'Salvo/secondary-camera commands are semantic designs only, not connected to live execution.'],
        'sources':{'controls':'https://wiki.worldofwarships.com/Ship:Controls',
                   'secondary':'https://wiki.worldofwarships.com/Ship:Secondary_Armament',
                   'armor':'https://wiki.worldofwarships.com/Ship:Armor_Penetration'}}
    (ROOT/'output/tactical-rehearsal.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps({'checks':checks,'cases':[{k:c['result'][k] for k in ('planned_salvo','first_empty_heading_corridor_s','max_exposure_angle','mean_secondary_nominal_access')} for c in cases],
        'switch_seconds':[s['all_mounts_on_target_s'] for s in switch_cases]},ensure_ascii=False))
    if not all(checks.values()):raise SystemExit(1)


if __name__=='__main__':main()
