"""Compact scenario traces for the user-requested case-by-case visual explanations."""
import argparse,json,re
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]


def main():
    parser=argparse.ArgumentParser();parser.add_argument('fragment',type=Path);args=parser.parse_args()
    report=json.loads((ROOT/'output/sustained-rehearsal.json').read_text(encoding='utf-8'))
    lessons=json.loads((ROOT/'assets/sustained_lessons.json').read_text(encoding='utf-8'));data=[]
    for case in report['results']:
        scene=case['scene'];c={'id':scene['id'],'title':scene['title'],'lesson':lessons[scene['id']],'policies':[]}
        for policy in case['policies']:
            p={'id':policy['policy'],'rows':[],'events':[e for e in policy['events'] if e['kind']!='salvo']}
            for index,r in enumerate(policy['rows']):
                if r['t']%3 and index!=len(policy['rows'])-1:continue
                own=r['own'];combo=r['combo']
                enemies=[[e['id'],round(e['x'],3),round(e['n'],3),round(e['h'],1),int(e['active']),int(e.get('visible',True)),round(e.get('uncertainty',0),2)] for e in r['enemies']]
                p['rows'].append([r['t'],round(own['x'],3),round(own['n'],3),round(own['h'],1),round(own['speed'],1),combo['target'],combo['side'],combo['mode'],combo['gear'],r['strategy'],r['shots'],r['fullSalvos'],round(r['pressure'],3),enemies,combo.get('angle',0)])
            c['policies'].append(p)
        data.append(c)
    s=args.fragment.read_text(encoding='utf-8')
    s,count=re.subn(r'(<script type="application/json" id="sustained-data">)[\s\S]*?(</script>)',lambda m:m[1]+json.dumps(data,ensure_ascii=False,separators=(',',':'))+m[2],s)
    assert count==1
    assert len(s.encode('utf-8'))<1_000_000
    args.fragment.write_text(s,encoding='utf-8')
    print(json.dumps({'cases':len(data),'bytes':args.fragment.stat().st_size,'client_inputs':0}))


if __name__=='__main__':main()
