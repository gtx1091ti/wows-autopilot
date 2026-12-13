"""Create the standalone data packs, excluding development archives and raw game packages."""
from pathlib import Path
import hashlib
import json
import sys
import zipfile

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from tools.vm_runtime import OUTPUTS, BUILD
from wows_autopilot.runtime_paths import reviewed_evidence
from wows_autopilot.main_lock_decoder import load_reviewed_main_lock
from wows_autopilot.ranging_semantics import load_reviewed_ranging

def pick(obj, keys):
    return {k:obj[k] for k in keys.split() if k in obj}

def session_key(value):
    return 'calibration-'+hashlib.sha256(value.encode()).hexdigest()[:12]

def compact_frame(frame):
    # Keep only the numeric UI fields needed to reproduce the three reviewed
    # contracts. No account, roster, name, chat, desktop, paths or screenshots.
    f=pick(frame,'sequence game_clock battle_serial game_version battle_started field_config_revision')
    f['session']=session_key(frame['session'])
    f['world_units']=pick(frame['world_units'],'native_unit_meters')
    sampling=frame['probe_sampling']
    f['probe_sampling']=dict(pick(sampling,'capture_elapsed_wall_seconds capture_samples_before_frame'),
        capture_limits=pick(sampling['capture_limits'],'id wall_seconds samples'))
    ship=frame['own_ship']
    own=f['own_ship']=pick(ship,'uiId alive teamId')
    own['parameter_binding']=pick(ship['parameter_binding'],'parameter_id')
    own['status']=pick(ship['status'],'vehicle_id')
    control=ship['fire_control']
    own['fire_control']=dict(selected_ammo_ids=pick(control['selected_ammo_ids'],'main'),
        ammo_parameters={'main':pick(control['ammo_parameters']['main'],'id')},
        hoop=pick(control['hoop'],'gunPos hitPos gunDir isReady'))
    f['visible_ships']=[pick(e,'uiId alive teamId') for e in frame['visible_ships']]
    components=frame['components']
    fields={'selfVehicle':'selectedWeapon weapon_controller','battleInfo':'battleType scenario',
            'camera':'observing observedShipId yaw','aimAssist':'collisionTime distance',
            'gun':'type id state index status','gunTarget':'rotated invalid unreachable'}
    groups={k:[dict(entity_id=r['entity_id'],data=pick(r['data'],v)) for r in components['global'].get(k,[])]
            for k,v in fields.items()}
    for r in groups['selfVehicle']:
        if isinstance(r['data'].get('weapon_controller'),dict):
            r['data']['weapon_controller']=pick(r['data']['weapon_controller'],'selectedWeapon')
    f['components']={'global':groups,'visible_entities':{k:dict(target=pick(v.get('target') or {},'flags'))
        for k,v in components['visible_entities'].items()}}
    return f

def encoded(data):
    return json.dumps(data,separators=(',',':'),ensure_ascii=False).encode()

def pack():
    load_reviewed_main_lock(ROOT,allow_multi_target=True)
    load_reviewed_ranging(ROOT)
    data={}
    def add(p):
        data[p.relative_to(ROOT).as_posix()]=p
    for name in ('parameters','armor','ui','maps'):
        for p in (ROOT/'assets'/name/BUILD).rglob('*'):
            if not p.is_file():continue
            if name=='maps' and p.name not in ('minimap.png','minimap_water.png','space.settings','manifest.json',
                'static-map-dimensions.json','visualization-manifest.json','visualization-ui-bindings.json','terrain-columns.json'):
                continue
            if name=='parameters' and p.suffix!='.json':continue
            add(p)
    for key in OUTPUTS:
        add(ROOT/'output'/(key+'.json'))
    for field in json.loads((ROOT/'output/wp-reports/C1-field-cache-bindings.json').read_bytes()):
        src=ROOT/field['field']
        if hashlib.sha256(src.read_bytes()).hexdigest()!=field['sha256']:raise ValueError(src)
        add(src)
    for key in ('main-lock','main-lock-multi','ranging-semantics'):
        rel='assets/ui/'+BUILD+'/'+key+'-live-validation.json'
        obj=json.loads(data[rel].read_bytes())
        path=reviewed_evidence(ROOT,obj['source_jsonl'])
        buf=b''.join(encoded(compact_frame(json.loads(row)))+b'\n' for row in path.open('rb') if row.strip())
        dest='evidence/telemetry/calibration/'+key+'.jsonl'
        obj['source_jsonl']=dest
        sha='source_jsonl_sha256' if key=='main-lock' else 'source_sha256'
        obj['original_review_sha256']=obj[sha]
        obj[sha]=hashlib.sha256(buf).hexdigest()
        if 'pause_status' in obj:
            obj['pause_status']=pick(obj['pause_status'],'session capture_limits captured_samples state sampling_active')
            obj['pause_status']['session']=session_key(obj['pause_status']['session'])
            for action in obj.get('actions',[]):
                prefix,serial=action['context'].rsplit('/',1)
                action['context']=session_key(prefix)+'/'+serial
        data[dest]=buf
        data[rel]=encoded(obj)
    out=ROOT/'runtime-data'
    out.mkdir(exist_ok=True)
    index={}
    z=None
    try:
        for name,value in sorted(data.items()):
            if not z or z.fp.tell()>16*1024**2:
                if z:z.close()
                key=f'data-{len(index):02}.pak'
                index[key]={}
                z=zipfile.ZipFile(out/key,'w',zipfile.ZIP_DEFLATED,compresslevel=6)
            b=value.read_bytes() if isinstance(value,Path) else value
            info=zipfile.ZipInfo(name)
            z.writestr(info,b,compress_type=zipfile.ZIP_DEFLATED)
            index[key][name]=hashlib.sha256(b).hexdigest()
    finally:
        if z:z.close()
    (out/'files.json').write_bytes(encoded(index))
    print(len(data),'files',len(index),'parts',sum((out/p).stat().st_size for p in index))

if __name__=='__main__':
    pack()
