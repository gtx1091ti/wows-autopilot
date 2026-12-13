"""Extract exact hull plate geometry, retaining unknown thickness and provenance."""
import json,sys,hashlib,re
from pathlib import Path
from collections import Counter
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT));sys.path.insert(0,'D:/code/wows_battle_intel')
from client_resources import Resources
from tools.extract_arena_assets import inflate
from wows_autopilot.armor_geometry import parse_armor,geometric_normal
bundle=json.loads((ROOT/'assets/parameters/13699633/PGSB210_Schlieffen.json').read_text())
resource=bundle['raw_ship']['A_Hull']['model'].replace('.model','.geometry')
resources=Resources(Path('D:/Games/World_of_Warships'),'13699633','vehicles_level10_ger')
payload=inflate(resources.read(resource));folder=ROOT/'assets/armor/13699633'
if payload!=(folder/'GSB038_Schlieffen_1944.geometry').read_bytes():raise ValueError('independent extraction mismatch')
models=parse_armor(payload,bundle['raw_ship']['A_Hull']['armor'])
triangles=[t for m in models for t in m['triangles']]
reference=(ROOT/'output/schlieffen-armor-reference.txt').read_text(encoding='utf-8-sig')
count=int(re.search(r'Triangles:\s*(\d+)',reference)[1])
if len(triangles)!=count:raise ValueError('triangle count differs from toolkit CLI')
for t in triangles:t['normal']=geometric_normal(t['vertices'])
points=[v for t in triangles for v in t['vertices']]
report={'build':bundle['build'],'ship_parameter_id':bundle['parameter_id'],'resource':resource,
        'resource_sha256':hashlib.sha256(payload).hexdigest(),'model_names':[m['name'] for m in models],
        'triangles':triangles,'triangle_count':len(triangles),'independent_cli_count':count,
        'bounds':{'min':[min(p[i] for p in points) for i in range(3)],'max':[max(p[i] for p in points) for i in range(3)]},
        'thickness_triangle_counts':dict(Counter(str(t['thickness_mm']) for t in triangles)),
        'coordinate_system':'raw hull geometry: Y up, positive Z bow; GLB exporter flips Z',
        'scope':'fixed hull armor only; mounted gun armor excluded',
        'live_hit_validation':False,'missing_thickness_policy':'unknown, never infer from summed layers'}
(folder/'schlieffen-hull-armor.json').write_text(json.dumps(report,indent=2))
print(json.dumps({k:v for k,v in report.items() if k!='triangles'},indent=2))
