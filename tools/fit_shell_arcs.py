"""Rebuild the virtual map clearance lookup from WoWS replay observations.

Use the existing community model unchanged. Compare gunDir at the origin and
hitDir at the other endpoint separately. pitch is not an origin observation.
Validate timing on maps excluded from the UI clock regression.
"""
import argparse
import gzip
import json
import math
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
NATIVE_M = 30.


def fly(elevations, h0, g, drag, v0, mass, caliber, cd, dt=.02, fractions=None, ranges=None, *, impact=False):
    """Vectorised RK4. Returns landing ranges, or with fractions/ranges the heights at those fractions."""
    k = .5 * cd * drag * math.pi * (caliber / 2) ** 2 / mass
    th = np.radians(np.asarray(elevations, float))
    x = np.zeros_like(th); y = np.full_like(th, h0); vx = v0 * np.cos(th); vy = v0 * np.sin(th)
    land = np.full(th.shape, np.nan)
    land_s = np.full(th.shape, np.nan)
    if impact:
        exit_x = np.full_like(land_s, np.nan)
        exit_y = np.full_like(land_s, np.nan)
    track = [] if fractions is not None else None

    def rho(y):
        T = 288.15 - .0065 * np.maximum(y, 0)
        return 101325 * (T / 288.15) ** (9.8 * .0289644 / 8.31447 / .0065) * .0289644 / 8.31447 / T

    def der(y, vx, vy):
        dr = k * rho(y) * np.hypot(vx, vy)
        return vx, vy, -dr * vx, -g - dr * vy

    for step in range(int(90 / dt)):
        if track is not None:
            track.append((x.copy(), y.copy()))
        a = der(y, vx, vy)
        b = der(y + dt * a[1] / 2, vx + dt * a[2] / 2, vy + dt * a[3] / 2)
        c = der(y + dt * b[1] / 2, vx + dt * b[2] / 2, vy + dt * b[3] / 2)
        d = der(y + dt * c[1], vx + dt * c[2], vy + dt * c[3])
        nx = x + dt * (a[0] + 2 * b[0] + 2 * c[0] + d[0]) / 6
        ny = y + dt * (a[1] + 2 * b[1] + 2 * c[1] + d[1]) / 6
        nvx = vx + dt * (a[2] + 2 * b[2] + 2 * c[2] + d[2]) / 6
        nvy = vy + dt * (a[3] + 2 * b[3] + 2 * c[3] + d[3]) / 6
        hit = np.isnan(land) & (ny < 0) & (vy < 0)
        f = np.where(hit, y / np.maximum(y - ny, 1e-9), 0)
        land = np.where(hit, x + (nx - x) * f, land)
        land_s = np.where(hit, (step + f) * dt, land_s)
        if impact:
            exit_x = np.where(hit, vx+(nvx-vx)*f, exit_x)
            exit_y = np.where(hit, vy+(nvy-vy)*f, exit_y)
        x, y, vx, vy = nx, ny, nvx, nvy
        if not np.isnan(land).any():
            break
    if impact:
        return land,land_s,np.hypot(exit_x,exit_y),np.degrees(np.arctan2(-exit_y,exit_x))
    if track is None:
        return (land, land_s) if fractions is False else land
    xs = np.array([t[0] for t in track]); ys = np.array([t[1] for t in track])
    heights = np.empty((len(th), len(fractions)))
    for i in range(len(th)):
        heights[i] = np.interp(np.asarray(fractions) * land[i], xs[:, i], ys[:, i])
    return land, heights, land_s


def observations(folder):
    for p in sorted(folder.glob('asymmetric-battle-*/director-frames.jsonl')):
        log=p.with_name('director-training.jsonl')
        if not log.exists():
            continue
        with log.open('rb') as f:
            proof=next((json.loads(l)['calibration'] for l in f if b'"map_projection_calibration_verified"' in l),None)
        if not proof or not proof.get('verified') or proof.get('build')!='13699633':
            continue
        with p.open('rb') as f:
            for line in f:
                a=json.loads(line)
                try:
                    fc=a['own_ship']['fire_control']
                    hoop,ammo=fc['hoop'],fc['ammo_parameters']['main']
                    if ammo['id']!=4171219760:
                        continue
                    def xyz(o):
                        return [float(o[k]) for k in 'xyz']
                    co=a['components']['global']
                    aa,cam=co['aimAssist'][0]['data'],co['camera'][0]['data']
                    yield dict(trial=p.parent.name, frame=a['sequence'],space=proof['map_name'].split('/')[-1],
                               gun=xyz(hoop['gunPos']),hit=xyz(hoop['hitPos']),pitch=hoop['pitch'],
                               gunDir=xyz(hoop['gunDir']),hitDir=xyz(hoop['hitDir']),ammo=ammo,
                               km=aa.get('distance'),time=aa.get('collisionTime'),
                               scope=cam.get('isBinocular') and not cam.get('isAnimating'),ready=hoop.get('isReady'))
                except (TypeError, ValueError, KeyError, IndexError):
                    continue


def fit_flight(pairs):
    if len(pairs)<30:
        raise ValueError('insufficient game clock observations')
    P = np.array(sorted(pairs))
    keep = np.ones(len(P), bool)
    for _ in range(2):
        A = np.stack([P[keep, 0], P[keep, 0] ** 2], 1)
        (a, b), *_ = np.linalg.lstsq(A, P[keep, 1], rcond=None)
        rel = (a * P[:, 0] + b * P[:, 0] ** 2) / P[:, 1] - 1
        keep = np.abs(rel) <= .15
    return {'a': float(a), 'b': float(b), 'pairs': int(len(P)), 'kept': int(keep.sum()),
            'median_abs_rel_error': float(np.median(np.abs(rel[keep]))),
            'q90_abs_rel_error': float(np.quantile(np.abs(rel[keep]), .9)),
            'source': 'archived aimAssist.collisionTime vs aimAssist.distance'}


def near_display_curve(rows, distances, fractions, height, angles, curves):
    """Interpolate the game's drawn curve from wide-view UI endpoint tangents.

    Keep every trial containing a near scope observation out of this lookup.
    A repeated distance bin (including the default camera) has only one vote.
    This is a graphics approximation, not a measurement of intermediate heights.
    """
    validation = {trial for trial, scope, km, *_ in rows if scope and km < 6}
    training = [(km, start, end) for trial, scope, km, start, end in rows
                if not scope and trial not in validation and km < 7]
    if not training:
        raise ValueError('independent wide-view game observations required')
    samples = np.array(training)
    bins = np.round(samples[:, 0], 2)
    x, start, end = np.array([np.median(samples[bins==key],axis=0) for key in np.unique(bins)]).T
    if x[0] > 1.1 or x[-1] < 6 or np.diff(x).max() > .6 or not np.all(np.diff(start)>0):
        raise ValueError('insufficient or ambiguous wide-view UI curve coverage')
    near = distances < 6
    q = distances[near]
    a = np.interp(q, x, start)
    b = np.interp(q, x, end)
    # Cubic Hermite interpolation in the game's normalized map view. Blend
    # back into the existing table over 5-6 km so the boundary has no jump.
    u = fractions[None, :]
    v = 1-u
    pixels = (height*(1+2*u)*v**2 + q[:,None]*1000*u*v *
              (np.tan(np.radians(a))[:,None]*v + np.tan(np.radians(b))[:,None]*u))
    w = np.clip(6-q, 0, 1)
    curves[near] += w[:,None]*(pixels-curves[near])
    angles[near] += w*(a-angles[near])
    if not np.all(np.diff(angles)>0) or np.min(curves)<-.001:
        raise ValueError('invalid near-display table')
    return dict(wide_frames=len(samples), distinct_bins=len(x), excluded_trials=len(validation),
                training_trials=len({trial for trial,scope,km,*_ in rows
                                     if not scope and trial not in validation and km<7}),
                first_km=float(x[0]), last_km=float(x[-1]), max_gap_km=float(np.diff(x).max()))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('dataset', type=Path)
    parser.add_argument('--extract', action='store_true')
    parser.add_argument('--out', type=Path,default=ROOT/'assets/ballistics/13699633/main-ap-arcs.json')
    args = parser.parse_args()
    if args.extract:
        with gzip.open(args.dataset,'wt',encoding='utf8') as out:
            for row in observations(ROOT/'evidence/telemetry/trials'):
                print(json.dumps(row,separators=(',',':')), file=out)
    ammo = None
    points = []
    display = []
    holdout = {'38_CANADA','54_FAROE','20_NE_TWO_BROTHERS','51_GREECE','18_NE_ICE_ISLANDS'}
    with gzip.open(args.dataset,'rt',encoding='utf8') as f:
        for line in f:
            r=json.loads(line)
            if not r['ready'] or not r['time'] or not r['km']:
                continue
            a=r['ammo']
            if a['id']!=4171219760:
                continue
            key=tuple(a[k] for k in ('id','bulletSpeed','bulletMass','bulletDiametr','bulletAirDrag'))
            if ammo is None:
                ammo=key
            if key!=ammo:
                raise ValueError('mixed game profiles')
            gx,gy,gz=r['gun']
            hx,hy,hz=r['hit']
            d=math.hypot(hx-gx,hz-gz)*NATIVE_M/1000
            if abs(hy)>=.02 or abs(d-r['km'])>.1 or not 1<d<=20:
                continue
            def angle(v):
                return math.degrees(math.atan2(v[1],math.hypot(v[0],v[2])))
            display.append((r['trial'],r['scope'],d,angle(r['gunDir']),-angle(r['hitDir'])))
            if not r['scope']:
                continue
            points.append([d,gy*NATIVE_M,angle(r['gunDir']),-angle(r['hitDir']),
                           math.degrees(r['pitch']),r['km'],r['time'],r['space'] in holdout])
    if not points:
        raise ValueError('water observations with both endpoint directions required')
    ship=json.loads((ROOT/'assets/parameters/13699633/PGSB210_Schlieffen.json').read_bytes())
    fields=('bulletSpeed','bulletMass','bulletDiametr','bulletAirDrag')
    matches={a['ammoType']:a['id'] for a in ship['ammunition'].values()
             if tuple(a.get(k) for k in fields)==ammo[1:]}
    if str(ship['build'])!='13699633' or matches.get('AP')!=ammo[0]:
        raise ValueError('game archive and local profile disagree')
    d,h,origin,end,pitch,km,seconds,test=np.array(points).T
    test=test.astype(bool)
    flight_fit=fit_flight(set(zip(km[~test],seconds[~test])))
    _,v0,mass,caliber,cd=ammo
    h0=float(np.median(h[~test]))
    g,drag=9.8,1.
    # Reproduce the interrupted generator only in the comparison report.
    old=fly(pitch,h0,10.1,1.7,v0,mass,caliber,cd)
    land=fly(origin,h0,g,drag,v0,mass,caliber,cd)
    def stats(x):
        return dict(n=len(x),median=float(np.median(x)),p90=float(np.quantile(x,.9))) if len(x) else None
    clock=flight_fit['a']*km+flight_fit['b']*km**2
    report=dict(holdout_maps=sorted(holdout),matching_game_profiles=matches,observed_ammo_id=ammo[0],
                pitch_minus_end_deg=stats(abs(pitch-end)),
                pitch_minus_origin_deg=stats(abs(pitch-origin)),by_range={})
    for name,mask in [('all',d>3),('holdout',test&(d>3)),('1-3',d<=3),('3-5',(d>3)&(d<=5)),('5-20',d>5)]:
        report['by_range'][name]=dict(previous=stats(abs(old[mask]/(1000*d[mask])-1)),
            community=stats(abs(land[mask]/(1000*d[mask])-1)),clock_abs_seconds=stats(abs(clock[mask]-seconds[mask])))
    report['height_verified']=False
    rel=land[d>3]/(d[d>3]*1000)-1
    fractions = np.linspace(0, 1, 51)
    # elevations that land on the table ranges
    probe = np.arange(-2, 20, .02)
    probe_land = fly(probe, h0, g, drag, v0, mass, caliber, cd)
    targets_km = np.r_[np.arange(20,120)/20, np.arange(6,23.01,.25)]
    elev = np.interp(targets_km * 1000, probe_land, probe)
    land_t, heights, _ = fly(elev, h0, g, drag, v0, mass, caliber, cd, fractions=fractions)
    if not np.all(np.abs(land_t-targets_km*1000)<1.):
        raise ValueError('table range clamped or incorrect')
    heights[:, -1] = 0.
    report['near_display']=near_display_curve(display, targets_km, fractions, h0, elev, heights)
    # Invert only the stored rounded angles for the endpoint consistency audit.
    # No distance or UI-time input from validation records enters the lookup.
    recovered = np.interp(origin, np.round(elev,4), targets_km)
    for key,mask in [('1-3',d<=3),('3-5',(d>3)&(d<=5)),('5-6',(d>5)&(d<6)),('6-20',d>=6)]:
        report['by_range'].setdefault(key,{})['display_lookup']=stats(abs(recovered[mask]/d[mask]-1))
    (ROOT/'output/wp-reports/wp15-curve-audit.json').write_text(json.dumps(report,indent=2))
    flight = flight_fit['a'] * targets_km + flight_fit['b'] * targets_km ** 2
    out = {'schema': 1, 'build': '13699633', 'ammo_id': ammo[0], 'shell': {'speed_m_s': v0, 'mass_kg': mass,
           'caliber_m': caliber, 'air_drag': cd}, 'gun_height_m': h0,
           'fit': {'gravity_m_s2': g, 'drag_multiplier': drag, 'pairs': int(len(rel)),
                   'range_km': [float(d[d>3].min()), float(d.max())],
                   'median_abs_rel_range_error': float(np.median(np.abs(rel))),
                   'q90_abs_rel_range_error': float(np.quantile(np.abs(rel), .9)),
                   'source': 'community default, audited against WoWS gunDir and water endpoint >3 km'},
           'flight_fit': flight_fit, 'near_display':report['near_display'],
           'rangesKm': [round(float(v), 3) for v in targets_km], 'fractions': [round(float(v), 3) for v in fractions],
           'elevationDeg': [round(float(v), 4) for v in elev],
           'flightSeconds': [round(float(v), 3) for v in flight],
           'heightsM': [[round(float(v), 2) for v in row] for row in heights]}
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(json.dumps(out, separators=(',', ':')), encoding='utf8')
    print(json.dumps(out['fit'], indent=1), json.dumps(flight_fit), 'gun height', round(h0, 1))
    for km in (5, 10, 15, 20):
        i = int(np.argmin(np.abs(targets_km - km)))
        print(f'{km} km: flight {flight[i]:.1f} s, elevation {elev[i]:.2f} deg, apex {heights[i].max():.0f} m at {fractions[int(np.argmax(heights[i]))]*km:.1f} km')


if __name__ == '__main__':
    main()
