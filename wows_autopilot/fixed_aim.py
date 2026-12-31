"""World of Warships HE/SAP point choice on the predicted impact pose.

Score direct first-contact penetration with compartment-specific evidence.
There is no estimate of exact compartment HP, fires or server RNG.
"""
from bisect import bisect_right
from functools import lru_cache
from dataclasses import replace
from math import atan2, ceil, cos, degrees, floor, hypot, isfinite, radians, sin

import numpy as np
import zstandard as zstd

from .coarse_aim_points import region_anchors
from .fleet_weapons import ROOT
from .plate_views import FALL,STEP,SPACING,hull_keys,plane,contact_plane
from .section_evidence import FRESH,STRUCTURE,CASEMATE,BOW,STERN

POINTS=('superstructure','deck','upper_belt','waterline_belt',
        'forward_mix','aft_mix','bow','stern')
LARGE=('Battleship','Cruiser','AirCarrier','AircraftCarrier')


@lru_cache(maxsize=1024)
def _anchors(dim):
    points=region_anchors(dim)
    # The AP reference is capped at 6 m of freeboard. On tall hulls that
    # can point into the main belt. Keep the HE/SAP point below the deck.
    points['upper_belt']=(0.,dim.waterline_height+.85*(dim.deck_height-dim.waterline_height),0.)
    return points


def plate_value(shell, thickness, incidence):
    """Nominal thickness in mm, local angle from plate normal in degrees."""
    if not isfinite(thickness) or not 0<thickness<=shell.penetration_mm:
        return 0.
    if shell.kind=='HE':
        return 1.
    if shell.kind!='CS' or not 0<=incidence<=90:
        return 0.
    if shell.caliber_mm>14.3*thickness:
        return 1.
    if incidence>=shell.ricochet_always:
        return 0.
    if incidence<=shell.ricochet_start:
        return 1.
    # Linear risk in the partial ricochet band is a scoring assumption.
    return (shell.ricochet_always-incidence)/(shell.ricochet_always-shell.ricochet_start)


@lru_cache(maxsize=128)
def _response(shell):
    return np.asarray([plate_value(shell,shell.penetration_mm,i)for i in range(91)])


def plate_field(shell,mm,angles):
    valid=(mm>0.)&(mm<=shell.penetration_mm)
    if shell.kind=='HE':
        return valid.astype(float)
    slope=_response(shell)[angles]
    return valid*np.where(shell.caliber_mm>14.3*mm,1.,slope)


@lru_cache(maxsize=64)
def _footprint(sigma,wide=False):
    """Normalized transverse quadrature, including missed water and sky.

    The client does not expose a per-shell distribution. See the held-out
    comparison in SURFACE_AIM.md. Retain the wider areal Gaussian as an
    independent sensitivity check before a mode change.
    """
    if wide:
        v=np.arange(-12,13,dtype=float)/12.
        u,v=np.meshgrid(v,v)
        d=u*u+v*v
        mask=d<=1.
        w=np.exp(-.5*sigma*sigma*d[mask])
        return u[mask],v[mask],w/w.sum()
    nodes,measure=np.polynomial.legendre.leggauss(16)
    r=np.repeat((nodes+1.)*.5,32)
    az=np.tile(np.linspace(0.,2.*np.pi,32,endpoint=False),16)+np.repeat(np.arange(16)*.434,32)
    base=np.repeat(measure,32)*np.exp(-.5*(r*sigma)**2)
    def regularized(core):
        weights=base*np.minimum(1.,r/core)
        return weights/weights.sum()
    return r*np.cos(az),r*np.sin(az),.5*(regularized(.15)+regularized(.35))


@lru_cache(maxsize=64)
def variance_gap(sigma):
    central,broad=(float(np.sum(x*x*w))for x,_,w in
                   (_footprint(sigma),_footprint(sigma,True)))
    return broad-central


def spread_weight(pose,sigma,vertical_m,descent):
    """Map a range forecast's uncertainty onto the descending ray.

    38 replay alignments including the observation/receipt delay gave
    a mean within-battle RMS of 0.60 map metres per second squared.
    This widens the score envelope only, never the predicted point or
    accepted aiming error. Bound it by the independent wide pattern.
    """
    flight=pose.get('flight_time_s')
    if type(flight) not in (float,int) or not .1<=flight<=15:return 0.
    relative=.60*flight*flight*sin(radians(descent))/vertical_m
    gap=variance_gap(sigma)
    return min(1.,relative*relative/gap) if gap>0. else 0.


def weighted_area(image,cx,cy,rx,ry,sigma,wide=False):
    """Integrate the hit value at several fixed centres in raster units."""
    u,v,w=_footprint(sigma,wide)
    x=cx[:,None]+rx*u
    y=cy[:,None]+ry*v
    # Outside the measured first-contact plane the value is zero. Blend
    # *outcomes*, never average the thickness of a thick and a thin plate.
    h,width=image.shape
    x=np.clip(x+1.,0.,width+1.)
    y=np.clip(y+1.,0.,h+1.)
    i=x.astype(np.int32)
    j=y.astype(np.int32)
    dx=x-i
    dy=y-j
    base=i+j*(width+3)
    padded=np.zeros((h+3,width+3))
    padded[1:h+1,1:width+1]=image
    flat=padded.ravel()
    a=flat[base]*(1.-dx)+flat[base+1]*dx
    b=flat[base+width+3]*(1.-dx)+flat[base+width+4]*dx
    return ((1.-dy)*a+dy*b)@w


@lru_cache(maxsize=2048)
def _facing(dim,side,root):
    """Fixed named sites on a *visible* flank, shared by scoring and the lead."""
    from .plate_views import manifest
    db=manifest(root)
    variants=db['ships'][str(dim.parameter_id)]['variants']
    entries=[db['planes'][k]['anchors'][str(side)] for k in sorted(set(variants.values()))]
    points=dict(_anchors(dim))
    for name in ('upper_belt','waterline_belt','bow','stern'):
        if not all(name in entry for entry in entries):
            continue
        x,y,z,mm=entries[0][name]
        if (not all(isfinite(v) for v in (x,y,z,mm)) or abs(z)>dim.length*.6
                or not 0<=y<=max(40.,2.*dim.deck_height)
                or not 0<x*(1 if side==90 else -1)<dim.length*.3 or mm<=0):
            continue
        # No invented average through a bulge on an unknown hull variant.
        if all(entry[name]==entries[0][name] for entry in entries):
            points[name]=(x,y+dim.waterline_height,z)
    return points


def _body_point(dim,bearing,part,root):
    """Use true panel depth to compensate for descent across the beam."""
    face=_facing(dim,90 if bearing<180 else 270,root)[part]
    if not face[0]:return face
    # Across a bow/stern view the facing flank changes sign. It approaches
    # the centreline continuously before the opposite flank becomes visible.
    scale=min(1.,2.*abs(sin(radians(bearing))))
    return face[0]*scale,face[1],face[2]


@lru_cache(maxsize=8192)
def _projected(dim,bearing,fall,root=ROOT):
    a=radians(bearing*STEP)
    b=radians(FALL[fall])
    points=[_body_point(dim,bearing*STEP,k,root)for k in POINTS]
    # The client uses 15 physical metres per model unit and 30 map metres.
    x,y,z=np.asarray(points).T*2.
    y-=2.*dim.waterline_height
    dx,dy=SPACING[fall]
    return (x*cos(a)-z*sin(a))/dx,(y*cos(b)-(x*sin(a)+z*cos(a))*sin(b))/dy


def _plate_scores(root,key,dim,shell,bearing,fall,rx,ry,factors,wide=False):
    if factors==FRESH:
        x,y,mm,angles=plane(root,key,bearing,fall)
        value=plate_field(shell,mm,angles)
    else:
        x,y,mm,angles,shield,groups=contact_plane(root,key,bearing,fall,compartments=True)
        value=plate_field(shell,mm,angles)*np.asarray(factors)[groups]
        value[shield]=0.
    cx,cy=_projected(dim,bearing,fall,root)
    dx,dy=SPACING[fall]
    return weighted_area(value,cx-x,cy-y,rx/dx,ry/dy,shell.sigma,wide)


@lru_cache(maxsize=8192)
def _column(root,key,dim,shell,bearing,quarter_km,factors,wide=False):
    rx,ry,down=shell.pattern(quarter_km*.25)
    if down>FALL[-1]:
        raise ValueError('descent outside contact measurements')
    lo=min(len(FALL)-2,bisect_right(FALL,down)-1)
    weight=(down-FALL[lo])/(FALL[lo+1]-FALL[lo])
    a=_plate_scores(root,key,dim,shell,bearing,lo,rx,ry,factors,wide)
    b=_plate_scores(root,key,dim,shell,bearing,lo+1,rx,ry,factors,wide)
    return a+(b-a)*weight


def _interpolate(cell,bearing,km,limit):
    i=floor(bearing/STEP)
    angle=bearing/STEP-i
    j=max(1,min(limit*4-1,floor(km*4)))
    dist=km*4-j
    def one(idx):
        low=cell(idx,j)
        if dist==0.:return low
        high=cell(idx,j+1)
        return low+(high-low)*dist
    left=one(i%(360//STEP))
    if angle==0.:return left
    right=one((i+1)%(360//STEP))
    return left+(right-left)*angle


def _scores(root,key,dim,shell,bearing,km,factors=FRESH,wide=False):
    return _interpolate(lambda idx,j:_column(root,key,dim,shell,idx,j,factors,wide),
                        bearing,km,len(shell.fall))


def _direct(root,keys,dim,shell,bearing,km,factors,wide=False):
    # Never infer an unobserved hull upgrade from tier or current HP.
    return np.minimum.reduce([_scores(root,key,dim,shell,bearing,km,factors,wide) for key in keys])


# Only a direct end shot requires this extra test. The precomputed central
# and mixed references remain available during any manoeuvre.
MIN_END_CONFIDENCE=.70


def _end_slip(dim,pose,motion):
    """Conservative local fore/aft error in map metres, not a server statistic."""
    flight=pose.get('flight_time_s')
    if type(flight) not in (int,float) or not .1<=flight<=15 or not motion:return None
    q=motion.get('history_qualification') or {}
    dv=q.get('velocity_error_km_s')
    dw=q.get('turn_error_rad_s')
    residual=motion.get('fit_residual_game_m')
    if not all(type(v) in (float,int) and isfinite(v) and v>=0 for v in (dv,dw,residual)):
        return None
    # Allow a throttle/helm change during flight in addition to measured
    # velocity and rotation error. A bow is about one physical length from
    # the centre in this client's doubled map scale. Bucket *up* for reuse.
    error=residual+flight*(1000.*dv+dw*dim.length)+.5*flight*flight
    return 5*ceil(max(.06*dim.length,error)/5.)


@lru_cache(maxsize=2048)
def _end_cell(root,key,dim,shell,bearing,quarter_km,slip):
    """Five footprints. Only penetrations of that end itself count here."""
    rx,ry,down=shell.pattern(quarter_km*.25)
    if down>FALL[-1]:return np.zeros((2,5))
    lo=min(len(FALL)-2,bisect_right(FALL,down)-1)
    t=(down-FALL[lo])/(FALL[lo+1]-FALL[lo])
    a=radians(bearing*STEP)
    out=np.zeros((2,5))
    for f,w in ((lo,1.-t),(lo+1,t)):
        if not w:continue
        b=radians(FALL[f])
        x,y,mm,angle,shield,groups=contact_plane(root,key,bearing,f,compartments=True)
        cx,cy=_projected(dim,bearing,f,root)
        dx,dy=SPACING[f]
        value=plate_field(shell,mm,angle)
        value[shield]=0.
        # Project fore/aft and transverse error onto the incoming plane.
        du=slip*np.array((0.,sin(a),-sin(a),.5*cos(a),-.5*cos(a)))/dx
        dv=slip*sin(b)*np.array((0.,cos(a),-cos(a),-.5*sin(a),.5*sin(a)))/dy
        for i,(part,zone) in enumerate((('bow',BOW),('stern',STERN))):
            j=POINTS.index(part)
            out[i]+=w*weighted_area(value*(groups==zone),cx[j]-x+du,cy[j]-y+dv,rx/dx,ry/dy,shell.sigma,wide=True)
    return out


def _direct_ends(root,keys,dim,shell,pose,bearing,surveys,factors,motion,down):
    # Preserve centre fire until there is positive evidence of saturation
    # in every normally damageable central compartment. Unknown is fresh.
    if factors[STRUCTURE]>.5:return {}
    allowed=_usable(shell,surveys,pose,down)
    if factors[CASEMATE]>.5 and any(p in allowed for p in ('upper_belt','deck','waterline_belt')):
        return {}
    slip=_end_slip(dim,pose,motion)
    if not slip or slip>dim.length*.45:return {}
    candidates=[(i,part) for i,(part,zone) in enumerate((('bow',BOW),('stern',STERN)))
        if factors[zone]==1. and part in allowed]
    if not candidates:return {}
    out=np.minimum.reduce([_interpolate(lambda i,j:_end_cell(root,key,dim,shell,i,j,slip),
               bearing,pose['range_km'],len(shell.fall)) for key in keys])
    return {part:float(out[i].min())for i,part in candidates}

FLANKS=frozenset(('upper_belt','waterline_belt','bow','stern'))
WEATHER=frozenset(('deck','forward_deck','aft_deck'))
PART_POINTS={
    'superstructure':('superstructure',),'upper_belt':('upper_belt',),
    'waterline_belt':('waterline_belt',),'deck':('deck',),
    'bow':('bow','forward_mix'),'stern':('stern','aft_mix'),
    'forward_deck':('forward_mix','bow'),'aft_deck':('aft_mix','stern'),
}


def _part_open(shell,name,mm,incidence,aspect,down,*,holding=False):
    """A representative, directly exposed panel, not the tail of an ellipse."""
    if not 0.<mm<=shell.penetration_mm:return False
    if shell.kind=='HE':return True
    if shell.caliber_mm>14.3*mm:return True
    if name in WEATHER:
        # The fall at the actual predicted range is continuous. Do not
        # borrow a plunging trajectory from the next grid point.
        return max(90.-down,incidence)<shell.ricochet_always
    if name in FLANKS:
        # A curved tip or transom seen end-on is not an exposed flank.
        # Look for a good local normal to enter. While already using the
        # mode, keep a still-usable face through the early ricochet band.
        tangent=sin(radians(aspect))*cos(radians(down))
        if tangent<=cos(radians(shell.ricochet_always)):return False
        stop=(shell.ricochet_start+shell.ricochet_always)*.5 if holding else shell.ricochet_start
        return incidence<=stop and incidence<shell.ricochet_always
    return incidence<shell.ricochet_always


def _usable(shell,surveys,pose,down,*,holding=False):
    result=[]
    for name in PART_POINTS:
        if pose['aspect_degrees']<50.:
            if pose['exposed_end']=='bow' and name in ('stern','aft_deck'):continue
            if pose['exposed_end']=='stern' and name in ('bow','forward_deck'):continue
        if all(name in row and _part_open(shell,name,*row[name],pose['aspect_degrees'],
                down,holding=holding) for row in surveys):
            result.append(name)
    return tuple(result)


def mode_for_parts(active,pair,surveys,pose,down):
    """Identify the structural reason to consider a mode, before comparing footprints."""
    if not pair or not surveys or not all(surveys):return None
    normal,alternate=pair
    if (normal.alternate or not alternate.alternate or active.kind!='CS'
            or normal.penetration_mm>=alternate.penetration_mm or
            any(s.ship!=active.ship or s.kind!='CS' or s.physics!=active.physics
                or s.fall!=active.fall or s.salvo_count!=1 for s in pair)):
        return None
    observed=alternate if active.alternate else normal
    if (active.ammo!=observed.ammo or active.penetration_mm!=observed.penetration_mm
            or active.ricochet_start!=observed.ricochet_start
            or active.ricochet_always!=observed.ricochet_always):
        return None
    # Use the same angle qualification for both modes. Only a newly
    # penetrable part can request the high-penetration shell. All possible
    # unobserved hull upgrades must agree on this reason.
    def usable(shot):
        return _usable(shot,surveys,pose,down,holding=active.alternate)
    ordinary=usable(normal)
    high=usable(alternate)
    unlocked=tuple(k for k in high if k not in ordinary and
                   all(s[k][0]>normal.penetration_mm for s in surveys))
    return dict(observed_ammo=active.ammo,unlocked_parts=unlocked,
                normal_parts=ordinary,alternate_parts=high)


def _points(eligible,ends):
    # Pure ends must qualify independently. A fore/aft mixture retains
    # the centre of the footprint over the hull, not over the very tip.
    out={point for region in eligible for point in PART_POINTS[region]}
    for part in ('bow','stern'):
        if ends.get(part,0.)<MIN_END_CONFIDENCE:
            out.discard(part)
    return out


def _best(scores,allowed,previous=None):
    candidates=[p for p in scores if p in allowed and scores[p]>0.]
    if not candidates:return None
    best=max(candidates,key=scores.get)
    if previous in candidates and scores[previous]>=.975*scores[best]:
        return previous
    return best


def _dual_choice(mode,pair,active,normal,alternate,normal_wide,alternate_wide,
                 normal_centre,alternate_centre,normal_ends,high_ends,previous):
    """Run the same point selection twice; F never substitutes a shot receipt.

    A named part has to open. At its point the higher penetration must
    matter, and the best usable solution must beat the normal solution,
    including under the wider pattern. No reload or alpha weighting.
    """
    baseline=_points(mode['normal_parts'],normal_ends)|{'superstructure'}
    high=_points(mode['alternate_parts'],high_ends)|{'superstructure'}
    opened=_points(mode['unlocked_parts'],high_ends)
    base=_best(normal,baseline) or 'superstructure'
    best=_best(alternate,high) or 'superstructure'
    ordinary_wide=_best(normal_wide,baseline) or 'superstructure'
    ordinary_centre=_best(normal_centre,baseline) or 'superstructure'
    # A one-code improvement in two 8-bit tables is unresolved. The
    # interpolation error in the held-out angular sweep was about 2 pp.
    # Keep a confirmed mode through the final uncertain interpolation cell.
    noise=2./255. if active.alternate else .02
    def opens(p):
        return (alternate_centre[p]-normal_centre[p]>noise and
                alternate_wide[p]-normal_wide[p]>noise)
    anchors={p for p in opened if p in alternate and opens(p)}
    witness=_best(alternate,anchors)
    # Require a real opening *and* evidence at the chosen point. A
    # central mixture can span upper side and superstructure, but an
    # isolated end never grants the same privilege to a central shot.
    centre=('upper_belt','deck','waterline_belt','superstructure','forward_mix','aft_mix')
    connected=any(p in anchors for p in ('upper_belt','deck','waterline_belt'))
    supported={p for p in high if p in alternate and
        (p in anchors or (connected and p in centre and opens(p)))}
    viable={p for p in supported if min(alternate_centre[p]-normal_centre[ordinary_centre],
                  alternate_wide[p]-normal_wide[ordinary_wide])>noise}
    use_high=bool(viable)
    if use_high:
        # A tie preference cannot suppress a different winning solution.
        best=_best(alternate,viable)
        if 'upper_belt' in viable and alternate['upper_belt']>=.975*alternate[best]:
            best='upper_belt'
    guard=alternate_wide[best]-normal_wide[ordinary_wide]
    desired=pair[int(use_high)]
    compare=witness or _best(alternate,opened)
    mode.update(desired_ammo=desired.ammo,want_alternate=use_high,
                switch=active.ammo!=desired.ammo,normal_point=base,alternate_point=best,
                normal_best=round(normal[base],5),alternate_best=round(alternate[best],5),
                normal_at_alternate=round(normal[best],5),
                evidence_point=compare,wide_advantage=round(guard,5),
                centre_advantage=round(alternate_centre[best]-normal_centre[ordinary_centre],5),
                normal_at_evidence=round(normal[compare],5) if compare else None,
                alternate_at_evidence=round(alternate[compare],5) if compare else None,
                reason='better_exposed_part' if use_high else
                       'no_new_part' if not mode['unlocked_parts'] else
                       'isolated_or_uncertain_part' if not supported else 'ordinary_point_more_reliable')
    if active.alternate:
        if previous in (viable if use_high else high) and alternate.get(previous,0.)>=.975*alternate[best]:
            return previous
        return best
    return _best(normal,baseline,previous) or base


def select_region(shell,kind,pose,dimensions,*,previous=None,root=ROOT,details=False,
                  reference=False,factors=FRESH,motion=None):
    """Read a point policy at the same predicted impact epoch as the main lead.

    reference=True is the offline integration oracle. Unlisted fits and
    uncommon non-uniform section damage use cached local policy cells.
    """
    if shell is None or shell.kind not in ('HE','CS') or kind not in LARGE:return None
    direction=pose.get('incoming_local_xz')
    if not direction:return None
    dx,dz=direction
    km=pose['range_km']
    if not (isfinite(dx) and isfinite(dz) and hypot(dx,dz)>0. and .25<=km<=len(shell.fall)):
        return None
    target=dimensions.parameter_id
    keys=hull_keys(root,target,'AirCarrier' if kind=='AircraftCarrier' else kind)
    if not keys:return None
    bearing=degrees(atan2(-dx,-dz))%360.
    rx,ry,down=shell.pattern(km)
    if down>FALL[-1]:return None
    from .aim_policies import lookup
    from .plate_views import witnesses
    wide_weight=spread_weight(pose,shell.sigma,ry,down)
    allowed=set(POINTS)
    if pose['aspect_degrees']<50.:
        allowed.difference_update(('stern','aft_mix') if pose['exposed_end']=='bow' else ('bow','forward_mix'))
    prev=POINTS.index(previous) if previous in POINTS and previous in allowed else None
    def read(shot):
        return None if reference else lookup(root,dimensions,shot,bearing,km,prev,factors,wide_weight=wide_weight)
    def areas(shot,result,wide=False,*,central=False):
        values=result[2 if wide else 1] if result else None
        if values is None:
            values=_direct(root,keys,dimensions,shot,bearing,km,factors,wide)
        if not wide and not central and wide_weight:
            guard=result[2] if result else None
            if guard is None:guard=_direct(root,keys,dimensions,shot,bearing,km,factors,True)
            values=values+(guard-values)*wide_weight
        return {p:float(v)for p,v in zip(POINTS,values) if p in allowed}
    mode=None
    panels=()
    eligible=()
    ends={}
    scores={}
    result=read(shell)
    try:
        if shell.kind=='CS' or factors[STRUCTURE]<=.5:
            panels=tuple(witnesses(root,k,bearing,down) for k in keys)
            if not all(panels) and shell.kind=='CS':return None
            ends=_direct_ends(root,keys,dimensions,shell,pose,bearing,panels,factors,motion,down)
        if shell.kind=='HE':
            eligible=allowed-{'bow','stern'}
            direct={k for k,v in ends.items() if v>=MIN_END_CONFIDENCE}
            known=POINTS[result[0]] if result and result[0] is not None else None
            if known in eligible and not direct:
                pick=known
                if details:scores=areas(shell,result)
            else:
                scores=areas(shell,result)
                pick=_best(scores,eligible|direct,previous)
                if pick is None:return None
        else:
            from .fixed_ammo import sap_pair
            scores=areas(shell,result)
            pair=sap_pair(shell.ship,root)
            mode=mode_for_parts(shell,pair,panels,pose,down)
            if mode:
                base=pair[int(shell.alternate)]
                opposite=pair[int(not shell.alternate)]
                other=replace(opposite,range_km=shell.range_km,spread=opposite.spread*shell.spread/base.spread)
                fallback=read(other)
                opposite_scores=areas(other,fallback)
                primary_wide,other_wide=areas(shell,result,True),areas(other,fallback,True)
                nw,bw=(other_wide,primary_wide) if shell.alternate else (primary_wide,other_wide)
                opposite_ends=_direct_ends(root,keys,dimensions,other,pose,bearing,panels,factors,motion,down)
                normal,boosted=((opposite_scores,scores) if shell.alternate else (scores,opposite_scores))
                ne,be=((opposite_ends,ends) if shell.alternate else (ends,opposite_ends))
                eligible=mode['alternate_parts' if shell.alternate else 'normal_parts']
                if wide_weight:
                    centre=areas(shell,result,central=True)
                    second=areas(other,fallback,central=True)
                    nc,bc=(second,centre) if shell.alternate else (centre,second)
                else:
                    nc,bc=normal,boosted
                pick=_dual_choice(mode,pair,shell,normal,boosted,nw,bw,nc,bc,ne,be,previous)
            else:
                eligible=_usable(shell,panels,pose,down)
                pick=_best(scores,_points(eligible,ends),previous) or 'superstructure'
    except (ValueError,KeyError,TypeError,IndexError,OSError,zstd.ZstdError):
        return None
    out=dict(method='fixed_penetration_area',target_kind=kind,target_parameter_id=target,
             impact_pose=pose,selected_part=pick,anchor_m=_body_point(dimensions,bearing,pick,root),
             candidate_groups=[(pick,)],shell_key=shell.identity,alternate=shell.alternate,
             penetration_mm=shell.penetration_mm,armor_angle_checked=shell.kind=='CS',
             source='compiled_hull_policy' if result is not None else 'cached_plate_cells',
             coarse_dimensions_only=False,expected_damage_modelled=False,
             weapon_release_authorized=False)
    if factors!=FRESH:out['section_factors']=factors
    if scores:out['weighted_area']=round(scores[pick],6)
    if ends:out['direct_end_support']={p:round(v,4) for p,v in ends.items()}
    if shell.kind=='CS':
        out.update(flat_deck_incidence_deg=round(90.-down,3),
                   flat_deck_ricochet=round(1.-plate_value(shell,shell.penetration_mm,90.-down),4),
                   available_parts=eligible,mode_choice=mode)
    if details:
        out.update(scores=scores,horizontal_m=rx,vertical_m=ry,fall_deg=down,
                   bearing_deg=bearing,variants=len(keys),panels=panels,wide_weight=wide_weight)
    return out
