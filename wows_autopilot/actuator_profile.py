"""Sourced rudder timing, separate from empirically validated hull response."""
from dataclasses import replace,asdict
from math import isfinite
from .control_rollout import MotionParameters
from .propulsion import PropulsionParameters

SOURCE='https://github.com/WoWs-Builder-Team/WoWs-ShipBuilder/blob/538e63027a55f0d08212d985e62220043f44fe61/src/WoWsShipBuilder.Common/Features/DataContainers/Ship/ManeuverabilityDataContainer.cs'


def rudder_actuator(hull,modifiers=None):
    raw=hull['rudderTime'];angle=hull['maxRudderAngle'];modifier=(modifiers or {}).get('SGRudderTime',1.)
    if any(type(v) not in (int,float) or not isfinite(v) or v<=0 for v in (raw,angle,modifier)) or angle>90:
        raise ValueError('finite hull rudder timing, angle and modifier required')
    traverse=raw*modifier/1.305
    return {'raw_rudder_time':raw,'rudder_shift_modifier':modifier,'max_rudder_angle_deg':angle,
            'full_traverse_seconds':traverse,'center_to_full_seconds':traverse/2,
            'rudder_rate_per_second':2/traverse,'source':SOURCE,
            'formula':'full_traverse = raw_rudder_time * modifier / 1.305; normalized_rate = 2 / full_traverse',
            'cross_ship_native_validation_claimed':False}


def motion_parameters(profile,candidate):
    parameters=MotionParameters(**profile['parameters']);actuator=candidate.get('actuator')
    calibration=candidate.get('propulsion_calibration')
    if calibration:
        binding={'parameter_id':profile.get('ship_parameter_id'),'build':profile.get('build'),
                 'source_propulsion':asdict(parameters.propulsion),'modifiers':profile.get('motion_modifiers',{})}
        if calibration['profile_binding']!=binding:raise ValueError('propulsion calibration loadout/source mismatch')
        parameters=replace(parameters,propulsion=PropulsionParameters(**calibration['parameters']))
    if actuator is None:
        if profile.get('ship_parameter_id')!=4074714928:raise ValueError('legacy measured actuator is Schlieffen-specific')
        return replace(parameters,rudder_rate_per_second=.12400954537077774)
    if actuator.get('parameter_id')!=profile.get('ship_parameter_id') or actuator.get('build')!=profile.get('build'):
        raise ValueError('actuator/ship/build binding mismatch')
    expected=rudder_actuator({'rudderTime':actuator['raw_rudder_time'],'maxRudderAngle':actuator['max_rudder_angle_deg']},
                             {'SGRudderTime':actuator['rudder_shift_modifier']})
    if any(abs(expected[k]-actuator[k])>1e-10 for k in ('rudder_rate_per_second','full_traverse_seconds','center_to_full_seconds')):
        raise ValueError('actuator values disagree with sourced formula')
    equilibrium=parameters.equilibrium_knots
    if parameters.propulsion is not None:
        propulsion=parameters.propulsion
        equilibrium=(-propulsion.max_reverse,0.,propulsion.max_forward/4,propulsion.max_forward/2,
                     propulsion.max_forward*.75,propulsion.max_forward)
    return replace(parameters,rudder_rate_per_second=expected['rudder_rate_per_second'],max_rudder_angle_deg=expected['max_rudder_angle_deg'],equilibrium_knots=equilibrium)
