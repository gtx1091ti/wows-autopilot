"""Compare propulsion spool timing at observed 2 -> 3 -> 4 telegraph transitions."""
import argparse
from bisect import bisect_left
from dataclasses import replace
import json
import math
from pathlib import Path
from statistics import median

from wp14_forecast_audit import load_series,predict
from wows_autopilot.motion_runtime import load_shared_motion
from wows_autopilot.motion_dynamics import ShipMotionModel


def audit(folder):
    identity=json.loads((folder/'director-training-summary.json').read_bytes())['motion_model_identity']
    snapshot=folder/'source-snapshot'
    base,bundle=load_shared_motion(snapshot,candidate_path=identity['candidate_path'])
    if bundle['identity']!=identity:raise ValueError('motion identity mismatch')
    stock=json.loads((snapshot/'output/live-motion-profile.json').read_bytes())['parameters']['propulsion']['spool_forward']
    return compare_series(folder.name,load_series(folder/'director-training.jsonl'),base,stock)


def compare_series(name,series,base,stock):
    prop=replace(base.parameters.propulsion,spool_forward=stock)
    alternative=ShipMotionModel(replace(base.parameters,propulsion=prop),base.kinematics)
    times=[r[0] for r in series]
    rows=[]
    for i,(t,initial,c) in enumerate(series):
        if i<2 or c.telegraph!=4 or series[i-1][2].telegraph!=3:continue
        k=i-1
        while k>0 and series[k][2].telegraph==3:k-=1
        if series[k][2].telegraph!=2 or t-times[k]>3 or any(b-a>1.2 for a,b in zip(times[k:i],times[k+1:i+1])):continue
        left=k
        while left and series[left-1][2].telegraph==2 and times[left]-times[left-1]<=1.2:left-=1
        span=times[k]-times[left]
        prior=series[max(left,bisect_left(times,times[k]-6)):k+1]
        speeds=[s.speed_knots for _,s,_ in prior]
        near_half=abs(median(speeds)-base.parameters.propulsion.max_forward/2)<=1
        undisturbed=not any(s.obstructed for _,s,_ in prior)
        if span>=5:
            regime='steady_half' if near_half and max(speeds)-min(speeds)<=1 and undisturbed else 'varying_half'
        elif left and times[left]-times[left-1]<=1.2:
            regime='brief_half'
        else:regime='history_incomplete'
        entry_history=dict(regime=regime,observed_half_seconds=span,half_speed_median_kn=median(speeds),
                           half_speed_span_kn=max(speeds)-min(speeds),rudder_changes=sum(
                               a[2].rudder!=b[2].rudder for a,b in zip(prior,prior[1:])))
        start=bisect_left(times,t-2.25)
        history=series[start:i+1]
        corrected_power=None
        if (t-times[start]>=1.5 and initial.speed_knots>prop.boost_limit_forward and
            not any(s.obstructed for _,s,_ in history) and
            all(tb-ta<=1.2 and abs(b.speed_knots-a.speed_knots)<=3.5*(tb-ta)
                for (ta,a,_),(tb,b,_) in zip(history,history[1:]))):
            historical,_=predict(base,series,start,t)
            correction=(initial.speed_knots-historical.speed_knots)/(t-times[start])
            corrected_power=min(prop.power_forward,max(-prop.power_reverse,initial.engine_power+correction))
        for horizon in (5,10):
            j=bisect_left(times,t+horizon-.26)
            if j>=len(times) or abs(times[j]-t-horizon)>.26:continue
            window=series[i:j+1]
            if any(s.obstructed or u.telegraph!=4 for _,s,u in window):continue
            if any(tb-ta>1.2 or abs(b.speed_knots-a.speed_knots)>3.5*(tb-ta) for (ta,a,_),(tb,b,_) in zip(window,window[1:])):continue
            actual=series[j][1];errors={}
            for label,model in [('recorded_model',base),('equipment_spool',alternative)]:
                pred,_=predict(model,series,i,times[j])
                errors[label]=dict(speed_bias_kn=pred.speed_knots-actual.speed_knots,
                    position_error_m=1000*math.hypot(pred.x-actual.x,pred.north-actual.north))
                if corrected_power is not None:
                    anchored=[(t,replace(initial,engine_power=corrected_power),c),*series[i+1:j+1]]
                    pred,_=predict(model,anchored,0,times[j])
                    errors[label+'_power_adjusted']=dict(speed_bias_kn=pred.speed_knots-actual.speed_knots,
                        position_error_m=1000*math.hypot(pred.x-actual.x,pred.north-actual.north))
            rows.append(dict(start=t,horizon=horizon,initial_kn=initial.speed_knots,actual_kn=actual.speed_knots,
                             initial_power=initial.engine_power,corrected_power=corrected_power,entry_history=entry_history,
                             rudder_changed=len({u.rudder for _,_,u in window})>1,errors=errors))
    return dict(capture=name,spool_model_s=base.parameters.propulsion.spool_forward,spool_equipment_s=stock,rows=rows)


if __name__=='__main__':
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('folders',nargs='+',type=Path);ap.add_argument('--output',type=Path,required=True)
    args=ap.parse_args();rounds=[audit(d) for d in args.folders];summary={}
    for horizon in (5,10):
        a=[r for d in rounds for r in d['rows'] if r['horizon']==horizon]
        summary[horizon]=dict(n=len(a),captures=sum(any(r['horizon']==horizon for r in d['rows']) for d in rounds))
        for label in ('recorded_model','equipment_spool'):
            v=[r['errors'][label]['speed_bias_kn'] for r in a]
            if v:summary[horizon][label]=dict(under=sum(x<0 for x in v),bias_median_kn=median(v),
                abs_median_kn=median(map(abs,v)),position_median_m=median(r['errors'][label]['position_error_m'] for r in a))
        matched=[r for r in a if r['corrected_power'] is not None]
        summary[horizon]['power_comparison']={label:dict(n=len(matched),
            abs_median_kn=median(abs(r['errors'][label]['speed_bias_kn']) for r in matched),
            position_median_m=median(r['errors'][label]['position_error_m'] for r in matched),
            position_improved_vs_original=sum(r['errors'][label]['position_error_m']<r['errors']['recorded_model']['position_error_m'] for r in matched))
            for label in ('recorded_model','equipment_spool','recorded_model_power_adjusted','equipment_spool_power_adjusted') if matched}
    args.output.write_text(json.dumps(dict(rounds=rounds,summary=summary,
        scope='From first observed full gear; controls replayed, initial hidden state shared. A short visit to half gear does not establish steady half-speed cruise.'),indent=2))
    print(summary)
