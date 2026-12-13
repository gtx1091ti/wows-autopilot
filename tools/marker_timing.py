"""Estimate the time of the displayed own-ship marker from past measured positions."""
from math import hypot,isfinite


def marker_age(samples,marker,max_lag=1.,max_error=.003):
    """Return age in seconds, or None if the marker does not match recent motion.

    Samples are (game_time, (east_km, north_km)), oldest first. No extrapolation,
    speed assumption, game clock lookahead, or inferred direction on a stopped ship.
    """
    if len(samples)<2:return None
    now=samples[-1][0]
    best=None
    for (t0,a),(t1,b) in zip(samples,samples[1:]):
        dt=t1-t0
        if not 0<dt<=1:return None
        if now-t1>max_lag:continue
        dx=b[0]-a[0];dn=b[1]-a[1]
        dist=hypot(dx,dn)
        if dist<.01*dt:continue
        ratio=((marker[0]-a[0])*dx+(marker[1]-a[1])*dn)/(dist*dist)
        if not 0<=ratio<=1:continue
        error=hypot(a[0]+dx*ratio-marker[0],a[1]+dn*ratio-marker[1])
        age=now-(t0+dt*ratio)
        if not (isfinite(error) and error<=max_error and 0<=age<=max_lag):continue
        if best is None or (error,age)<best:best=(error,age)
    return best[1] if best else None


def align_heading(samples,marker,heading,yaw):
    age=marker_age(samples,marker)
    if age is None or not isfinite(yaw) or abs(yaw)>10:return heading,None
    return (heading+age*yaw)%360,age

