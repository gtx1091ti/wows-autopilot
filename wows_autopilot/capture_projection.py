"""Camera evidence for target acquisition. No input or lock authorization."""
from math import isfinite

from .projection_geometry import project_native_point
from .world_state import component_rows


def body_projection(reply, measurement, decision, now):
    """Rebase the hull on the target observed in the calibration callback.

    The map centre can be older than this camera pose. Only reuse its hull
    offsets; all points share the callback's measured centre and camera.
    """
    if measurement is None or decision is None:
        return None
    points=decision['points']
    origin=points['body']
    center=measurement['position_native']
    if measurement['target_ui_id']!=decision['target_id']:
        raise ValueError('body projection identity mismatch')
    projected=[]
    for name,point in points.items():
        xyz=(center[0]+(point[0]-origin[0]),center[1]+point[1],center[2]+(point[2]-origin[2]))
        pixel=project_native_point(measurement,xyz,now,max_age=.25,allow_behind=True)
        if pixel is None:
            screen={'behindCamera':True}
        else:
            x,y=pixel
            screen={'behindCamera':False,'position':{'x':x,'y':y}}
        projected.append({'name':name,'screen':screen})
    return dict(reply,projection={**reply['projection'],'points':projected})


def view_sample(frame,reply,camera,stage):
    """Never interpret a callback in a different lens or viewport."""
    ref=reply['projection'].get('target_reference') or {}
    fast=reply.get('own_weapon') or {}
    sources=(([ref['camera']] if ref.get('camera') else [],[ref['stage']] if ref.get('stage') else []),
             (component_rows(fast,'camera'),component_rows(fast,'stage')))
    for cameras,stages in sources:
        if len(cameras)>1 or len(stages)>1:return None
        if cameras:
            c=cameras[0]
            if (c.get('isAnimating') is not False or c.get('isBinocular') is not camera.get('isBinocular')
                    or c.get('isTactical') or c.get('observing')):return None
        if stages and any(stages[0].get(k)!=stage.get(k) for k in ('width','height','scale')
                          if k in stages[0] and k in stage):return None
    assists=component_rows(fast,'aimAssist') or component_rows(frame,'aimAssist')
    distance=(ref.get('distance') or {}).get('distanceToShip')
    return dict(cursor_range=assists[0].get('distance') if len(assists)==1 else None,
                target_range=distance)


def screen_xy(screen):
    p=screen.get('position') or {}
    if screen.get('behindCamera') is not False or screen.get('extended') is True:return None
    if not all(type(p.get(k)) in (int,float) and isfinite(p[k]) for k in ('x','y')):return None
    return p['x'],p['y']


def hull_view(points,width,height):
    """Use the projected hull axes, including a line spanning both edges.

    A failed projection means unknown. Only a complete set of hull samples
    on one side of the viewport is positive evidence to leave that view.
    """
    names=('body','bow','stern','superstructure','waterline_belt')
    screens={p['name']:p.get('screen') or {} for p in points if p.get('name') in names}
    xy={k:screen_xy(s) for k,s in screens.items()}
    def inside(p):
        return p is not None and 0<=p[0]<=width and 0<=p[1]<=height
    if inside(xy.get('body')):return 'visible',xy['body']
    # Clip the two segments against the viewport. Both endpoints may be
    # outside even when the visible part crosses the reticle.
    for a,b in (('bow','stern'),('superstructure','waterline_belt')):
        if xy.get(a) is None or xy.get(b) is None:continue
        start,end=xy[a],xy[b]
        lo,hi=0.,1.
        for u,v,maximum in zip(start,end,(width,height)):
            if u==v:
                if not 0<=u<=maximum:hi=-1.
            else:
                first,last=sorted((-u/(v-u),(maximum-u)/(v-u)))
                lo,hi=max(lo,first),min(hi,last)
        if lo<=hi:
            return 'partial',tuple(u+(v-u)*(lo+hi)*.5 for u,v in zip(start,end))
    visible=[p for p in xy.values() if inside(p)]
    if visible:return 'partial',min(visible,key=lambda p:abs(p[0]-width/2)+abs(p[1]-height/2))
    if len(screens)!=len(names):return 'unknown',None
    if all(s.get('behindCamera') is True for s in screens.values()):return 'behind',None
    if any(p is None for p in xy.values()):return 'unknown',None
    for i,limit in enumerate((width,height)):
        if all(p[i]<0 for p in xy.values()) or all(p[i]>limit for p in xy.values()):
            return ('horizontal','vertical')[i],xy['body']
    return 'unknown',None
