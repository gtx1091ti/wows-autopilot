"""WP3 offline stress comparison. Known analytic position/speed; no game input."""
from pathlib import Path
import numpy as np,json
ROOT=Path(__file__).resolve().parents[1]
K=.0026854
def speed(t):return 17+6*np.sin(t/12)
def position(t):return K*(17*t+72*(1-np.cos(t/12)))
def run(window,jitter,gap,quantum):
    rng=np.random.default_rng(37021)
    t=np.arange(0,120,.5)
    if jitter:t[1:]+=rng.uniform(-.08,.08,len(t)-1)
    if gap:t=t[(t<48)|(t>=50.5)]
    pos=position(t)
    if quantum:pos=np.round(pos/quantum)*quantum
    ref=speed(t);hud=ref.copy();hud[::11]+=7.
    history=[];pred=[];previous=None;fallback=0
    for i,clock in enumerate(t):
        if history and clock-t[history[-1]]>1:history=[]
        history=(history+[i])[-window:]
        if len(history)==1:
            # At initial attach report warm-up; at gaps keep previous causal speed.
            estimate=previous;fallback+=1
        elif window==2 or len(history)<3:
            a,b=history[0],history[-1];estimate=(pos[b]-pos[a])/(t[b]-t[a])/K
        else:
            dt=t[history]-clock
            estimate=np.polynomial.polynomial.polyfit(dt,pos[history]-pos[i],2)[1]/K
        pred.append(np.nan if estimate is None else estimate);previous=estimate
    e=np.asarray(pred)-ref;e=e[np.isfinite(e)]
    return dict(samples=len(e),warmup_or_gap=fallback,rmse_kn=float(np.mean(e*e)**.5),max_abs_error_kn=float(np.abs(e).max()),variance_kn2=float(np.var(e)),
                above_one_knot=int((np.abs(e)>1).sum()),injected_hud_spikes=int((hud!=ref).sum()))
if __name__=='__main__':
    out={}
    for name,jitter,gap,q in [('timestamps',True,False,0),('gap_2s_plus',False,True,0),('quantized_1m',False,False,.001),('combined',True,True,.001)]:
        out[name]={str(n):run(n,jitter,gap,q) for n in (2,3,5)}
    (ROOT/'output/wp-reports/WP3-synthetic-speed.json').write_text(json.dumps(dict(note='Synthetic 17+6 sin(t/12) kn; sample-time jitter +/-80 ms, gap >2 s, positions rounded to 1 m, HUD spikes +7 kn every 11th frame. Candidate uses positions only, carries prior through first gap sample. This is not the production observer.',cases=out),indent=2))
    for k,v in out.items():print(k,{n:round(r['max_abs_error_kn'],4) for n,r in v.items()})
