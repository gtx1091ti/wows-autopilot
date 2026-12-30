"""Load detailed reviewed models plus explicitly coarse surface-ship models."""
import json
from dataclasses import replace
from .coarse_aim_points import ShipDimensions
from .propulsion import PropulsionParameters
from .armor_aim_selection import ArmorAimSelector
from .structured_main_aim import StructuredMainAim,StructuredAimModel
from .weapon_coordinator import WeaponCoordinator
from .main_weapon_executor import MainWeaponExecutor
from .target_acquisition import TargetAcquisition
from .main_lock_decoder import load_reviewed_main_lock
from .ranging_semantics import load_reviewed_ranging
from .aim_feedback import FeedbackConfig
from .ship_components import unique_component
from .reload_view_cycle import ReloadViewCycle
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
        models[ship['parameter_id']]=StructuredAimModel(dims,speed,selector,coarse_dimensions_only=not ap)
    catalog=load_surface_catalog(root)
    for key,fact in catalog['ships'].items():
        parameter_id=int(key)
        if parameter_id in models:continue
        spec=coarse_ship_spec(fact)
        models[parameter_id]=StructuredAimModel(spec['dimensions'],spec['max_speed_knots'],None,
            coarse_dimensions_only=True,provenance=spec['provenance'],
            motion_estimator_supported=spec['provenance']['motion_estimator_supported'])
    return models


def load_main_pipeline(root,*,max_shots=0,minimum_shot_gap=30,minimum_ready_guns=1,clock=None,max_engagement_range_km=None,
                       require_fast_weapon=False,exclusive_main_view=False,reload_wide_tracking=True,reload_preaim_seconds=5.,formal_ui=None):
    def read(path):return json.loads((root/path).read_text(encoding='utf-8'))
    parameter=getattr(formal_ui,'parameter_id',SCHLIEFFEN)
    equipment=battery(parameter)
    ammo_id=getattr(formal_ui,'ammo_id',None) or equipment['shells']['AP']['id']
    ammo=equipment['shells'][shell_type(parameter,ammo_id)]
    # Preload only this battery's AP and HE. Share geometry and motion limits
    # so changing shells does not interrupt the target track or load files.
    shells=equipment['shells']
    detailed=load_main_models(root,ammo=shells['AP'])
    profiles={}
    for kind,entry in shells.items():
        if formal_ui is None and entry['id']!=ammo_id:continue
        models=detailed if kind=='AP' else {
            key:(replace(m,armor_selector=None,coarse_dimensions_only=True)
                 if m.armor_selector is not None else m) for key,m in detailed.items()}
        profiles[entry['id']]=(kind,models,GameVisibility(root,'13699633',entry['id'],own_parameter=parameter))
    _,models,visibility=profiles[ammo_id]
    core=StructuredMainAim(models,ammo_id=ammo_id,max_engagement_range_km=max_engagement_range_km,
                           visibility=visibility)
    if formal_ui is not None:
        from .ship_roles import role_for
        role=role_for(parameter)
        core.cruiser_he=role.role=='secondary_cruiser'
        core.destroyer_he=role.solver=='knife_destroyer'
        if core.destroyer_he:
            from .destroyer_he import profiles as he_profiles
            he_profiles()  # Never decode the hull table during a shot or helm update.
        core.battery_parameter=parameter
        core.installed_battery=getattr(formal_ui,'armament',None)
        core.ammunition_profiles=profiles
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
    cycle=ReloadViewCycle(max(delays) if delays else None,reload_preaim_seconds,
        duration_source='own GameParams artillery shotDelay; estimate only') if reload_wide_tracking else None
    acquisition=TargetAcquisition(models,read('output/wide-camera-response-calibration.json'),
                                  read('output/camera-response-calibration.json')['binocular_frustum_angle'],
                                  reload_cycle=cycle,scope_camera_reference=actor.scope_camera_reference)
    return weapons,actor,acquisition
