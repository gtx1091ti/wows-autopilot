"""Three ship dimensions -> approximate five-part anchors, no armor mesh required."""
from dataclasses import dataclass
from math import sin,cos,isfinite

PARTS=('superstructure','bow','stern','waterline_belt','upper_belt')
REGION_PARTS=('bow_low','stern_low','forward_waterline_belt','aft_waterline_belt',
              'forward_upper_belt','aft_upper_belt','mid_upper_hull',
              'deck','forward_mix','aft_mix')
AIM_PARTS=PARTS+REGION_PARTS

def world_offset_to_ship(offset,yaw):
    if len(offset)!=3 or not all(isfinite(v) for v in (*offset,yaw)):raise ValueError('finite offset and yaw required')
    x,y,z=offset;c,s=cos(yaw),sin(yaw)
    return c*x-s*z,y,s*x+c*z

def ship_offset_to_world(offset,yaw):
    if len(offset)!=3 or not all(isfinite(v) for v in (*offset,yaw)):raise ValueError('finite offset and yaw required')
    x,y,z=offset;c,s=cos(yaw),sin(yaw)
    return c*x+s*z,y,-s*x+c*z

@dataclass(frozen=True)
class ShipDimensions:
    length: float
    deck_height: float
    waterline_height: float=0.
    source: str=''
    parameter_id: int | None=None

    def __post_init__(self):
        if not all(isfinite(v) for v in (self.length,self.deck_height,self.waterline_height)) or self.length<=0 or self.deck_height<=self.waterline_height:
            raise ValueError('finite positive length and deck above waterline required')

def local_anchors(dimensions):
    """Metres. Preserve the 6 m reference hull, without scaling above it.

    Belt heights are waterline offsets. Short freeboards cap them below
    the deck. The superstructure starts at the ship-specific deck height.
    """
    d=dimensions
    reference=min(6.,d.deck_height-d.waterline_height)
    return {'superstructure':(0.,d.deck_height+4.8,0.),
            'bow':(0.,d.waterline_height+.55*reference,.38*d.length),
            'stern':(0.,d.waterline_height+.55*reference,-.38*d.length),
            'waterline_belt':(0.,d.waterline_height+.12*reference,0.),
            'upper_belt':(0.,d.waterline_height+.65*reference,0.)}


def region_anchors(dimensions):
    """Use the same vertical references for every longitudinal variant."""
    d=dimensions
    points=local_anchors(d)
    for name,base,fraction in (('bow_low','waterline_belt',.38),('stern_low','waterline_belt',-.38),
            ('forward_waterline_belt','waterline_belt',.18),('aft_waterline_belt','waterline_belt',-.18),
            ('forward_upper_belt','upper_belt',.18),('aft_upper_belt','upper_belt',-.18)):
        points[name]=(0.,points[base][1],fraction*d.length)
    points['mid_upper_hull']=(0.,d.waterline_height+.8*min(6.,d.deck_height-d.waterline_height),0.)
    points['deck']=(0.,d.deck_height,0.)
    for end,sign in (('forward',1.),('aft',-1.)):
        # Cover upper hull, exposed end and lower superstructure together.
        points[end+'_mix']=(0.,d.deck_height+1.5,sign*.18*d.length)
    return points

def world_region_anchor(dimensions,center_native,yaw,scale,part):
    if part not in AIM_PARTS:raise ValueError('known aim region required')
    offset=ship_offset_to_world(tuple(v*scale for v in region_anchors(dimensions)[part]),yaw)
    return tuple(center_native[i]+offset[i] for i in range(3))

def world_anchors(dimensions,center_native,yaw_radians,dimension_to_native):
    if (len(center_native)!=3 or not all(isfinite(v) for v in (*center_native,yaw_radians,dimension_to_native)) or dimension_to_native<=0):
        raise ValueError('finite pose and explicit positive scale required')
    c,s=cos(yaw_radians),sin(yaw_radians);result={}
    for name,(x,y,z) in local_anchors(dimensions).items():
        result[name]=(center_native[0]+dimension_to_native*(c*x+s*z),
                      center_native[1]+dimension_to_native*y,
                      center_native[2]+dimension_to_native*(-s*x+c*z))
    # Center-plane references are intentional: lock-on supplies the aiming-plane
    # interpretation. These are not claimed to lie on exact exposed armor plates.
    return result

def predicted_anchors(dimensions,motion,impact_delay_seconds,native_unit_km,dimension_to_native):
    """The decision layer chooses the time; the camera layer receives the points."""
    if not isfinite(native_unit_km) or native_unit_km<=0:raise ValueError('positive world scale required')
    heading=motion.heading_at(impact_delay_seconds)
    if heading is None:raise ValueError('target heading unavailable')
    x,z=motion.at(impact_delay_seconds)
    return world_anchors(dimensions,(x/native_unit_km,0.,z/native_unit_km),heading,dimension_to_native)
