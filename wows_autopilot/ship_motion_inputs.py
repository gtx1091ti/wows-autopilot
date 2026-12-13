"""Variant-specific GameParams inputs shared by propulsion, rudder and motion verification."""
from dataclasses import dataclass
from math import isfinite

from .actuator_profile import rudder_actuator
from .propulsion import PropulsionParameters


def hull_envelope(hull,native_unit_km):
    """GameParams size is full length/beam. One native unit spans 15 resource metres."""
    size=hull.get('size')
    if (not isinstance(size,(list,tuple)) or len(size)<2 or
            not all(type(v) in (float,int) and isfinite(v) and v>0 for v in (*size[:2],native_unit_km)) or
            size[0]<=size[1]):
        raise ValueError('complete physical hull dimensions and positive native scale required')
    return dict(halfLengthKm=size[0]*native_unit_km/30,halfBeamKm=size[1]*native_unit_km/30)


@dataclass(frozen=True)
class ShipMotionInputs:
    propulsion: PropulsionParameters
    actuator: dict
    turning_radius_km: float
    hull_resource_values: dict

    @classmethod
    def from_components(cls, hull, engine, modifiers=None, *, active_boost_logic=None):
        radius=hull['turningRadius']
        if type(radius) not in (float,int) or not isfinite(radius) or radius<=0:
            raise ValueError('positive hull turningRadius required')
        # Keep coefficients in their native units until their effect can be checked on more than one hull.
        resource={k:hull[k] for k in ('mass','draft','rudderPower','sideDragCoef','backwardMovementDragCoef')
                  if k in hull and type(hull[k]) in (int,float) and isfinite(hull[k])}
        return cls(PropulsionParameters.from_components(hull,engine,modifiers,active_boost_logic=active_boost_logic),
                   rudder_actuator(hull,modifiers or {}),radius/1000,resource)
