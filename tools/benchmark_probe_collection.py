"""Compare pending probe revisions with mock APIs, never the running client.

Counts and payload equivalence are evidence of reduced work, not live FPS data.
"""
import ast,hashlib,json,sys,tempfile,time
from collections import Counter
from pathlib import Path
from types import SimpleNamespace as NS
ROOT=Path(__file__).resolve().parents[1]
METADATA={'public_fields','public_member_names','component_shapes','probe_sampling'}


def operational(value):
    if isinstance(value,dict):return {k:operational(v) for k,v in value.items() if k not in METADATA}
    if isinstance(value,list):return [operational(v) for v in value]
    return value


def benchmark(source,ship_count,samples=4):
    count=Counter();definitions={}
    for node in ast.parse(source).body:
        if isinstance(node,ast.Assign):
            for target in node.targets:
                if isinstance(target,ast.Name) and target.id in ('GLOBAL_COMPONENTS','ENTITY_COMPONENTS'):
                    definitions[target.id]=ast.literal_eval(node.value)
    class Component(NS):
        def __dir__(self):
            count['component_dir']+=1
            return super().__dir__()
    class Constants:
        def __getattr__(self,name):return name
    class Entity(dict):
        def __init__(self,identity):super().__init__();self.id=identity
    names=dict(definitions['GLOBAL_COMPONENTS']);names.update(definitions['ENTITY_COMPONENTS'])
    entities=[Entity(i+1) for i in range(ship_count)]
    for entity in entities:
        for name,selected in names.items():
            attrs={k:None for k in selected};attrs.update({('unused_public_field_'+str(i)):i for i in range(16)})
            entity[name]=Component(**attrs)
        entity['avatar']=Component(id=entity.id,teamId=int(entity.id!=1),ship=NS(ref={'ship':NS(id=1000+entity.id)}))
        entity['vehicle']=Component(id=entity.id)
    def collection(name):
        count['collections']+=1;count['collection_'+name]+=1
        return entities if name in definitions['ENTITY_COMPONENTS'] else entities[:1]
    def single(name):count['single_entity']+=1;return entities[0] if name in names else None
    health=NS(health=100,maxHealth=100,regenerationHealth=0,regenPerUsage=10,regenNum=4,regenWorkTime=28,regenWorkTimeLeft=0)
    def health_read():count['health_reads']+=1;return health
    ships=[NS(uiId=e.id,teamId=int(e.id!=1),isPlayer=e.id==1,subtype='Battleship',isBot=e.id!=1,
              isAlive=lambda:True,getHealthData=health_read,getPosition=lambda:None,
              getConsumablesState=lambda:[],getArtilleryModulesState=lambda:[],getTorpedoesModulesState=lambda:[],
              getModernizations=lambda:[],getSignals=lambda:[],getCommanderSkills=lambda:[]) for e in entities]
    battle=NS(getSelfPlayerShip=lambda:ships[0],getAllShips=lambda:ships,getAllTorpedoes=lambda:[],isBattleStarted=lambda:True,
              isVehicleBurning=lambda identity:False,isVehicleFlooding=lambda identity:False,getBattleStatistics=lambda:{},
              getSelectedAmmoId=lambda kind:42+kind,getAmmoParams=lambda identity:NS(id=identity),
              getSelfHoopRanging=lambda:None,getAmmoModifiers=lambda:None)
    with tempfile.TemporaryDirectory() as directory:
        utils=NS(getModDir=lambda:directory,getGameVersion=lambda:'synthetic',getTimeFromGameStart=lambda:100,
                 timeNowUTC=lambda:'synthetic-time',isFile=lambda p:Path(p).is_file(),jsonEncode=json.dumps,jsonDecode=json.loads,
                 logInfo=lambda text:None)
        scope=dict(utils=utils,battle=battle,dataHub=NS(getEntityCollections=collection,getSingleEntity=single),
                   constants=NS(UiComponents=Constants()),ui=NS(getLengthOnMiniMap=lambda length:length/1200),
                   unicode=str,long=int,events=NS(onBattleShown=lambda fn:None,onBattleQuit=lambda fn:None),
                   callbacks=NS(perTick=lambda fn:1))
        start=time.perf_counter();exec(compile(source,'offline-probe-benchmark','exec'),scope)
        for _ in range(samples-1):scope['snapshot']()
        elapsed=time.perf_counter()-start
        raw=(Path(directory)/'snapshot.json').read_bytes();payload=json.loads(raw)
        trace=Path(directory)/'trace.jsonl'
        return {'ship_count':ship_count,'samples':samples,'calls_per_sample':{k:v/samples for k,v in count.items()},
                'snapshot_bytes':len(raw),'trace_bytes':trace.stat().st_size if trace.exists() else 0,
                'mock_elapsed_ms':elapsed*1000,'payload':payload}


def main():
    baseline=json.loads((ROOT/'output/probe-optimization-baseline.json').read_text())
    before_source=(ROOT/baseline['source_file']).read_bytes()
    if hashlib.sha256(before_source).hexdigest()!=baseline['source_sha256']:raise ValueError('baseline changed')
    after_source=(ROOT/'sandbox/TelemetryProbe/Main.py').read_bytes();rows=[]
    for ships in (2,16,32,64):
        before=benchmark(before_source,ships);after=benchmark(after_source,ships)
        equal=operational(before.pop('payload'))==operational(after.pop('payload'))
        if not equal:raise ValueError('operational payload changed in mock comparison')
        rows.append({'before':before,'after':after,'operational_payload_equal':equal})
    old_bytes=compact_bytes=frames=0
    archive=ROOT/'evidence/telemetry/integrated-combat-frames.jsonl'
    with archive.open(encoding='utf-8') as stream:
        for line in stream:
            frame=json.loads(line);frames+=1
            old_bytes+=len(json.dumps(frame,separators=(',',':')).encode())
            compact_bytes+=len(json.dumps(operational(frame),separators=(',',':')).encode())
    report={'baseline_source_sha256':baseline['source_sha256'],'optimized_source_sha256':hashlib.sha256(after_source).hexdigest(),
            'synthetic_api_comparison':rows,'archived_metadata_removal':{'frames':frames,'same_json_encoding_before_bytes':old_bytes,
                'same_json_encoding_after_bytes':compact_bytes,'reduction_fraction':1-compact_bytes/old_bytes},
            'deployed':False,'live_frame_time_measured':False,'game_inputs_sent':0,
            'limitations':['mock API cost is not game API cost; no FPS claim',
                           'archive stripping measures payload redundancy only, not a full new-probe run',
                           'current-snapshot and OS write costs still need live timing after explicit resume']}
    (ROOT/'output/probe-collection-optimization.json').write_text(json.dumps(report,indent=2))
    print(json.dumps({'cases':[{'ships':r['before']['ship_count'],'collections_before':r['before']['calls_per_sample']['collections'],
                               'collections_after':r['after']['calls_per_sample']['collections'],
                               'avatar_enumerations_before':r['before']['calls_per_sample']['collection_avatar'],
                               'avatar_enumerations_after':r['after']['calls_per_sample']['collection_avatar'],
                               'operational_payload_equal':r['operational_payload_equal']} for r in rows],
                      'archived_metadata_removal':report['archived_metadata_removal'],'deployed':False},indent=2))


if __name__=='__main__':main()
