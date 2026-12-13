"""Freeze a verified independent Shards shore trial using the approved S2 host."""
from datetime import datetime,timezone
from pathlib import Path
import difflib,hashlib,json,sys
from tools.audit_shore_runtime_reads import audit,ROOT

def freeze(label):
    p=ROOT/'output/wp-reports';base=ROOT/'output/wp-plans/WP6-S2-Shards/plan.json'
    old=json.loads(base.read_bytes())
    name=f'WP6-{label}-Shards'
    site=p/(name+'-site.json');grid=p/(name+'-27.json');reads=p/(name+'-runtime-reads.json')
    rows=json.loads(grid.read_bytes())
    if len(set(tuple(r['origin']) for r in rows))!=27 or len(rows)!=27 or not all(
            r.get('stopped') and r['terminal']=='observed_departure_and_handoff' and not r['failure'] for r in rows):
        raise ValueError('incomplete perturbation preflight')
    selected=json.loads(site.read_bytes())['selected']
    old_site=json.loads((ROOT/old['site_file']).read_bytes())['selected']
    if selected['nominal_xy']==old_site['nominal_xy']:raise ValueError('same shore site')
    for path,h in old['source_hashes'].items():
        if hashlib.sha256((ROOT/path).read_bytes()).hexdigest()!=h:raise ValueError('S2 dependency changed: '+path)
    readset=audit(site.name,shards=True);reads.write_text(json.dumps(readset,indent=2,sort_keys=True))
    plan=json.loads(base.read_bytes())
    cid='wp6-'+label.lower()+'-shards-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    plan.update(capture_id=cid,site_file=site.relative_to(ROOT).as_posix(),runtime_reads_file=reads.relative_to(ROOT).as_posix())
    plan['capture_limits']['id']=cid
    side='starboard' if selected['rudder']>0 else 'port'
    plan['approach']=f"Quarter ahead, {side} full until {selected['hold_s']} s then center. At most 9 kn through contact; cross track <= 0.30 km after 50 s. Last 0.65 km retains current control. Nominal incidence {selected['incidence_deg']:.1f} degrees."
    for n in {*readset['files'],*[x.relative_to(ROOT).as_posix() for x in (reads,site,grid)]}:
        plan['source_hashes'][n]=hashlib.sha256((ROOT/n).read_bytes()).hexdigest()
    folder=ROOT/'output/wp-plans'/name;folder.mkdir(exist_ok=True)
    path=folder/'plan.json'
    if path.exists():raise ValueError('plan already frozen')
    path.write_text(json.dumps(plan,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
    (folder/'plan.diff').write_text(''.join(difflib.unified_diff(base.read_text(encoding='utf8').splitlines(True),
                 path.read_text(encoding='utf8').splitlines(True),'S2-Shards',name)),encoding='utf8')
    print(cid,hashlib.sha256(path.read_bytes()).hexdigest(),selected['nominal_xy'],selected['incidence_deg'])
if __name__=='__main__':freeze(sys.argv[1])
