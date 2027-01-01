"""Display-only ship naming: game index names -> the client's own localized names.

The sandbox records ships by GameParams index name (``PASC710_Salem``).  The client ships
its translations in ``res/texts/<lang>/LC_MESSAGES/global.mo`` keyed ``IDS_<index>``; the
installed content language is read from ``game_info.xml``.  Nothing here feeds decisions.
"""
from .client_data import profile as client_profile
from functools import lru_cache
from pathlib import Path
import json
import re
import struct

ROOT=Path(__file__).resolve().parents[1]
INDEX=re.compile(r'^(P[A-Z]{3}\d{3})(?:_|$)')
KIND_NAMES={'Destroyer':'驱逐舰','Cruiser':'巡洋舰','Battleship':'战列舰','AirCarrier':'航空母舰','Submarine':'潜艇','Auxiliary':'辅助舰'}
NATION_NAMES={'USA':'美国','Japan':'日本','Germany':'德国','USSR':'苏联','United_Kingdom':'英国','France':'法国',
    'Italy':'意大利','Pan_Asia':'泛亚','Pan_America':'泛美','Europe':'欧洲','Netherlands':'荷兰','Spain':'西班牙',
    'Commonwealth':'英联邦','Events':'活动','Common':'通用'}


def parse_mo(path):
    data=Path(path).read_bytes()
    magic,_,count,originals,translations=struct.unpack('<5I',data[:20])
    if magic!=0x950412de:raise ValueError('not a little-endian gettext catalog')
    catalog={}
    for i in range(count):
        length,offset=struct.unpack('<2I',data[originals+8*i:originals+8*i+8])
        tlength,toffset=struct.unpack('<2I',data[translations+8*i:translations+8*i+8])
        key=data[offset:offset+length]
        if key.startswith(b'IDS_P'):
            catalog[key.decode('utf8','replace')]=data[toffset:toffset+tlength].decode('utf8','replace')
    return catalog


def client_root():
    try:
        executable=Path(json.loads((ROOT/'evidence/live-window.json').read_text(encoding='utf8'))['executable'])
        return executable.parents[1]  # .../bin/<build>
    except (OSError,ValueError,KeyError,IndexError):
        from .runtime_paths import build_directory
        root=build_directory()
        return root if (root/'res/texts').is_dir() else None


def content_language(build_root):
    try:
        text=(build_root.parents[1]/'game_info.xml').read_text(encoding='utf8',errors='replace')
        found=re.search(r'<content_localization[^>]*>([A-Za-z_]+)<',text)
        if found:return found[1]
    except (OSError,IndexError):pass
    return 'zh_sg'


@lru_cache(maxsize=1)
def catalog():
    root=client_root()
    if root is None:return {}
    for lang in (content_language(root),'zh_sg','zh','zh_tw'):
        path=root/'res/texts'/lang/'LC_MESSAGES/global.mo'
        if path.is_file():
            try:return parse_mo(path)
            except (OSError,ValueError,struct.error):continue
    return {}


@lru_cache(maxsize=1)
def ship_index():
    try:
        rows=json.loads(client_profile.index_path().read_text(encoding='utf8'))
    except (OSError,ValueError):return {},{}
    by_param={int(k):v for k,v in rows.items()}
    by_index={v['index']:v for v in rows.values() if v.get('index')}
    return by_param,by_index


def localized(name):
    if not isinstance(name,str):return name
    found=INDEX.match(name)
    if not found:return name
    return catalog().get('IDS_'+found[1]) or name.split('_',1)[-1].replace('_',' ')


def describe(name,parameter_id=None,kind=None):
    by_param,by_index=ship_index()
    row=by_param.get(parameter_id) if isinstance(parameter_id,int) else None
    found=INDEX.match(name) if isinstance(name,str) else None
    if row is None and found:row=by_index.get(found[1])
    row=row or {}
    kind=kind or row.get('kind')
    return {'display_name':localized(name),'index_name':name,'level':row.get('level'),
        'nation':NATION_NAMES.get(row.get('nation'),row.get('nation')),'kind':kind,'kind_name':KIND_NAMES.get(kind,kind)}


def decorate_frame(frame):
    """Add display names in place; leaves the recorded fields untouched."""
    if not isinstance(frame,dict):return frame
    sandbox=frame.get('sandbox')
    if not isinstance(sandbox,dict):return frame
    known={}
    for ship in sandbox.get('ships') or []:
        if isinstance(ship,dict):
            info=describe(ship.get('name'),ship.get('parameter_id'),ship.get('kind'))
            ship.update({k:v for k,v in info.items() if k!='kind' or not ship.get('kind')})
            known[str(ship.get('id'))]=ship
    for row in sandbox.get('roster') or []:
        if isinstance(row,dict):
            ship=known.get(str(row.get('id')))
            info=describe(row.get('name'),row.get('parameter_id'),row.get('kind') or (ship or {}).get('kind'))
            row.update(info)
    if frame.get('target_name'):frame['target_display_name']=localized(frame['target_name'])
    return frame
