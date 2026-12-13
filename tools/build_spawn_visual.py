"""Inject compact synthetic episode data into the literal inline fragment."""
import json,re,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
def main():
    path=Path(sys.argv[1]);report=json.loads((ROOT/'output/spawn-engagement-rehearsal.json').read_text(encoding='utf-8'));data=[]
    for case in report['results']+report.get('snapshots',[]):
        scene=case['scene'];c={k:scene[k] for k in ['id','title','size']};c['snapshotOnly']=scene.get('snapshotOnly',False)
        c['summary']={k:case['summary'].get(k) for k in ['firstCombat','terminated']};c['rows']=[]
        c['events']=[{k:e[k] for k in ['t','kind','target','mode','phase'] if k in e} for e in case['events'] if e['kind']!='synthetic_salvo']
        for r in case['rows']:
            o=r['own'];b=r['combo'];a=next((a for a in r['threatAssessments'] if a['id']==r['urgent']),None)
            if a is None:a=next((a for a in r['threatAssessments'] if a['id']==b['target']),None)
            threat=None if a is None else {k:a[k] for k in ['id','rangeKm','closingKmPerSecond','orientation','threatLevel','processingTime']}
            if threat:
                threat['processingTimeStatus']=a['damage'].get('processingTimeStatus',{})
                for key in ['engagementRelation','timeToRelationshipBreakSeconds','relationshipBreakReason','relationshipForecastKnown','relationshipForecastHorizonSeconds']:
                    threat[key]=a.get(key)
                for key in ['rangeKm','closingKmPerSecond','timeToRelationshipBreakSeconds']:
                    if isinstance(threat[key],(int,float)):threat[key]=round(threat[key],4 if key=='closingKmPerSecond' else 1)
                threat['processingTime']={k:round(v,1) if isinstance(v,(int,float)) else v for k,v in threat['processingTime'].items()}
            c['rows'].append([r['t'],round(o['x'],3),round(o['n'],3),round(o['h'],1),round(o['speed'],1),b['target'],b['side'],b['gear'],r['mode'],r['phase'],r['shots'],
                [[e['id'],round(e['x'],3),round(e['n'],3),round(e['h'],1),round(e['health']),int(e['visible']),round(e['uncertainty'],2),e['kind'],round(e.get('speed',0),1)] for e in r['enemies']],
                r['urgent'],r['assessmentAt'],threat,[[p['t'],round(p['x'],3),round(p['n'],3)] for p in r['predicted']],
                r.get('threatResponseDeferred',False),r.get('engagementBasis',{}).get('unsafeGeometryStillPresent',False) if r.get('engagementBasis') else False])
        data.append(c)
    s=path.read_text(encoding='utf-8')
    s,n=re.subn(r'(<script type="application/json" id="spawn-data">)[\s\S]*?(</script>)',lambda m:m[1]+json.dumps(data,ensure_ascii=False,separators=(',',':'))+m[2],s)
    assert n==1 and len(s.encode('utf-8'))<1_000_000
    path.write_text(s,encoding='utf-8');print(json.dumps({'cases':len(data),'bytes':path.stat().st_size,'gameInputs':0}))
if __name__=='__main__':main()
