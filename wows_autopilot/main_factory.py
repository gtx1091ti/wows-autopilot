"""Load detailed reviewed models plus explicitly coarse surface-ship models."""
from .client_data import profile as client_profile
import json
from dataclasses import replace
from .coarse_aim_points import ShipDimensions
from .propulsion import PropulsionParameters
from .armor_aim_selection import ArmorAimSelector
from .structured_main_aim import StructuredMainAim,StructuredAimModel
from .vessel_motion import HullPrior
from .weapon_coordinator import WeaponCoordinator
from .main_weapon_executor import MainWeaponExecutor
from .target_acquisition import TargetAcquisition
from .main_lock_decoder import load_reviewed_main_lock
from .ranging_semantics import load_reviewed_ranging
from .aim_feedback import FeedbackConfig
from .ship_components import unique_component
from .reload_view_cycle import DEFAULT_PREAIM_SECONDS, ReloadViewCycle
from .surface_ship_facts import load_surface_catalog,coarse_ship_spec
from .game_visibility import GameVisibility
from .fleet_weapons import battery, shell_type
from .ship_identity import SCHLIEFFEN


def load_main_models(root, *, ammo=None):
    """Preserve the detailed four exactly; other IDs get no invented armor."""
    def read(path):return json.loads((root/path).read_text(encoding='utf-8'))
    if ammo is None:ammo=battery(SCHLIEFFEN)['shells']['AP']
    models={}
    for name,hull in [('PGSB210_Schlieffen','schlieffen'),('PJSB018_Yamato_1944','yamato'),
                      ('PASC020_Des_Moines_1948','des-moines'),('PJSD012_Shimakaze_1943','shimakaze')]:
        ship=read('assets/parameters/13699633/'+name+'.json');raw=ship['raw_ship']
        hull_data=unique_component(raw,'hull');engine=unique_component(raw,'engine')
        dims=ShipDimensions(hull_data['size'][0],hull_data['deckHeight'],parameter_id=ship['parameter_id'])
        speed=PropulsionParameters.from_components(hull_data,engine,{'speedCoef':1.05}).max_forward
        ap=ammo['ammoType']=='AP'
        selector=ArmorAimSelector(read('assets/armor/13699633/'+hull+'-hull-armor.json'),dims,ammo) if ap else None
        prior=HullPrior.from_facts(dims.length,hull_data.get('maxSpeed'),
                                   hull_data.get('turningRadius'),hull_data.get('rudderTime'))
        models[ship['parameter_id']]=StructuredAimModel(dims,speed,selector,coarse_dimensions_only=not ap,hull_motion=prior)
    catalog=load_surface_catalog(root)
    for key,fact in catalog['ships'].items():
        parameter_id=int(key)
        if parameter_id in models:continue
        spec=coarse_ship_spec(fact)
        models[parameter_id]=StructuredAimModel(spec['dimensions'],spec['max_speed_knots'],None,
            coarse_dimensions_only=True,provenance=spec['provenance'],
            motion_estimator_supported=spec['provenance']['motion_estimator_supported'],
            hull_motion=HullPrior.from_facts(spec['dimensions'].length,fact.get('base_speed_knots'),
                 fact.get('base_turning_radius_m'),fact.get('base_rudder_time_s')))
    return models


def load_fixed_aim(root,parameter,ammo_id,*,installed=None,max_engagement_range_km=None):
    """HE/SAP replay and development battery. No duty registration or input owner.

    Use the exact same pose, lead, plate selection and terrain path as a
    registered main battery. Optional alternative curves are pre-bound.
    """
    from .fixed_ammo import fixed_round,catalog
    from .fleet_weapons import BUILD
    records=catalog(root)['ships'].get(str(parameter),{}).get('rounds',{})
    if not fixed_round(parameter,ammo_id,root):
        raise ValueError('unknown fixed-penetration ammunition')
    models=load_main_models(root,ammo=catalog(root)['rounds'][str(ammo_id)])
    profiles={}
    for key in records:
        shot=fixed_round(parameter,int(key),root)
        if shot is None:
            raise ValueError('bad surface shell reference')
        visibility=GameVisibility(root,BUILD,shot.ammo,own_parameter=parameter,
                                  development_round=shot)
        profiles[shot.ammo]=(shot.kind,models,visibility)
    kind,_,view=profiles[ammo_id]
    core=StructuredMainAim(models,ammo_id=ammo_id,max_engagement_range_km=max_engagement_range_km,
                           visibility=view)
    core.ammo_type=kind
    core.ammunition_profiles=profiles
    core.bind_fixed_battery(root,parameter,installed)
    return core


def load_fixed_training_pipeline(root,frame,scope,*,clock=None):
    """Common HE/SAP training chain. No UI enrolment or automatic execution."""
    from .fixed_training import bind,geometry
    from .fleet_weapons import ROOT
    if root.resolve()!=ROOT.resolve():
        raise ValueError('training battery must come from current deployment')
    ui,shell=bind(scope,frame)
    core=load_fixed_aim(root,ui.parameter_id,shell.ammo)
    core.trial_battery=ui
    core.observe_ammunition(frame)
    if core.impact_wait or core.surface_round!=shell:
        raise ValueError('trial ammunition or installation not confirmed')
    core.max_engagement_range_km=shell.range_km
    def read(p):return json.loads((root/p).read_bytes())
    schema=read('assets/ui/13699633/weapon-ui-schema.json')
    schema['fixed_trial']=ui
    lock=load_reviewed_main_lock(root,allow_multi_target=True,formal_ui=ui)
    weapon=WeaponCoordinator(FeedbackConfig(10,2,1,1,.2),schema,lock,
              load_reviewed_ranging(root,formal_ui=ui),structured_main=core,require_fast_weapon=True)
    actor=MainWeaponExecutor(core,max_shots=scope.budget['limits']['fire_events'],
              minimum_ready_guns=geometry(ui.parameter_id)[0],
              **({} if clock is None else {'clock':clock}))
    actor.scope_camera_reference=read('output/scope-camera-response-reference.json')
    cycle=ReloadViewCycle(shell.reload_s,duration_source='observed training mode GameParams')
    acquisition=TargetAcquisition(core.models,read('output/wide-camera-response-calibration.json'),
              read('output/camera-response-calibration.json')['binocular_frustum_angle'],
              reload_cycle=cycle,scope_camera_reference=actor.scope_camera_reference)
    return weapon,actor,acquisition


def load_main_pipeline(root,*,max_shots=0,minimum_shot_gap=30,minimum_ready_guns=1,clock=None,max_engagement_range_km=None,
                       require_fast_weapon=False,exclusive_main_view=False,reload_wide_tracking=True,
                       reload_preaim_seconds=DEFAULT_PREAIM_SECONDS,formal_ui=None,contact_ticket=None):
    def read(path):return json.loads((root/path).read_text(encoding='utf-8'))
    parameter=getattr(formal_ui,'parameter_id',SCHLIEFFEN)
    equipment=battery(parameter)
    ammo_id=getattr(formal_ui,'ammo_id',None) or (equipment['shells'].get('AP') or equipment['shells']['CS'])['id']
    ammo=next((s for s in equipment['shells'].values()if s['id']==ammo_id),None)
    if ammo is None:raise ValueError('projectile differs from bound own hull')
    # Preload only this battery's AP and HE. Share geometry and motion limits
    # so changing shells does not interrupt the target track or load files.
    shells=equipment['shells']
    detailed=load_main_models(root,ammo=shells.get('AP') or ammo)
    profiles={}
    for entry in shells.values():
        kind=entry['ammoType']
        if formal_ui is None and entry['id']!=ammo_id:continue
        models=detailed if kind=='AP' else {
            key:(replace(m,armor_selector=None,coarse_dimensions_only=True)
                 if m.armor_selector is not None else m) for key,m in detailed.items()}
        profiles[entry['id']]=(kind,models,GameVisibility(root,client_profile.build(),entry['id'],own_parameter=parameter))
    _,models,visibility=profiles[ammo_id]
    core=StructuredMainAim(models,ammo_id=ammo_id,max_engagement_range_km=max_engagement_range_km,
                           visibility=visibility)
    if formal_ui is not None:
        from .enemy_battery import profiles as ship_profiles
        ship_profiles()  # Warm physical hull extents before the first live framing decision.
        from .ship_roles import role_for
        role=role_for(parameter)
        core.cruiser_he=role.role=='secondary_cruiser'
        core.destroyer_he=role.solver=='knife_destroyer'
        if core.destroyer_he:
            from .destroyer_he import profiles as he_profiles
            he_profiles()  # Never decode the hull table during a shot or helm update.
        core.ammunition_profiles=profiles
        core.bind_fixed_battery(root,parameter,getattr(formal_ui,'armament',None),ticket=contact_ticket)
    core.ammo_type=ammo['ammoType']
    ui_schema = read('assets/ui/13699633/weapon-ui-schema.json')
    weapons=WeaponCoordinator(FeedbackConfig(10,2,1,1,.2),ui_schema,
        load_reviewed_main_lock(root,allow_multi_target=True,formal_ui=formal_ui),load_reviewed_ranging(root,formal_ui=formal_ui),structured_main=core,
        require_fast_weapon=require_fast_weapon,exclusive_main_view=exclusive_main_view)
    kwargs={} if clock is None else {'clock':clock}
    actor=MainWeaponExecutor(core,max_shots=max_shots,minimum_shot_gap=minimum_shot_gap,
                             minimum_ready_guns=minimum_ready_guns,**kwargs)
    actor.scope_camera_reference=read('output/scope-camera-response-reference.json')
    delays=[m['reload'] for m in equipment['main']]
    if core.sap_modes and core.surface_round:delays=[core.surface_round.reload_s]
    cycle=ReloadViewCycle(max(delays) if delays else None,reload_preaim_seconds,
        duration_source='own GameParams artillery shotDelay; estimate only') if reload_wide_tracking else None
    acquisition=TargetAcquisition(models,read('output/wide-camera-response-calibration.json'),
                                  read('output/camera-response-calibration.json')['binocular_frustum_angle'],
                                  reload_cycle=cycle,scope_camera_reference=actor.scope_camera_reference)
    return weapons,actor,acquisition
