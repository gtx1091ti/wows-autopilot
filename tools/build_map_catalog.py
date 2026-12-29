"""Index event definitions and independently packaged surface maps."""
import hashlib,json,re,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT));sys.path.insert(0,'D:/code/wows_battle_intel')
from client_resources import Resources
from wows_autopilot.gameparams import decode_parameters,plain
from wows_autopilot.map_catalog import canonical_space,parse_terrain_bounds
from tools.extract_arena_assets import inflate
GAME=Path('D:/Games/World_of_Warships');BUILD='13699633'
payload=(ROOT/'assets/parameters'/BUILD/'GameParams.pickle').read_bytes();params=decode_parameters(payload)
modes=[];maps={}
for name,record in params.items():
    if 'asym' not in name.lower():continue
    data=plain(record)
    if not isinstance(data.get('scenariosByMap'),dict):continue
    modes.append({'parameter_name':name,'parameter_id':data['id'],'maps_count':len(data['scenariosByMap'])})
    for space,scenarios in data['scenariosByMap'].items():
        key=canonical_space(space);entry=maps.setdefault(key,{'resource_space':space,'variants':[],'reference_metrics':[]})
        for scenario in scenarios:entry['variants'].append({'scenario':scenario,'mode_parameter_id':data['id'],'mode_parameter_name':name})
maps.setdefault('spaces/00_co_ocean',{'resource_space':'spaces/00_CO_ocean','variants':[],'reference_metrics':[]})
errors=[]
for index in (GAME/'bin'/BUILD/'idx').glob('spaces_*.idx'):
    try:resources=Resources(GAME,BUILD,index.stem)
    except Exception as error:errors.append({'package':index.name,'error':str(error)});continue
    for resource in resources.files:
        if not resource.endswith('/space.settings'):continue
        space=resource.rsplit('/',1)[0]
        key=canonical_space(space)
        # Built-in Co-op has no GameParams scenariosByMap event. Include
        # complete numbered surface spaces without inventing an event
        # variant or treating operation, dock or preview assets as maps.
        if key not in maps:
            if (not re.fullmatch(r'spaces/[0-9]{2}_[A-Za-z0-9_]+',space)
                    or not all(space+'/'+file in resources.files
                               for file in ('minimap.png','minimap_water.png','terrain.bin'))):
                continue
            maps[key]=dict(resource_space=space,variants=[],reference_metrics=[])
        if maps[key]['resource_space']!=space or 'terrain' in maps[key]:
            raise ValueError('conflicting terrain identity: '+space)
        try:
            raw=inflate(resources.read(resource));terrain=parse_terrain_bounds(raw)
            terrain.update(resource=resource,package=index.stem,sha256=hashlib.sha256(raw).hexdigest())
            maps[key]['terrain']=terrain
            target=ROOT/'assets/maps'/BUILD/resource.split('/')[1];target.mkdir(parents=True,exist_ok=True)
            (target/'space.settings').write_bytes(raw)
        except Exception as error:errors.append({'resource':resource,'error':str(error)})
for filename,space,scenario in [('north-stopped-scale.json','spaces/15_ne_north','domination_3point'),
                                 ('map-scale-validation.json','spaces/00_co_ocean','domination_3point')]:
    record=json.loads((ROOT/'output'/filename).read_text())
    maps[space]['reference_metrics'].append({'scenario':scenario,'mode_parameter_id':0,'battle_type':'TrainingBattle',
        'width_km':record['width_km'],'height_km':record['height_km'],'source':'output/'+filename,
        'scope':'recorded training scenario only','usable_for_other_scenarios':False})
report={'build':BUILD,'parameter_namespace':'default','gameparams_sha256':hashlib.sha256(payload).hexdigest(),
        'local_mode_definitions':modes,'maps':maps,'extraction_errors':errors,'active_matchmaking_pool_verified':False,
    'note':'Local resources are not a matchmaking pool. Terrain chunk bounds do not establish playable metric boundaries.'}
if errors or not all('terrain' in m for m in maps.values()):
    raise ValueError('incomplete map catalog: '+str(errors))
(ROOT/'output/map-catalog.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
print(json.dumps({'modes':modes,'maps':len(maps),'map_scenario_mode_entries':sum(len(m['variants']) for m in maps.values()),
                  'terrain_metadata_found':sum('terrain' in m for m in maps.values()),'errors':errors},ensure_ascii=True))
