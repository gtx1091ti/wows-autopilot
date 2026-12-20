"""Shared surface-ship response from hull geometry, forces and engine data.

The empirical part describes turning gain and drift in dimensionless speed.
It has no ship identifiers or loadout lookups. The scale comes exclusively
from the selected hull and modules. See tools/fit_fleet_response.py.
"""
from dataclasses import asdict, replace
from math import log
from .control_rollout import MotionParameters
from .motion_dynamics import ShipMotionModel


def bound(v,lo,hi):
    return max(lo,min(hi,v))


def response_shape(hull,stock_speed):
    length=hull['size'][0]
    radius=hull['turningRadius']
    mass=hull.get('mass',0.)
    side=hull.get('sideDragCoef',0.)
    rudder=hull.get('rudderPower',0.)
    if min(length,radius,mass,side,rudder,stock_speed)<=0:
        raise ValueError('positive hull, inertia and rudder coefficients required')
    a=log((rudder/mass)/1.6)
    b=log((mass/side)/38.)
    c=log(radius/length/3.5)
    d=log(stock_speed/34.)
    e=log(radius/950.)
    # Clamps limit extrapolation for unusual hulls outside the training range.
    # Short hulls with high specific rudder force can yaw before their
    # course has caught up, then yaw back as the rudder is released.
    strength=bound((rudder/mass/length-.023)/.013,0.,1.)
    feedback=bound(.4151-.0566*log(rudder/mass/7)+.2676*log((mass/side)/52),.1,.85)
    return dict(reference_speed=stock_speed,transient=strength,feedback=strength*feedback,partial_gain=bound(.038+.10*a,.025,.19),
        low_power=bound(.414364-.124753*a+.004768*c-.066762*b,.1,.95),
        peak=bound(1.042653+.414502*a+.028831*b-.061654*c-1.027283*d+1.011122*e,.90,1.44),
        drop=bound(.167564+.085215*a-.054051*c-.00775*d+.123262*b,.04,.52),
        drift_deg=.96*bound(15.384564+.761216*a-1.169626*b-2.237153*c+14.735821*d-4.807737*e,7.,28.),
        drift_slope=bound(13.67031-1.738737*a+1.208222*b-2.274167*c,5.,30.),
        drift_center=bound(.786274-.019567*b-.018841*a,.60,.95))


def full_power_turn_loss(base, kind, maximum, reference):
    """Empirical excess at full ahead, before multiplying by actual helm load.

    Fit on matched input histories across two hull classes. A speed flag
    alone is below the observed knee. Bound extrapolation beyond the
    observed speed boosts and leave unsupported classes untouched.
    """
    if kind not in ('Cruiser','Battleship') or not reference>0:
        return base
    return base + .15*bound(maximum/reference-1.10,0.,.24)


def generalized(config, *, legacy_turn_loss=False):
    source=config.inputs()
    hull,engine=config.hull,config.engine
    stock=hull['maxSpeed']*(1+engine['speedCoef'])
    shape=response_shape(hull,stock)
    prop=source.propulsion
    # The measured power ratio applies to both directions. Forward
    # thrust already includes the square of the effective speed multiplier.
    prop=replace(prop,power_reverse=prop.power_forward/hull['backwardPowerCoef'])
    vmax=prop.max_forward
    actuator=source.actuator
    radius=source.turning_radius_km
    loss={'Battleship':.245,'Cruiser':.204,'Destroyer':.15,'AirCarrier':.25}[config.kind]
    # With equal normalized rudder travel, the remaining yaw settling time
    # falls as the available rudder force per unit mass increases.
    tau=bound(.37*(hull['mass']/hull['rudderPower'])**.82,.10,.65)
    params=MotionParameters(equilibrium_knots=(-prop.max_reverse,0.,vmax/4,vmax/2,.75*vmax,vmax),
        propulsion=prop,turning_radius_km=radius,km_per_second_per_knot=.0026854,
        rudder_rate_per_second=actuator['rudder_rate_per_second'],max_rudder_angle_deg=actuator['max_rudder_angle_deg'],
        yaw_tau=tau,full_rudder_speed_loss=loss,steering_calibrated=False)
    full_loss=loss if legacy_turn_loss else full_power_turn_loss(loss,config.kind,vmax,stock)
    k=dict(turning_radius_km=radius,yaw_tau_s=tau,normalization_speed_knots=vmax,
           km_per_second_per_knot=params.km_per_second_per_knot,
           rudder_exponent_at_full_speed=1.,turn_drag_loss=loss,full_ahead_turn_drag_loss=full_loss,
           turn_drag_exponent=.29,turn_drag_tau_s=.40,cruise_turn_compensation=1.,
           braking_turn_drag_fraction=.68,require_balanced_cruise_snap=True,preserve_power_reversal=True,
           downshift_from_speed=True,regularized_turn_drag=.10,brake_release_fraction=.1,
           course_slip_tau_s=.98+.2541*shape['transient'],fleet_response=shape)
    identity=dict(config.identity(),basis='structural_fleet_response',live_verified=False)
    bundle=dict(schema=1,parameters=asdict(params),kinematics=k,identity=identity,
                hullDimensionsM=dict(length=hull['size'][0],beam=hull['size'][1]))
    model=ShipMotionModel(params,k)
    model.identity=identity
    return model,bundle
