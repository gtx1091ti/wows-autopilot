"""Passive comparison of projected UI landmarks. No input or calibration updates."""
from math import isfinite
from collections import deque

import numpy as np

from .projection_geometry import calibrate_camera
from .viewport_contract import ClientRect, projection_stage_matches


def _check(points, size, origin, angle, wide):
    # Translation only. Stretching landmarks to fill the candidate would
    # erase the very distinction the independent validation points test.
    translated=[]
    for point in points:
        screen=point['screen']
        xy=screen['position']
        translated.append(dict(point,screen=dict(screen,position={
            'x':xy['x']-origin[0],'y':xy['y']-origin[1]})))
    try:
        pose=calibrate_camera(translated,dict(width=size[0],height=size[1]),angle,wide=wide)
    except ValueError as exc:
        return dict(consistent=False,reason=str(exc)[:100])
    return dict(consistent=True,basis=pose['fov_basis'],focal_ui=float(pose['focal']),
                max_error_ui=float(pose['maximum_error_ui_pixels']))


def compare_views(projection, client_size, content_rect, *, mapping=None):
    """Compare two centered view hypotheses with a full-client HUD.

    A consistent fit only establishes geometric compatibility. Even a unique
    match does not authorize changing any live input coordinates.
    """
    if not isinstance(content_rect,ClientRect):
        raise ValueError('explicit content rectangle required')
    w,h=client_size
    if not all(type(i) is int and i>0 for i in (w,h)):
        raise ValueError('invalid client dimensions')
    left,top,right,bottom=content_rect.box
    if right>w or bottom>h or abs(w-right-left)>1 or abs(h-bottom-top)>1:
        raise ValueError('non-centered or invalid content rectangle')
    ref=projection['target_reference']
    stage=ref['stage']
    camera=ref['camera']
    if (ref.get('state')!='observed' or camera.get('isAnimating') is not False
            or type(camera.get('isBinocular')) is not bool
            or camera.get('observing') or camera.get('isTactical')):
        raise ValueError('unsettled view')
    sw,sh,k=stage['width'],stage['height'],stage['scale']
    if not all(type(i) in (int,float) and isfinite(i) and i>0 for i in (sw,sh,k)):
        raise ValueError('invalid stage')
    if abs(sw*k-w)>.01 or abs(sh*k-h)>.01:
        if not (mapping and mapping.get('logical_size_rounded') is True
                and mapping.get('state')=='verified_stage_client_mapping'
                and mapping.get('hud_rect_px')==(0,0,w,h)
                and projection_stage_matches(stage,mapping)):
            raise ValueError('comparison requires full-client HUD')
    angle=camera['frustumAngle']
    wide=not camera['isBinocular']
    points=projection['points']
    fits={'full':_check(points,(sw,sh),(0,0),angle,wide)}
    if (left,top,right,bottom)!=(0,0,w,h):
        kx,ky=w/sw,h/sh
        fits['content']=_check(points,(content_rect.width/kx,content_rect.height/ky),
                               (left/kx,top/ky),angle,wide)
    matched=[name for name,row in fits.items() if row['consistent']]
    return dict(state=matched[0] if len(matched)==1 else ('ambiguous' if matched else 'inconsistent'),
                fits=fits,mode='wide' if wide else 'scope',inputs_allowed=False)


class ViewportEvidence:
    """Review up to two viewports' worth of samples in memory. Log only summaries."""
    def __init__(self):
        self.pending=deque(maxlen=12)
        self.reset_viewport()

    def reset_viewport(self):
        self.seen={False:set(), True:set()}

    def observe(self,reply,mapping,*,defer=False):
        try:
            projection=reply['projection']
            ref=projection['target_reference']
            camera=ref['camera']
            mode=camera['isBinocular']
            frame=reply['source_frame']
            if (type(mode) is not bool or type(frame) is not int or ref.get('state')!='observed'
                    or camera.get('isAnimating') is not False or camera.get('observing')
                    or camera.get('isTactical') or len(self.seen[mode])>=3
                    or frame in self.seen[mode] or len(projection['points'])!=6):
                return None
            self.seen[mode].add(frame)
            w,h=mapping['client_width_px'],mapping['client_height_px']
            if defer:
                # Projection observations are immutable after publication. Do not
                # hold the callback packet or run a geometry fit on the UI thread.
                self.pending.append((dict(target_reference=ref,points=projection['points']),frame,w,h,mapping.copy()))
                return None
            return self._review(projection,frame,w,h,mapping)
        except (KeyError,IndexError,TypeError,ValueError):
            return None

    def drain(self):
        while self.pending:
            result=self._review(*self.pending.popleft())
            if result is not None:yield result

    @staticmethod
    def _review(projection,frame,w,h,mapping):
        try:
            cw,ch=min(w,round(h*16/9)),min(h,round(w*9/16))
            if max(w-cw,h-ch)<16:cw,ch=w,h
            candidate=ClientRect((w-cw)//2,(h-ch)//2,cw,ch)
            result=compare_views(projection,(w,h),candidate,mapping=mapping)
            ref=projection['target_reference']
            return dict(kind='viewport_projection_review',source_frame=frame,
                        reported_angle=ref['camera']['frustumAngle'],
                        logical_size=[ref['stage']['width'],ref['stage']['height']],
                        client_size=[w,h],hypothesis_16_9=candidate.box,**result)
        except (KeyError,IndexError,TypeError,ValueError,ArithmeticError,np.linalg.LinAlgError):
            # This cannot interrupt the normal projection consumer.
            return None
