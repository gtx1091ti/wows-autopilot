import json,glob,sys,collections
import numpy as np
d=sys.argv[1]
rows=[json.load(open(f)) for f in glob.glob(d+'/*.json')]
err=[r for r in rows if r['reason']=='runner_error'];rows=[r for r in rows if r['reason']!='runner_error']
js=[x for r in rows for x in r['js_ms_all']];py=[x for r in rows for x in r['py_ms_all']]
cmp=collections.Counter()
for r in rows:
    c=r['comparison'];cmp['normal']+=c['normal'];cmp['identical']+=c['identical'];cmp['relief']+=c['relief'];cmp['other']+=len(c['other'])
out=dict(runs=len(rows),runner_errors=len(err),reasons=dict(collections.Counter(r['reason'] for r in rows)),
  source_contact=[(r['site'],r['gear'],r['angle'],r['origin']) for r in rows if r['source_contact']],
  min_source_gap_m=min(r['min_source_gap_km'] for r in rows)*1000,
  collision_predicted_runs=[(r['site'],r['gear'],r['angle'],r['origin']) for r in rows if r['collision_predicted']],
  degraded_runs=sum(r['degraded_frames']>0 for r in rows),
  fast_reverse_runs=[(r['site'],r['gear'],r['angle']) for r in rows if r['fast_reverse_requests']],
  unlabelled_reverse_runs=[(r['site'],r['gear'],r['angle']) for r in rows if r['unlabelled_reverse']],
  max_reversals_10s=max(r['max_reversals_10s'] for r in rows),
  js_ms=dict(zip(('p50','p99','max'),np.percentile(js,[50,99,100]).round(1).tolist())) if js else None,
  py_ms=dict(zip(('p50','p99','max'),np.percentile(py,[50,99,100]).round(1).tolist())) if py else None,
  refinement_timeouts=sum(r['timeouts'] for r in rows),disagreements=sum(r['disagreements'] for r in rows),
  normal_frame_comparison=dict(cmp))
print(json.dumps(out,indent=1))
