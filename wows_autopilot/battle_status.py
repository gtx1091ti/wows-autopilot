"""Small read-only strategy/tactics display, independent of gameplay inputs."""
from .client_data import profile as client_profile
from datetime import datetime,timezone
from math import atan2,degrees,isfinite,hypot
import json
from pathlib import Path
from functools import lru_cache
from collections import deque
from .world_state import component_rows,own_navigation_position
from .map_visualization import MapVisualizationAssets
from .own_weapon_ranges import decode_own_weapon_ranges
from .collision_state import collision_danger_snapshot,warning_level

from .torpedo_hud import torpedo_ui_snapshot, view_range_observation

GEARS={-1:'倒车',0:'停车',1:'前进 1/4',2:'前进 1/2',3:'前进 3/4',4:'全速前进'}
MODES={'sustain_duel':'维持当前交战','emergency_small_craft':'优先处理逼近小船',
    'find_productive_engagement':'寻找有效交火机会','opening':'开局选线','transit':'转场',
    'search':'搜索失联目标','pursuit':'追击','retreat':'撤退',
    'choose_duel':'选择交战目标','control_distance':'控制交战距离','control_uncertain_contact':'控制失联目标威胁',
    'finish_manageable_approach':'消灭可及时处理的逼近目标','hold_engagement_relation':'保持当前交战关系',
    'prevent_intervention':'阻止其他敌舰形成夹击','pursue_small_craft':'追击小船','reassess_contacts':'重新评估敌情',
    'survival_first':'优先生存','sustain_kiting_engagement':'维持拖刀交战','battle_complete':'战斗结束'}
MODES['pursue_favorable_engagement']='利用有利关系持续追击'
MODES['opening_engagement']='加速建立接敌姿态'
MODES['strategic_transit']='向接敌线推进'
POSTURES={'advance':'迎敌推进','kite':'拖刀','withdraw':'撤离','track':'维持交战角度'}
MODES.update(knife_search='寻找接敌航线',knife_approach='高速迎击',knife_pass='迎面投雷',knife_ram='追击冲撞')
POSTURES.update(knife_search='向前搜索',knife_approach='高速接敌',knife_pass='错身投雷',knife_ram='拦截大型目标')
REASONS={'seek_oncoming':'略过已错身或远离的目标，寻找迎面敌舰',
    'forward_contact_gap':'前方目标暂时失去观测',
    'initial_or_partial_reload':'接近迎面目标，等待可用鱼雷管',
    'incoming_launcher_available':'使用有射界的鱼雷管拦截迎面目标',
    'nearest_large_after_all_reloads':'两舷发射完毕，追撞最近的大型敌舰',
    'spent_seek_large':'两舷发射完毕，搜索大型目标',
    'rearmed_during_pursuit':'鱼雷重新就绪，向追击中的大型目标投雷',
    'effective_intervention_remains_limited':'当前其他敌舰不足以破坏交战关系',
    'third_party_will_invalidate_duel':'其他敌舰将破坏当前交战关系',
    'projected_incoming_pressure_high':'预计来袭火力压力升高',
    'close_manoeuvre_or_torpedo_risk':'预计进入贴脸机动或鱼雷风险区',
    'opponent_advantage_zone_approaching':'正在接近敌方优势距离',
    'low_remaining_survival_margin':'剩余生存余量较低',
    'kiting_posture_and_firing_side_remain_usable':'拖刀体位和火力舷侧仍然有效',
    'conservative_processing_fits_before_relationship_break':'预计可在交战关系恶化前处理目标',
    'current_engagement_no_longer_produces_opportunities':'当前目标已无法提供有效交火机会',
    'approach_next_engagement_without_sector_lock':'向下一处战场移动，暂不锁死火力舷侧',
    'we_close_on_withdrawing_target_not_enemy_initiated_approach':'正在追击撤离目标，并非被敌舰主动逼近',
    'observation_lost_not_engagement_lost':'目标暂时失联，仍保留其威胁',
    'remembered_threat_can_materially_intervene':'失联目标仍可能介入当前交战',
    'no_visible_or_remembered_opponent':'当前没有可见或记忆中的交战目标',
    'new_observation_resolves_uncertainty':'新观测更新了敌情判断','opponent_unavailable':'当前目标不可用',
    'need_navigation_objective':'等待明确行进目标'}
REASONS['build_maneuver_speed_in_feasible_firing_sector']='在可用攻击舷侧内拉起航速，建立机动能力'

@lru_cache(maxsize=1)
def ship_names():
    index=json.loads(client_profile.index_path().read_text(encoding='utf8'))
    aliases={'PGSB210_Schlieffen':'施里芬','PGSB930_Pinata_Schliefen':'冯·祖克霍夫','PJSB018_Yamato_1944':'大和',
        'PASC020_Des_Moines_1948':'得梅因','PJSD012_Shimakaze_1943':'岛风'}
    from .ship_identity import PORT_SHIPS
    return {int(k):PORT_SHIPS.get(int(k),aliases.get(v['parameter_name'],v['parameter_name'])) for k,v in index.items()}


def navigation_review(proposal,decision,sequence):
    """Keep compact command provenance in the replay, never the large branch arrays."""
    nav=(decision or {}).get('navigation') or {}
    proof=nav.get('latest_execution_validation') or {}
    execution=(proposal or {}).get('execution') or {}
    guard=((proposal or {}).get('strategy') or {}).get('navigationGuard') or {}
    safety=execution.get('platformSafety') or {}
    avoid=execution.get('torpedoEvasion') or {}
    plan=avoid.get('planned') or {}
    result=dict(proposal_seq=(proposal or {}).get('sourceSequence'),
                course_reason=guard.get('reason'),path_state=safety.get('state'),
                requested=safety.get('requested'),selected=execution.get('steeringProposal'),
                evasion=avoid.get('state'),evasion_reason=avoid.get('reason'),
                checked=plan.get('evaluated'),terrain_rejected=plan.get('terrainRejected'),
                release=(nav.get('shore_release') or {}).get('reason'))
    if plan.get('protectedRelease'):
        result['torpedo_exit_review']=plan['protectedRelease']
    if plan.get('shoreStops'):
        result['torpedo_shore_stops']=plan['shoreStops']
    terrain=((proposal or {}).get('strategy') or {}).get('terrainModel') or {}
    if terrain:
        result['terrain']={k:terrain.get(k) for k in ('source','field_id','sequence')}
    passage=((proposal or {}).get('strategy') or {}).get('turnExposure')
    if passage:
        # Preserve the two time-bounded alternatives separately from the
        # actual steering proposal, which can still be superseded by evasion.
        result['turn_exposure']={k:passage.get(k) for k in ('horizon','threat','viable','avoided','alternative')}
    if guard.get('initialClearanceKm') is not None:
        result['recovery_clearance_km']=guard['initialClearanceKm']
    acceptance = (decision or {}).get('execution_acceptance') or {}
    accepted,issued = acceptance.get('game_clock'),(proposal or {}).get('issuedAt')
    if all(isinstance(v,(float,int)) and isfinite(v) for v in (accepted,issued)) and accepted>=issued:
        result.update(accepted_at=accepted,acceptance_ms=round(1000*(accepted-issued),2))
    if proof.get('source_sequence')==sequence:
        if proof.get('authorized_axis_keys'):
            result['checked_keys']=proof['authorized_axis_keys']
            if proof.get('reachable_controls')!=proof.get('desired_controls'):
                result['axis_goal']=proof.get('reachable_controls')
        result.update(validation_seq=sequence,held=nav.get('execution_hold'),
                      attempted=proof.get('proposed_key'),allowed=proof.get('allowed'),
                      reasons=sorted({h['kind'] for h in proof.get('hazards') or ()
                                      if isinstance(h,dict) and isinstance(h.get('kind'),str)}),
                      pinned_braking=any((row.get('terrain_sources') or {}).get('pinned_braking',{}).get('allowed')
                                         for row in proof.get('trajectories') or ()))
    return result


def salvo_status(strategy):
    """The first gunboat trial used a different key in the director journal."""
    if 'salvoObservation' in strategy:return strategy['salvoObservation']
    review=strategy.get('salvoReview')
    if (isinstance(strategy.get('openWater'),dict) and isinstance(review,dict) and
            isinstance(review.get('shells'),list) and isinstance(review.get('sources'),list) and
            review.get('serverTimersKnown') is False):
        return dict(review,state='observed')
    return None


def status_snapshot(capture_id,proposal,world,*,reload_view=None):
    own=next(s for s in world.ships if s.own)
    strategy=proposal.get('strategy') or {};tactical=proposal.get('tactical') or {}
    basis=strategy.get('engagementBasis') or {}
    target_id=(proposal.get('execution') or {}).get('fireTarget')
    target=next((s for s in world.ships if str(s.entity_id)==str(target_id)),None)
    relative=None
    if target and own.metric_xz_km and target.metric_xz_km and own.heading_degrees is not None:
        dx=target.metric_xz_km[0]-own.metric_xz_km[0];dn=target.metric_xz_km[1]-own.metric_xz_km[1]
        relative=(degrees(atan2(dx,dn))-own.heading_degrees+180)%360-180
    controls=(proposal.get('execution') or {}).get('steeringProposal') or {}
    active_angle=basis.get('activePurposeAngle')
    if type(active_angle) not in (int,float):active_angle=tactical.get('angle')
    desired_angle=active_angle
    if isinstance(desired_angle,(int,float)) and tactical.get('side') in (-1,1):desired_angle*=tactical['side']
    else:desired_angle=None
    if (strategy.get('engagementLine') or {}).get('fireOnCourse'):
        # Comparing the gun subject's bearing to another hull's requested angle is invalid.
        desired_angle=None
    return {'capture_id':capture_id,'updated_utc':datetime.now(timezone.utc).isoformat(),
        'state':'running','source_frame':world.sequence,'game_clock':world.game_clock,
        'combat_profile':(proposal.get('diagnostics') or {}).get('combatProfile'),
        'knife_order':strategy.get('knife'),
        'engagement_line':strategy.get('engagementLine'),
        'visibility_model':strategy.get('visibilityModel'),
        'visibility_review':strategy.get('currentLineReview'),
        'intervention_threat':strategy.get('interventionThreat'),
        'decision_reason':(proposal.get('diagnostics') or {}).get('decisionReason'),
        'main_hold_reason':(proposal.get('diagnostics') or {}).get('mainHoldReason'),
        'fire_lane_hold':strategy.get('fireLaneHold'),
        'watch_bearing':strategy.get('watchBearing'),
        'torpedo_mobility':strategy.get('torpedoMobility'),
        'torpedo_course':strategy.get('torpedoCourse'),
        'stance_recovery':strategy.get('stanceRecovery'),
        'posture_trim':strategy.get('postureTrim'),
        'torpedo_posture':strategy.get('torpedoPostureHull'),
        'torpedo_turn_holds':[r.get('id') for r in (strategy.get('torpedoTerrainReview') or [])
                              if isinstance(r,dict) and r.get('turnUncertain')],
        'battleship_trends':strategy.get('battleshipTrends',[]),
        'incoming_review':strategy.get('incomingReview'),
        'salvo_observation':salvo_status(strategy),
        'short_maneuver':strategy.get('shortManeuver'),
        **({'open_water':{key:strategy['openWater'].get(key) for key in (
            'reference','range','currentPressure','nominalTarget','nominalHeading','nominalGear',
            'fullBankFraction','barrelTime','targetAimAngle','clearOffers','transition','standOffKm','quiet')}}
           if isinstance(strategy.get('openWater'),dict) else {}),
        'tactical_program':strategy.get('tacticalProgram'),
        'engagement_window':strategy.get('engagementWindow'),
        'engagement_course':strategy.get('engagementCourse'),
        'formation_window':strategy.get('formationWindow'),
        'opening_flank':strategy.get('openingFlank'),
        'secondary_access':strategy.get('secondaryAccess'),
        'navigation_guard':strategy.get('navigationGuard'),
        'course_review':strategy.get('courseReview'),
        'cruiser_protection':strategy.get('cruiserProtection'),
        'rollout_work':strategy.get('rolloutWork'),
        'contact_coast':(strategy.get('transitGate') or {}).get('coast'),
        'mobility_review':strategy.get('mobileFireReview'),
        'course_protection':strategy.get('forwardCourseReview'),
        'side_switch':strategy.get('sideSwitchBasis'),
        'gear_floor':strategy.get('gearFloor'),
        'gear_floor_reason':strategy.get('gearFloorReason'),
        'decision_source':{k:proposal.get(k) for k in ('sourceSequence','issuedAt','expiresAt','battleId')},
        'strategy':MODES.get(strategy.get('mode'),strategy.get('mode','等待决策')),
        'reason':REASONS.get(strategy.get('reason'),'根据当前态势重新评估'),'reason_code':strategy.get('reason'),
        'target_id':target_id,'target_name':ship_names().get(target.parameter_id) if target else None,
        'target_kind':{'Battleship':'战列舰','Cruiser':'巡洋舰','Destroyer':'驱逐舰','AirCarrier':'航空母舰'}.get(target.kind,target.kind) if target else None,
        'target_parameter_id':target.parameter_id if target else None,
        'target_range_km':target.distance_km if target else None,
        'target_hp':target.hp if target else None,'own_hp':own.hp,'own_max_hp':own.max_hp,
        'tactic':{'posture':POSTURES.get(basis.get('posture'),basis.get('posture')),
            'firing_side':{1:'右舷',-1:'左舷'}.get(tactical.get('side'),'未指定'),
            'desired_relative_angle':active_angle,'base_salvo_angle':basis.get('baseSalvoAngle',tactical.get('angle')),
            'desired_gear':GEARS.get(tactical.get('gear'),'未指定'),'rudder_command':controls.get('rudder')},
        'observed':{'heading_deg':own.heading_degrees,'speed_knots':world.speed_knots,
            'gear':GEARS.get(world.telegraph),'rudder_command':world.rudder_command,'relative_angle_deg':relative},
        'execution_comparison':{'relative_angle_error_deg':(relative-desired_angle+180)%360-180
            if relative is not None and desired_angle is not None else None,
                                'gear_matches':world.telegraph==controls.get('gear') if controls.get('gear') is not None else None,
                                **({'base_gear_matches':world.telegraph==tactical.get('gear')}
                                   if tactical.get('gear') is not None and tactical.get('gear')!=controls.get('gear') else {}),
            'rudder_matches':world.rudder_command==controls.get('rudder') if controls.get('rudder') is not None else None},
        'reload_view':reload_view,'reload_hull_cycle':strategy.get('reloadHullCycle'),
        'opening_departure':strategy.get('openingDeparture'),
        'display_only':True,'gameplay_inputs':0}


def publish_status(path,value):
    path=Path(path);temporary=path.with_suffix('.pending')
    temporary.write_text(json.dumps(value,ensure_ascii=False),encoding='utf8')
    temporary.replace(path)


def publish_waiting(path,capture,*,cancelled=False):
    """Replace the previous match's display while awaiting a new bound HUD."""
    try:
        if cancelled:
            current=json.loads(Path(path).read_bytes())
            if (not isinstance(current,dict) or current.get('capture_id')!=capture
                    or current.get('state')!='waiting'):
                return
        value=dict(capture_id=capture,state='ended' if cancelled else 'waiting',
                   updated_utc=datetime.now(timezone.utc).isoformat(),display_only=True)
        if cancelled:value['completion']='cancelled_before_start'
        publish_status(path,value)
    except (ValueError,OSError):
        # Status publication cannot stop or restart a staged task.
        pass


from .capture_zones import capture_zones


def current_heading_forecast(proposal,world,decision):
    forecast=(proposal.get('diagnostics') or {}).get('headingForecast')
    if not forecast:return None
    validation=(decision.get('navigation') or {}).get('latest_execution_validation') or {}
    controls=(proposal.get('execution',{}).get('intentFeedback') or {}).get('executed')
    mode=forecast.get('mode','heading')
    if mode=='track':
        target=forecast.get('target')
        if target!=proposal.get('tactical',{}).get('target') or not any(
                str(s.entity_id)==str(target) and s.alive and s.map_xy is not None for s in world.ships):return None
    if (proposal.get('battleId')==f'{world.source_session}/{world.battle_serial}' and
        forecast['sourceSequence']==proposal.get('sourceSequence') and forecast['issuedAt']==proposal.get('issuedAt') and
        mode in ('heading','track') and proposal.get('tactical',{}).get('mode')==mode and any(s.own and s.alive for s in world.ships) and
        forecast['issuedAt']<=world.game_clock<=proposal.get('expiresAt',-1) and
        validation.get('allowed') is True and validation.get('source_sequence')==world.sequence and
        controls is not None and controls==validation.get('desired_controls')):
        return forecast
    return None


def _num(v):return type(v) in (int,float) and isfinite(v)


class TorpedoLayer:
    """Visible torpedoes as piecewise-linear segments in normalized minimap coordinates.

    Display/review evidence only. A torpedo runs straight, so each one is stored as
    {t,x,y,vx,vy} (position at game clock t plus velocity per second) and re-keyed only
    when an observation leaves that line by more than TOL; the replay therefore carries a
    handful of lines per torpedo instead of one point per frame. ``ft/fx/fy`` is the first
    observation (wake start). A torpedo absent from a fresh frame leaves the layer at once,
    so presence in the replay is exactly the client's visibility.
    Native world coordinates map to the minimap with the map centre as origin
    (checked against the own ship: max 0.00044 normalized over 1542 frames).
    """
    TOL=.0006          # normalized units, ~25 m on a 42 km map
    REMEMBER_S=10.     # a torpedo seen again within this keeps its wake start

    def __init__(self):self.items={};self.gone={}

    def reset(self):self.items.clear();self.gone.clear()

    def update(self,world,frame,own,fresh):
        unit=getattr(world,'native_unit_km',None);width=world.map_width_km;height=world.map_height_km;now=world.game_clock
        if not (_num(unit) and _num(width) and _num(height) and width>0 and height>0 and _num(now)):
            self.reset();return {}
        if fresh:
            origin=(0.,0.)
            if getattr(own,'map_xy',None) and getattr(own,'native_xz',None):
                ox,on,source=own_navigation_position(world,own,width,height)
                if source!='map_marker':
                    origin=(ox-width/2-own.native_xz[0]*unit,on-height/2-own.native_xz[1]*unit)
            seen=set()
            for raw in (frame.get('visible_torpedoes') or [])[:128]:
                position=raw.get('position') if isinstance(raw,dict) else None
                if not isinstance(position,dict) or not (_num(position.get('x')) and _num(position.get('z'))):continue
                key=f"{raw.get('uiId')}:{raw.get('shotId')}"
                if key in seen:continue
                seen.add(key)
                x=.5+(position['x']*unit+origin[0])/width;y=.5-(position['z']*unit+origin[1])/height
                item=self.items.get(key)
                if item is None and key in self.gone:
                    item=self.gone.pop(key)[0];item['obs'].clear()
                    seg=item['seg'];item['seg']=dict(seg,t=now,x=x,y=y)
                    self.items[key]=item
                if item is None:
                    team=raw.get('ownerTeamId')
                    item=self.items[key]={'seg':{'t':now,'x':x,'y':y,'vx':None,'vy':None,'ft':now,'fx':x,'fy':y,
                        'team':'ally' if team==own.team_id else 'enemy','owner':raw.get('ownerType'),'type':raw.get('type')},
                        'obs':deque(maxlen=8)}
                obs=item['obs'];obs.append((now,x,y))
                while len(obs)>2 and now-obs[0][0]>2.:obs.popleft()
                seg=item['seg']
                if seg['vx'] is None:
                    span=now-seg['ft']
                    if span>=.4:
                        seg.update(t=seg['ft'],x=seg['fx'],y=seg['fy'],vx=(x-seg['fx'])/span,vy=(y-seg['fy'])/span)
                    continue
                dt=now-seg['t']
                if hypot(seg['x']+seg['vx']*dt-x,seg['y']+seg['vy']*dt-y)>self.TOL:
                    vx,vy=seg['vx'],seg['vy']
                    if len(obs)>=2 and obs[-1][0]-obs[0][0]>=.4:
                        mt=sum(o[0] for o in obs)/len(obs);mx=sum(o[1] for o in obs)/len(obs);my=sum(o[2] for o in obs)/len(obs)
                        den=sum((o[0]-mt)**2 for o in obs)
                        vx=sum((o[0]-mt)*(o[1]-mx) for o in obs)/den;vy=sum((o[0]-mt)*(o[2]-my) for o in obs)/den
                    seg.update(t=now,x=x,y=y,vx=vx,vy=vy)
            for key in [k for k in self.items if k not in seen]:
                self.gone[key]=(self.items.pop(key),now)
            self.gone={k:v for k,v in self.gone.items() if now-v[1]<=self.REMEMBER_S}
        return {k:{'t':round(i['seg']['t'],2),'x':round(i['seg']['x'],5),'y':round(i['seg']['y'],5),
                   'vx':None if i['seg']['vx'] is None else round(i['seg']['vx'],7),
                   'vy':None if i['seg']['vy'] is None else round(i['seg']['vy'],7),
                   'ft':round(i['seg']['ft'],2),'fx':round(i['seg']['fx'],5),'fy':round(i['seg']['fy'],5),
                   'team':i['seg']['team'],'owner':i['seg']['owner'],'type':i['seg']['type']}
                for k,i in self.items.items()}


def aim_view(frame):
    """Camera and main-turret azimuths (world degrees, north 0, clockwise), quantized for the replay.

    Verified against shot bearings: camera.yaw and main gun yaw are world azimuths in radians.
    guns: [azimuth, state] per main mount; state 0 on target, 1 still traversing, 2 unreachable.
    """
    cameras=component_rows(frame,'camera')
    if len(cameras)!=1 or not _num(cameras[0].get('yaw')):return None
    camera=cameras[0]
    targets={}
    for row in (frame.get('components') or {}).get('global',{}).get('gunTarget',[]) or []:
        if isinstance(row,dict) and isinstance(row.get('data'),dict):targets[row.get('entity_id')]=row['data']
    guns=[]
    for row in (frame.get('components') or {}).get('global',{}).get('gun',[]) or []:
        data=row.get('data') if isinstance(row,dict) else None
        if not isinstance(data,dict) or data.get('type')!=0 or not _num(data.get('yaw')):continue
        target=targets.get(row.get('entity_id')) or {}
        state=2 if target.get('unreachable') is True else 0 if target.get('rotated') is True else 1
        guns.append((data.get('index') if type(data.get('index')) is int else 99,[round(degrees(data['yaw']))%360,state]))
    guns.sort(key=lambda g:g[0])
    return {'cam':round(degrees(camera['yaw']))%360,'bino':camera.get('isBinocular') is True,
            'guns':[g[1] for g in guns]}


def battle_time(frame):
    """Client battle timer: stays 0 through the pre-battle countdown, then counts seconds of battle."""
    rows=component_rows(frame,'battleTimer')
    value=rows[0].get('battleTime') if len(rows)==1 else None
    return value if _num(value) else None


class BattleSandbox:
    """Bounded observed tracks and explicit forecast layers, reset each battle."""
    def __init__(self):
        self.live_zones=None
        self.context=None;self.tracks={};self.first_seen={};self.last_sequence=None
        self.sunk_positions={}
        self.torpedo_layer=TorpedoLayer()
        self.last_observed={}  # display only: last current observation per ship (position/heading/state)
        self.map_assets=MapVisualizationAssets(Path(__file__).resolve().parents[1])

    def update(self,capture_id,proposal,world,frame,decision,*,reload_view=None,secondary_range_km=None):
        context=(world.source_session,world.battle_serial,capture_id)
        if context!=self.context:
            self.context=context;self.tracks.clear();self.first_seen.clear();self.last_sequence=None
            self.sunk_positions.clear();self.last_observed.clear();self.torpedo_layer.reset()
        result=status_snapshot(capture_id,proposal,world,reload_view=reload_view)
        # Scope the evidence to the actual decision, not the more recent
        # frame which carries it. Unchanged samples use the codec delta.
        sample=((proposal or {}).get('diagnostics') or {}).get('planningBattery')
        if (isinstance(sample,dict) and type(sample.get('source')) is int
                and sample['source']==(proposal or {}).get('sourceSequence')):
            result['planning_battery']=sample
        result['navigation_review']=navigation_review(proposal,decision,world.sequence)
        collision=collision_danger_snapshot(frame)
        result['collision_warning_level']=warning_level(collision)
        result['collision_warning_observation']=collision
        position=(frame.get('own_ship') or {}).get('position') or {}
        raw_y=position.get('y') if isinstance(position,dict) else None
        if isinstance(frame.get('own_motion_samples'),dict):
            result['own_motion_samples']=frame['own_motion_samples']
        result['own_position_y_raw']=raw_y if type(raw_y) in (int,float) and isfinite(raw_y) else None
        ranges=decode_own_weapon_ranges(world,frame,world.game_clock+getattr(world,'age_seconds',0))
        result['weapon_ranges']=ranges
        result['own_torpedo_ui'] = torpedo_ui_snapshot(frame, world.sequence, ranges.get('torpedo_range_km'))
        hud=result['own_torpedo_ui']
        selected_target=((proposal or {}).get('execution') or {}).get('fireTarget')
        hud['view_range']=view_range_observation(frame,selected_target,hud['launchers'])
        measured_secondary=ranges.get('secondary_range_km')
        range_source=('current_frame_observed' if measured_secondary is not None else
            'configured_execution_range' if secondary_range_km is not None else 'unavailable')
        if measured_secondary is not None:secondary_range_km=measured_secondary
        own=next(s for s in world.ships if s.own);names=ship_names();ships=[]
        fresh=world.sequence!=self.last_sequence
        if fresh:
            entities=(frame.get('components') or {}).get('visible_entities') or {}
            for entity_id,entity in entities.items():
                if type(entity) is not dict or (entity.get('health') or {}).get('isAlive') is not False:
                    continue
                position=(entity.get('mapPosition') or {}).get('position') or {}
                if not all(type(position.get(k)) in (int,float) and 0<=position[k]<=1 for k in ('x','y')):
                    continue
                self.sunk_positions[str(entity_id)]={'id':str(entity_id),'x':position['x'],'y':position['y'],
                    'last_seen_clock':world.game_clock,'source_sequence':world.sequence}
        self.sunk_positions={k:v for k,v in self.sunk_positions.items()
                             if 0<=world.game_clock-v['last_seen_clock']<=120}
        for ship in world.ships:
            if ship.map_xy is None:continue
            x,y=ship.map_xy
            if ship.own and world.map_width_km and world.map_height_km:
                east,north,source=own_navigation_position(world,ship,world.map_width_km,world.map_height_km)
                result['motion_observation']=dict(position_source=source,marker_xy=[x,y],
                    native_xz=getattr(ship,'native_xz',None),native_unit_km=getattr(world,'native_unit_km',None),
                    origin_native_km=(getattr(world,'map_calibration',None) or {}).get('origin_native_km'),
                    rudder_radians=getattr(world,'rudder_radians',None),telegraph=world.telegraph)
                if source!='map_marker':
                    x,y=east/world.map_width_km,1-north/world.map_height_km
            item={'id':str(ship.entity_id),'name':names.get(ship.parameter_id,str(ship.entity_id)),
                'parameter_id':ship.parameter_id,'team':'own' if ship.own else 'ally' if ship.team_id==own.team_id else 'enemy',
                'kind':ship.kind,'alive':ship.alive,'hp':ship.hp,'max_hp':ship.max_hp,
                'x':x,'y':y,'heading':ship.heading_degrees,'observation':'current'}
            ships.append(item)
            previous=self.last_observed.get(item['id'])
            self.last_observed[item['id']]={'x':x,'y':y,'heading':item['heading'],'kind':item['kind'],'at':world.game_clock,
                'alive':item['alive'],'ever_dead':item['alive'] is False or bool(previous and previous['ever_dead'])}
            if fresh:
                track=self.tracks.setdefault(item['id'],deque(maxlen=180))
                track.append({'x':x,'y':y,'at':world.game_clock})
                self.first_seen.setdefault(item['id'],{'id':item['id'],'x':x,'y':y,'at':world.game_clock,
                    'source':'first_observed_position_not_verified_spawn'})
        torpedoes=self.torpedo_layer.update(world,frame,own,fresh)
        self.last_sequence=world.sequence
        result['aim_view']=aim_view(frame)
        result['battle_time']=battle_time(frame)
        width,height=world.map_width_km,world.map_height_km
        contacts=[];predictions=[];route=[]
        if width and height:
            for contact in decision.get('contacts',[]):
                if contact.get('currently_visible') is False and str(contact['id']) not in {s['id'] for s in ships}:
                    seen=self.last_observed.get(str(contact['id'])) or {}
                    contacts.append({'id':str(contact['id']),'x':contact['x']/width,'y':1-contact['north']/height,
                        'age_seconds':contact.get('last_seen_age_s'),'uncertainty_km':contact.get('position_uncertainty_km'),
                        'heading':seen.get('heading'),'kind':seen.get('kind'),
                        'observation':'last_seen','can_target':False})
            validation=(decision.get('navigation') or {}).get('latest_execution_validation') or {}
            for branch in validation.get('trajectories',[]):
                predictions.append({'label':branch['mode'],'source_frame':validation.get('source_sequence'),
                    'observed_game_clock':validation.get('observed_game_clock'),
                    'validation_game_clock':validation.get('validation_game_clock'),
                    'points':[{'x':p['x']/width,'y':1-p['north']/height,'seconds':p['seconds']}
                        for p in branch['points']], 'model_prediction':True})
            forecast=current_heading_forecast(proposal,world,decision)
            sent=(decision.get('navigation') or {}).get('sent_step_forecast')
            if sent and sent['source_frame']==world.sequence and own.alive:
                forecast=None
                predictions.append(dict(label='sent_rudder_step',model_prediction=True,source_frame=world.sequence,
                    sent_game_clock=sent['sent_game_clock'],controls=sent['controls'],points=[
                        dict(p,x=p['x']/width,y=1-p['north']/height) for p in sent['points']]))
            if ((decision.get('navigation') or {}).get('confirmed_hold_forecast') and
                validation.get('source_sequence')==world.sequence and validation.get('allowed') is False and own.alive):
                predictions.append(dict(label='confirmed_control_hold',source_frame=world.sequence,model_prediction=True,
                    validation_game_clock=validation['validation_game_clock'],controls=validation['observed_controls'],
                    points=[dict(x=p['x']/width,y=1-p['north']/height,seconds=p['seconds'],
                                 heading=p['heading_degrees'],speed_knots=p['speed_knots'],yaw_rate_deg_s=p['yaw_rate_deg_s'])
                            for p in validation['confirmed_controls_projection']]))
            if forecast:
                predictions.append({'label':'planned_heading','model_prediction':True,'source_frame':forecast['sourceSequence'],
                    'secondary_range':forecast.get('secondaryRange'),
                    'terrain_break_at_s':forecast.get('terrainBreakAt'),
                    'observed_game_clock':forecast['issuedAt'],'points':[{'x':p['x']/width+.5,'y':.5-p['n']/height,
                    'seconds':p['seconds'],'gear':p['gear'],'rudder':p['rudder']} for p in forecast['points']]})
            for p in (proposal.get('strategy',{}).get('navigation') or {}).get('route',[]):
                route.append({'x':p['x']/width+.5,'y':.5-p['n']/height})
        timeline=self.live_zones.update(frame) if self.live_zones is not None else None
        zones=capture_zones(frame,world,timeline)
        result['sandbox']={'map':{'name':world.map_name,'width_km':width,'height_km':height,
            'coordinate_frame':'normalized_minimap_top_left','metric_scale_known':bool(width and height),
            'metric_scale_source':(getattr(world,'map_calibration',None) or {}).get('method'),
            'metric_scale_independently_measured':(getattr(world,'map_calibration',None) or {}).get('independently_measured',False)},
            'ships':ships,'last_seen':contacts,'torpedoes':torpedoes,'tracks':{k:list(v) for k,v in self.tracks.items()},
            'sunk_ship_last_positions':[dict(p,age_seconds=world.game_clock-p['last_seen_clock'])
                                       for p in self.sunk_positions.values()],
            'first_observed_positions':list(self.first_seen.values()),'spawn_positions_verified':False,
            'capture_zones':zones,'planned_route':route,'predicted_paths':predictions,
            'secondary_range_km':secondary_range_km,'range_source':range_source,
            'main_target_id':str(result['target_id']) if result['target_id'] is not None else None,
            'all_entities_are_current_or_explicitly_last_seen':True}
        observed={s['id'] for s in ships}
        if 'minimap_aircraft' in frame:
            result['sandbox']['minimap_aircraft']=frame['minimap_aircraft']
        result['sandbox']['roster']=[]
        for row in frame.get('roster_parameters',[]):
            if 'ui_id' not in row:continue
            ident=str(row['ui_id']);entry={'id':ident,
                'name':names.get((row.get('binding') or {}).get('parameter_id'),ident),
                'team':'ally' if row.get('team_id')==own.team_id else 'enemy',
                'position_observed':ident in observed}
            seen=self.last_observed.get(ident)
            if seen and ident not in observed:
                # Sunk ships leave the visible list shortly after sinking; keep their final state.
                if seen['ever_dead']:entry['alive']=False
                entry['kind']=seen['kind']
                entry['last_position']={k:seen[k] for k in ('x','y','heading','at')}
            result['sandbox']['roster'].append(entry)
        info=component_rows(frame,'battleInfo')
        scenario=info[0].get('scenario') if len(info)==1 else None
        try:
            result['sandbox']['map']['visualization']=self.map_assets.resolve(world.map_name,frame=frame,
                scenario=scenario,battle_type=world.mode)
        except (OSError,ValueError,KeyError) as error:
            result['sandbox']['map']['visualization']={'available':False,'reason':str(error)}
        from .land_distance import passive_field_observation
        try:
            field=passive_field_observation(Path(__file__).resolve().parents[1],result['sandbox']['map']['visualization'],
                world,own,(decision.get('navigation') or {}).get('latest_execution_validation') or {},
                track=self.tracks.get(str(own.entity_id),()),build=str(frame.get('game_version','')).split(',')[-1].strip())
        except (ValueError,OSError,KeyError) as error:
            field=dict(state='unavailable',reason=str(error),bow_km=None,stern_km=None,field_would_allow=None,control_authority=False)
        result['land_distance']=field
        result['field_would_allow']=field['field_would_allow']
        return result
