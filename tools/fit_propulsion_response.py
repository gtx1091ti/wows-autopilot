"""Joint source-centered propulsion identification across complete motion records.

No target-dependent braking offsets, endpoint correction or native inputs.
"""
import argparse,json,hashlib
from dataclasses import asdict,replace
from pathlib import Path
import sys
import numpy as np
from scipy.optimize import least_squares
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from tools.fit_turn_drag import load,simulate,metrics
from wows_autopilot.propulsion import PropulsionParameters


def main():
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('--train',type=Path,nargs='+',required=True)
    ap.add_argument('--check',type=Path,nargs='+',default=[]);ap.add_argument('--candidate',type=Path,required=True);ap.add_argument('--output',type=Path,required=True);args=ap.parse_args()
    profile_path=ROOT/'output/live-motion-profile.json';profile=json.loads(profile_path.read_text(encoding='utf8'))
    base=PropulsionParameters(**profile['parameters']['propulsion']);candidate=json.loads(args.candidate.read_text(encoding='utf8'));k=candidate['parameters']
    drag=[k['turn_drag_loss'],k['turn_drag_exponent'],k['turn_drag_tau_s']];comp=k.get('cruise_turn_compensation')
    training=[load(p) for p in args.train];checks=[load(p) for p in args.check]
    names=('max_forward','max_reverse','power_forward','power_reverse','spool_forward','spool_reverse')
    def parameters(scale):return replace(base,**{n:getattr(base,n)*float(s) for n,s in zip(names,scale)})
    def residual(scale):
        p=parameters(scale)
        return np.concatenate([(simulate(d,p,drag,comp)-d['v'])*np.where(abs(d['v'])>.5,1.,.2) for d in training])
    lower=[.97,.95,.85,.85,.5,.5];upper=[1.03,1.05,1.15,1.15,2.5,2.5];best=None
    for seed in ([1,1,1,1,1,1],[1,1,.97,.97,1,1.6],[1.006,1.006,.98,.98,1.1,2.]):
        fit=least_squares(residual,seed,bounds=(lower,upper),diff_step=.005,max_nfev=60,loss='soft_l1',f_scale=.3,x_scale='jac')
        score=float(np.mean(residual(fit.x)**2));print(json.dumps({'candidate_scales':fit.x.tolist(),'training_mse':score,'evaluations':fit.nfev}),flush=True)
        if best is None or score<best[0]:best=(score,fit)
    fit=best[1];p=parameters(fit.x)
    binding={'parameter_id':profile['ship_parameter_id'],'build':profile['build'],'source_propulsion':asdict(base),'modifiers':profile.get('motion_modifiers',{})}
    report={'method':'joint whole-record source-centered identification','profile_binding':binding,'parameters':asdict(p),
            'scales_from_source':dict(zip(names,map(float,fit.x))),'optimizer_success':bool(fit.success),
            'training':[{'source':d['source'],'sha256':d['sha256'],'baseline':metrics(d,base,drag,comp),'candidate':metrics(d,p,drag,comp)} for d in training],
            'checks':[{'source':d['source'],'sha256':d['sha256'],'baseline':metrics(d,base,drag,comp),'candidate':metrics(d,p,drag,comp)} for d in checks],
            'coefficient_bounds_relative_to_source':dict(zip(names,zip(lower,upper))),
            'limitations':['Uses recorded future rudder to isolate propulsion; full state forecasting must be revalidated.',
                          'Effective parameters in the native-velocity coordinate model; raw GameParams are not rewritten.',
                          'Only this ship/loadout is identified. No general ship precision claim.'],
            'native_inputs':0,'runtime_deployed':False}
    args.output.write_text(json.dumps(report,indent=2),encoding='utf8')
    updated=dict(candidate);updated['propulsion_calibration']=report;updated['runtime_deployed']=False
    model=args.output.with_name(args.output.stem+'-candidate.json');model.write_text(json.dumps(updated,indent=2),encoding='utf8')
    print(json.dumps({'report':str(args.output),'candidate':str(model),'parameters':asdict(p)}),flush=True)


if __name__=='__main__':main()
