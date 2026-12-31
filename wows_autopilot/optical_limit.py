"""Feasible elevation for a hull-relative HE or SAP solution at the range stop."""
from math import hypot, isfinite, sqrt


def _xyz(x):
    return (isinstance(x,(list,tuple)) and len(x)==3 and
            all(type(v) in (float,int) and isfinite(v) for v in x))


def at_range_stop(measurement,origin,point,unit,reach):
    """Cap the selected height, with no change in horizontal intercept.

    The camera and gun do not share the same origin. Intersect the
    horizontal projection of camera -> impact with the range circle
    centred on gunPos, then lift this limiting sea ray to impact depth.
    Require the *measured* reticle to have reached the same circle.
    """
    camera=measurement.get('camera_center_native')
    rotation=measurement.get('camera_rotation_world_to_view')
    if (not _xyz(camera) or not _xyz(point) or not isinstance(rotation,(list,tuple))
            or len(rotation)!=3 or not _xyz(rotation[2]) or
            type(reach) not in (float,int) or not 0<reach<float('inf')
            or type(unit) not in (float,int) or abs(unit-.03)>1.e-6 or not isfinite(unit)
            or not isinstance(origin,dict) or any(type(origin.get(a)) not in (float,int)
                or not isfinite(origin[a]) for a in ('x','z'))):
        return None
    x,y,z=camera
    rx,ry,rz=rotation[2]
    if y<=0 or ry>=0 or not 0<point[1]<y:return None
    gx=x-origin['x']
    gz=z-origin['z']
    radius=reach/unit
    if hypot(gx,gz)>=radius:return None
    actual=hypot(gx-y*rx/ry,gz-y*rz/ry)*unit
    # Sight height, zoom and gun origin all change the distance that the
    # centre ray runs past the last reachable point. A fixed overrun in
    # map metres missed the enhanced-range Khabarovsk by a few metres.
    if not isfinite(actual) or actual<reach:return None
    dx=point[0]-x
    dz=point[2]-z
    distance=hypot(dx,dz)
    if not distance or distance*y/(y-point[1])<=radius-hypot(gx,gz):return None
    ux,uz=dx/distance,dz/distance
    along=sqrt(radius*radius-(gx*uz-gz*ux)**2)-(gx*ux+gz*uz)
    if not 0<distance<along:return None
    # Bind this stop to the chosen column. A high camera still slewing
    # from a different bearing, or above the requested height, is not
    # evidence for lowering a point on the new ship.
    if rx*ux+rz*uz<=0:return None
    requested=distance*y/(y-point[1])
    if (requested<=along or
            actual>hypot(gx+requested*ux,gz+requested*uz)*unit):return None
    ceiling=y*(1.-distance/along)
    return ceiling if 0<ceiling<point[1] else None


def constrain_height(lead,prep,shell,dimensions,reach):
    """Closest reachable point on this column, never a different section.

    If the best point would be outside the dispersion pattern centred
    on the reachable column, keep the original hold. No allowance for
    a failed lock, hidden target or unobserved shell is made here.
    """
    measure=prep.get('measurement') or {}
    if (shell.kind not in ('HE','CS') or not reach or not isinstance(measure,dict)
            or measure.get('target_ui_id')!=lead.get('target_id')
            or measure.get('observed_game_clock')!=lead.get('observed_at')):
        return lead
    selection=lead.get('impact_selection') or {}
    anchor=selection.get('anchor_m')
    position=measure.get('position_native')
    if not _xyz(anchor) or not _xyz(position):return lead
    hoop=(prep.get('weapon_observation') or {}).get('hoop') or {}
    x,h,z=lead['offset_native_world']
    point=(position[0]+x,position[1]+h,position[2]+z)
    limit=at_range_stop(measure,hoop.get('gunPos'),point,prep.get('native_unit_km'),reach)
    if limit is None:return lead
    height=(limit-position[1])*15
    delta=lead['aim_height_m']-height
    if not max(0.,dimensions.waterline_height)<height<lead['aim_height_m']:return lead
    km=(selection.get('impact_pose')or{}).get('range_km')
    if type(km) not in (float,int) or not 0<km<=reach:return lead
    try:_,vertical,_=shell.pattern(km)
    except (ValueError,ArithmeticError):return lead
    if not 0<2*delta<=vertical:return lead
    adjusted=dict(selection,anchor_m=(anchor[0],height,anchor[2]),unconstrained_anchor_m=anchor,
                  vertical_limit='observed_artillery_range',range_limit_km=reach)
    return dict(lead,impact_selection=adjusted,original_height_m=lead['aim_height_m'],
                aim_height_m=height,offset_native_world=(x,height/15,z))
