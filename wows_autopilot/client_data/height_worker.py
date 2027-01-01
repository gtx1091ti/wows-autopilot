"""Rebuild terrain columns using the packaged OpenCV environment, without client IO."""
import json
from pathlib import Path
import re
import sys

from .profile import atomic,checksum
from ..terrain import decode_terrain
from ..map_catalog import canonical_space
from ..static_map_dimensions import nominal_dimensions_from_settings


def rebuild(stage, build, name):
    from tools.build_terrain_columns import build as build_columns
    from tools.build_ballistic_coasts import reconstruct
    if not re.fullmatch(r'[1-9][0-9]{5,9}',build) or not re.fullmatch(r'[A-Za-z0-9_]+',name):
        raise ValueError('invalid map selection')
    folder=stage/'assets/maps'/build/name
    meta=json.loads((folder/'manifest.json').read_bytes())
    if (folder.resolve()!=folder or meta['build']!=build or meta['space']!=name or
            canonical_space(meta['resources']['terrain.bin']['resource'].rsplit('/',1)[0])!='spaces/'+name.lower()):
        raise ValueError('terrain identity mismatch')
    raw=folder/'terrain.bin'
    if checksum(raw)!=meta['resources']['terrain.bin']['sha256']:
        raise ValueError('terrain changed while preparing')
    grid=decode_terrain(raw.read_bytes())
    if grid.width!=grid.height or grid.width>4200 or grid.header_low16*(grid.header_high16-3)>4096:
        raise ValueError('terrain grid exceeds validated bounds')
    meta['decoded_grid']=dict(width=grid.width,height=grid.height,preamble_values=grid.preamble_values,
                              header_low16=grid.header_low16,header_high16=grid.header_high16,
                              height_min_raw=min(grid.heights),height_max_raw=max(grid.heights))
    atomic(folder/'manifest.json',meta)
    dims=nominal_dimensions_from_settings((folder/'space.settings').read_bytes())
    report=build_columns(folder,dims,build_id=build,heights_raw=grid.heights)
    data=json.loads((folder/'terrain-columns.json').read_bytes())
    if not data['landCells'] and name.lower()!='00_co_ocean':
        raise ValueError('unexpected empty terrain')
    coast=reconstruct(data,build_id=build)
    if coast:
        atomic(stage/'assets/ballistics'/build/'coasts'/(name+'.json'),
               dict(schema=1,build=build,space=name,**coast))
    raw.unlink()
    return report


if __name__=='__main__':
    target=Path(sys.argv[1]).resolve()
    for label in sys.argv[3:]:
        rebuild(target,sys.argv[2],label)
