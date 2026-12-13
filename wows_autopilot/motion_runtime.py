"""One loadout-bound candidate bundle for Python and the Node strategy worker."""
import hashlib,json
from dataclasses import asdict
from pathlib import Path
from .actuator_profile import motion_parameters
from .motion_dynamics import ShipMotionModel
from .ship_motion_inputs import hull_envelope


def load_shared_motion(root,profile=None,candidate_path=None):
    root=Path(root).resolve();profile_path=root/'output/live-motion-profile.json'
    profile=profile if profile is not None else json.loads(profile_path.read_text(encoding='utf8'))
    path=Path(candidate_path) if candidate_path else root/'output/controlled-motion-candidate-v8.json'
    if not path.is_absolute():path=root/path
    path=path.resolve();path.relative_to(root)
    candidate=json.loads(path.read_text(encoding='utf8'));parameters=motion_parameters(profile,candidate)
    profile_value_hash=hashlib.sha256(json.dumps(profile,sort_keys=True,separators=(',',':')).encode()).hexdigest()
    profile_source_matches=profile_path.exists() and json.loads(profile_path.read_text(encoding='utf8'))==profile
    identity={'candidate_sha256':hashlib.sha256(path.read_bytes()).hexdigest(),
              'profile_sha256':hashlib.sha256(profile_path.read_bytes()).hexdigest() if profile_source_matches else profile_value_hash,
              'profile_hash_basis':'source_file' if profile_source_matches else 'supplied_profile_canonical_value',
              'profile_value_sha256':profile_value_hash,
              'ship_parameter_id':profile['ship_parameter_id'],'build':profile['build'],
              'candidate_path':path.relative_to(root).as_posix()}
    bundle={'schema':1,'parameters':asdict(parameters),'kinematics':candidate['parameters'],'identity':identity}
    # Historical source snapshots may not contain the resource. Never borrow a
    # different ship's dimensions when selecting a variant for a live bundle.
    actuator=candidate.get('actuator') or {}
    if profile.get('ship_parameter') and actuator.get('hull_component'):
        resource=root/'assets/parameters'/str(profile['build'])/(profile['ship_parameter']+'.json')
        if resource.is_file():
            raw=resource.read_bytes()
            data=json.loads(raw)
            if (hashlib.sha256(raw).hexdigest()!=actuator.get('parameter_file_sha256') or
                    data['parameter_id']!=profile['ship_parameter_id'] or data['build']!=profile['build']):
                raise ValueError('hull resource binding mismatch')
            hull=data['raw_ship'][actuator['hull_component']]
            bundle['hullDimensionsM']=dict(length=hull['size'][0],beam=hull['size'][1])
            hull_envelope(hull,.03)  # validate the resource before exporting it
    model=ShipMotionModel(parameters,candidate['parameters']);model.identity=identity
    return model,bundle


def resource_motion(record,hull_name,engine_name,*,modifiers=None,boost=None):
    """Build a portable, offline motion prior from an explicit GameParams configuration.

    No equilibrium speeds, absolute turning radius, propulsion correction, gear
    platforms or time constants are imported from a fitted ship. The steering
    response and drag are uncalibrated priors until manoeuvres are observed.
    """
    from .ship_motion_inputs import ShipMotionInputs
    from .control_rollout import MotionParameters
    raw=record['raw_ship']
    for kind,name in (('hull',hull_name),('engine',engine_name)):
        options={c for upgrade in raw['ShipUpgradeInfo'].values() if isinstance(upgrade,dict)
                 for c in upgrade.get('components',{}).get(kind,[])}
        if name not in options:raise ValueError('unbound '+kind+' component')
    hull=raw[hull_name]
    source=ShipMotionInputs.from_components(hull,raw[engine_name],modifiers,active_boost_logic=boost)
    actuator=source.actuator
    prop=source.propulsion
    radius=source.turning_radius_km
    vmax=prop.max_forward
    hull_envelope(hull,.03)
    # Scale the unobserved yaw relaxation with the physical rudder travel time.
    # The divisor and the full-rudder speed loss are hypotheses, not game constants.
    tau=actuator['center_to_full_seconds']/12.
    params=MotionParameters(equilibrium_knots=(-prop.max_reverse,0.,vmax/4,vmax/2,.75*vmax,vmax),
        propulsion=prop,turning_radius_km=radius,km_per_second_per_knot=.0026854,
        rudder_rate_per_second=actuator['rudder_rate_per_second'],max_rudder_angle_deg=actuator['max_rudder_angle_deg'],
        yaw_tau=tau,full_rudder_speed_loss=.25,steering_calibrated=False)
    k=dict(turning_radius_km=radius,yaw_tau_s=tau,normalization_speed_knots=vmax,
           km_per_second_per_knot=params.km_per_second_per_knot,
           rudder_exponent_at_full_speed=1.,turn_drag_loss=params.full_rudder_speed_loss,
           turn_drag_tau_s=tau,turn_drag_exponent=1.,turn_drag_gear_cap=True)
    identity={'build':record['build'],'ship_parameter_id':record['parameter_id'],'hull':hull_name,
              'engine':engine_name,'modifiers':dict(modifiers or {}),'boost':dict(boost or {}),
              'basis':'resource_motion_prior','live_verified':False}
    bundle=dict(schema=1,parameters=asdict(params),kinematics=k,identity=identity,
                hullDimensionsM=dict(length=hull['size'][0],beam=hull['size'][1]))
    model=ShipMotionModel(params,k)
    model.identity=identity
    return model,bundle
