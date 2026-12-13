"""Extract the requested Des Moines and Shimakaze hulls from current local assets."""
import hashlib,json,sys
from pathlib import Path
from collections import Counter
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT));sys.path.insert(0,'D:/code/wows_battle_intel')
from client_resources import Resources
from tools.extract_arena_assets import inflate
from wows_autopilot.armor_geometry import parse_armor,geometric_normal
from wows_autopilot.ship_components import unique_component


def main():
    reports=[];folder=ROOT/'assets/armor/13699633'
    for name,label,package in [('PASC020_Des_Moines_1948','des-moines','vehicles_level10_usa'),
                               ('PJSD012_Shimakaze_1943','shimakaze','vehicles_level10_jap')]:
        bundle=json.loads((ROOT/'assets/parameters/13699633'/(name+'.json')).read_text(encoding='utf-8'))
        hull=unique_component(bundle['raw_ship'],'hull');resource=hull['model'].replace('.model','.geometry')
        payload=inflate(Resources(Path('D:/Games/World_of_Warships'),'13699633',package).read(resource))
        models=parse_armor(payload,hull['armor']);triangles=[t for model in models for t in model['triangles']]
        if not triangles:raise ValueError('empty hull armor')
        for t in triangles:t['normal']=geometric_normal(t['vertices'])
        points=[v for t in triangles for v in t['vertices']]
        report={'build':'13699633','ship_parameter_id':bundle['parameter_id'],'resource':resource,
            'resource_sha256':hashlib.sha256(payload).hexdigest(),'model_names':[m['name'] for m in models],
            'triangle_count':len(triangles),'triangles':triangles,
            'bounds':{'min':[min(v[i] for v in points) for i in range(3)],'max':[max(v[i] for v in points) for i in range(3)]},
            'thickness_triangle_counts':dict(Counter(str(t['thickness_mm']) for t in triangles)),
            'coordinate_system':'raw hull geometry; Y up, positive Z bow',
            'scope':'fixed hull armor only; attached gun armor excluded',
            'independent_cli_count_verified':False,'live_hit_validation':False,
            'missing_thickness_policy':'unknown, never infer from summed layers'}
        (folder/(label+'-hull-armor.json')).write_text(json.dumps(report,indent=2),encoding='utf-8')
        reports.append({k:v for k,v in report.items() if k!='triangles'})
    (ROOT/'output/policy-target-armor-extraction.json').write_text(json.dumps(reports,indent=2),encoding='utf-8')
    print(json.dumps(reports,indent=2))


if __name__=='__main__':main()
