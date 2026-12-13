"""Versioned map/scenario registry. Terrain extents are not battle boundaries."""
import re
from xml.etree import ElementTree as ET

def parse_terrain_bounds(payload):
    root=ET.fromstring(payload);bounds=root.find('bounds')
    if bounds is None:raise ValueError('missing terrain chunk bounds')
    result={}
    for key in ('minX','maxX','minY','maxY'):
        attr=bounds.get(key);child=bounds.findtext(key)
        if attr is None and child is None:raise ValueError('incomplete terrain bounds')
        values=[int(v.strip()) for v in (attr,child) if v is not None]
        if len(set(values))!=1:raise ValueError('conflicting terrain bounds encodings')
        result[key]=values[0]
    nx=result['maxX']-result['minX']+1;ny=result['maxY']-result['minY']+1
    if nx<=0 or ny<=0:raise ValueError('invalid terrain extents')
    return {'raw_chunk_bounds':result,'chunk_count_x':nx,'chunk_count_y':ny,
            'battle_width_km':None,'battle_height_km':None,'battle_boundary_inferred':False}

def canonical_space(name):
    if name.startswith('IDS_SPACES/'):name='spaces/'+name.split('/',1)[1]
    if not re.fullmatch(r'spaces/[A-Za-z0-9_]+',name):raise ValueError('invalid space identity')
    return name.lower()

class MapCatalog:
    def __init__(self,data):self.data=data

    def resolve(self,build,map_name,scenario,mode_parameter_id=None,battle_type=None):
        if str(build)!=self.data['build']:raise ValueError('map catalog version mismatch')
        space=canonical_space(map_name);entry=self.data['maps'].get(space)
        if entry is None:return {'state':'unknown_map','metric':None}
        known=[v for v in entry['variants'] if v['scenario']==scenario and
               (mode_parameter_id is None or v['mode_parameter_id']==mode_parameter_id)]
        metric=next((m for m in entry.get('reference_metrics',[]) if m['scenario']==scenario and
                     m.get('mode_parameter_id')==mode_parameter_id and battle_type is not None and
                     m.get('battle_type')==battle_type),None)
        return {'state':'metric_available' if metric else 'runtime_metric_required',
                'space':space,'scenario':scenario,'mode_parameter_id':mode_parameter_id,'battle_type':battle_type,
                'listed_local_variants':known,'metric':metric,'terrain':entry.get('terrain'),
                'active_matchmaking_pool_verified':False}
