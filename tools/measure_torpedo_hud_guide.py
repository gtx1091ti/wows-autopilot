"""Measure the grey torpedo guide in 1080p training HUD images, in pixel coordinates."""
from pathlib import Path
import numpy as np
from PIL import Image


def measure_guide(image):
    if image.size != (1920, 1080):
        return None
    rgb = np.asarray(image.convert('RGB'))
    rows = []
    for y in range(470, 681, 10):
        stripe = np.median(rgb[y-2:y+3], axis=0)
        light = stripe.mean(axis=1)
        neutral = (stripe.max(axis=1)-stripe.min(axis=1)<12) & (light>48)
        indices = np.flatnonzero(neutral[160:1760])+160
        runs = np.split(indices, np.flatnonzero(np.diff(indices)>2)+1)
        candidates = []
        for run in runs:
            if not 14 <= len(run) <= 260:
                continue
            left,right = int(run[0]),int(run[-1])
            inside = np.median(light[run])
            outside = max(np.median(light[left-12:left-4]),np.median(light[right+4:right+12]))
            if inside-outside>=12:
                candidates.append((left,right))
        if len(candidates)==1:
            rows.append((y,*candidates[0]))
    return _fit_edges(rows)


def _fit_edges(rows):
    if len(rows)<9:
        return None
    samples=np.asarray(rows,dtype=float)
    # Fit both sides together. Ridges fragmented by HUD text drop out as outliers.
    best=[]
    for i,a in enumerate(samples):
        for b in samples[i+1:]:
            if b[0]-a[0]<60:
                continue
            slope=(b[1:]-a[1:])/(b[0]-a[0])
            errors=np.max(np.abs(samples[:,1:]-(a[1:]+(samples[:,:1]-a[0])*slope)),axis=1)
            accepted=samples[errors<=4]
            if len(accepted)>len(best):
                best=accepted
    if len(best)<9 or np.ptp(best[:,0])<100:
        return None
    slopes, intercepts=np.polyfit(best[:,0],best[:,1:],1)
    if slopes[1]>=slopes[0] or min(np.diff(best[:,1:],axis=1)[:,0])<=0:
        return None
    reference_y=575
    left,right=slopes*reference_y+intercepts
    return dict(reference_y_px=reference_y,centre_x_px=float((left+right)/2),
                width_px=float(right-left),centre_dx_dy=float(np.mean(slopes)),
                supporting_rows=len(best),sampled_span_px=int(np.ptp(best[:,0])))


def measure_selected_fan(image):
    """Find the narrow coloured fan around the 1080p game reticle."""
    if image.size != (1920, 1080):
        return None
    data=np.asarray(image.convert('RGB'))
    fits=[]
    for colour in ('orange','green'):
        rows=[]
        # Near the horizon, the upper half of the sample can be sky. Include
        # water below the horizon but stay above the ship/telegraph overlay.
        for y in range(470,761,10):
            stripe=np.median(data[y-2:y+3,780:1140],axis=0)
            red,green,blue=stripe.T
            chroma=red-blue if colour=='orange' else green-red
            mask=(chroma>19)&(red-green>6) if colour=='orange' else (chroma>23)&(green-blue>-12)
            hits=np.flatnonzero(mask)
            runs=np.split(hits,np.flatnonzero(np.diff(hits)>3)+1)
            candidates=[]
            for run in runs:
                if not 14<=len(run)<=170:
                    continue
                left,right=run[0],run[-1]
                if left<10 or right>=len(chroma)-10 or not left<=180<=right:
                    continue
                outside=max(np.median(chroma[left-9:left-3]),np.median(chroma[right+3:right+9]))
                if np.median(chroma[run])-outside>=12:
                    candidates.append((780+left,780+right))
            if len(candidates)==1:
                rows.append((y,*candidates[0]))
        fit=_fit_edges(rows)
        if fit:
            fits.append(dict(fit,colour=colour))
    return fits[0] if len(fits)==1 else None


def overlapping_line(image, fan):
    """Measure a thin neutral highlight within a green fan for replay inspection."""
    if not fan or fan['colour']!='green':
        return None
    rgb=np.asarray(image.convert('RGB'))
    points=[]
    for y in range(610,741,5):
        stripe=np.median(rgb[y-1:y+2],axis=0)
        middle=round(fan['centre_x_px']+(y-fan['reference_y_px'])*fan['centre_dx_dy'])
        xs=np.arange(middle-40,middle+41)
        prominence=np.minimum(stripe[xs]-stripe[xs-4],stripe[xs]-stripe[xs+4])
        bright=xs[(prominence.min(axis=1)>12)&(np.ptp(prominence,axis=1)<20)]
        if 0<len(bright)<=3 and bright[-1]-bright[0]<=2:
            points.append((y,bright.mean()))
    if len(points)<15 or points[-1][0]-points[0][0]<90:
        return None
    ys,xs=np.asarray(points).T
    slope,offset=np.polyfit(ys,xs,1)
    if np.max(abs(xs-(ys*slope+offset)))>1.5:
        return None
    y=fan['reference_y_px']
    return dict(reference_y_px=y,centre_x_px=float(slope*y+offset),supporting_rows=len(points))


def measure_alignment(image):
    guide=measure_guide(image)
    fan=measure_selected_fan(image)
    delta=guide['centre_x_px']-fan['centre_x_px'] if guide and fan else None
    line=overlapping_line(image,fan) if guide is None else None
    return dict(guide=guide,fan=fan,guide_minus_fan_px=delta,overlapping_line=line,
                line_minus_fan_px=line['centre_x_px']-fan['centre_x_px'] if line else None)


if __name__=='__main__':
    import argparse,json
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('images',type=Path,nargs='+')
    args=parser.parse_args()
    for p in args.images:
        with Image.open(p) as image:
            print(json.dumps({'image':str(p),**measure_alignment(image)}))
