"""Embed a compact, sourced rehearsal dataset into the existing visual fragment."""
import argparse,json,re
from pathlib import Path


def compact(report):
    def guns(row):
        return [{'yaw':round(g['relative_yaw_degrees'],2),'ready':g['aligned'] and g['in_arc']} for g in row['turrets']]
    cases=[]
    for case in report['cases']:
        result=case['result']
        out={'id':case['id'],'label':case['label'],'shot':result['planned_salvo'],
            'contacts':[{'id':e['id'],'kind':e['kind'],'x':e['x'],'n':e['north'],'vx':e['vx'],'vn':e['vn']} for e in case['contacts']],
            'rows':[]}
        corridor=None
        for row in result['rows']:
            if row['corridor_heading_count'] is not None:corridor=row['corridor_heading_count']
            if row['t']%.5:continue
            out['rows'].append({'t':row['t'],'x':round(row['x'],4),'n':round(row['north'],4),'heading':round(row['heading'],2),
                'speed':round(row['speed'],2),'barrels':row['aligned_barrels'],'secondary':round(row['secondary_fraction'],4),
                'exposure':round(row['worst_exposure_angle'],2),'phase':row['phase'],'corridor':corridor,'guns':guns(row)})
        cases.append(out)
    switches=[{'id':s['id'],'label':s['label'],'switch':True,'old':s['old_bearing'],'ready':s['all_mounts_on_target_s'],
        'reload':s['reload_remaining_s'],'rows':[{'t':x['t'],'barrels':x['aligned_barrels'],'angle':x['relative_target_angle'],
        'guns':guns(x)} for x in s['rows']]} for s in report['turret_switches']]
    return {'cases':cases,'switches':switches}


def main():
    parser=argparse.ArgumentParser();parser.add_argument('report',type=Path);parser.add_argument('fragment',type=Path)
    parser.add_argument('--sector-report',type=Path)
    args=parser.parse_args();report=json.loads(args.report.read_text(encoding='utf-8'))
    if args.sector_report:
        sector=json.loads(args.sector_report.read_text(encoding='utf-8'))
        report['cases'].append(sector['visual_case'])
    data=compact(report)
    for c in data['cases']:
        if c['id']=='concealed-turn':c['concealed']=True
    fragment=args.fragment.read_text(encoding='utf-8')
    pattern=r'(<script type="application/json" id="wows-rehearsal-data">)[\s\S]*?(</script>)'
    updated,count=re.subn(pattern,lambda m:m[1]+json.dumps(data,ensure_ascii=False,separators=(',',':'))+m[2],fragment)
    if count!=1:raise ValueError('unique existing data block required')
    if len(updated.encode('utf-8'))>=1_000_000:raise ValueError('visual fragment too large')
    args.fragment.write_text(updated,encoding='utf-8')
    print(json.dumps({'scenarios':len(data['cases'])+len(data['switches']),'bytes':args.fragment.stat().st_size}))


if __name__=='__main__':main()
