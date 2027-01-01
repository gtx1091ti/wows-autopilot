"""Build compressed two-level map boxes for the game visibility review.

Keep the old oriented boxes separate for comparison. Each 16x16 tile has a
conservative maximum, each positive cell a tight box. Tile padding is not land.
Run with .venv/Scripts/python.exe -m tools.build_terrain_columns.
"""
import base64
import hashlib
import json
import zlib

import cv2
import numpy as np

from tools.build_terrain_boxes import ROOT, BUILD, NATIVE_KM

MAPS = ROOT / 'assets/maps' / BUILD
TILE = 16


def build(folder, dims, *, build_id=BUILD, heights_raw=None):
    meta = json.loads((folder / 'manifest.json').read_bytes())
    desc = meta['decoded_grid']
    count, padded = desc['header_low16'], desc['header_high16']
    inner = padded - 3
    size = count * inner
    if (meta['space'] != folder.name or meta['build'] != build_id or inner not in (64, 128)
            or desc['width'] != count*padded or desc['height'] != count*padded
            # Five maps store an extra ring of chunks outside the nominal bounds.
            or count - dims['chunk_count_x'] not in (0, 2) or dims['chunk_count_x'] != dims['chunk_count_y']):
        raise ValueError('incompatible terrain layout ' + folder.name)
    raw = (np.fromfile(folder/'heights.f32', dtype='<f4') if heights_raw is None else
           np.asarray(heights_raw,dtype=np.float32)).reshape(count,padded,count,padded)
    cell = dims['chunk_size_native'] * NATIVE_KM / inner
    half = cell * size / 2
    # The samples at offsets 0,1 are repeated at the previous chunk's end.
    # Place offset 1 at the chunk boundary, keeping half a cell around each sample.
    grid = raw[:, 1:1+inner, :, 1:1+inner].reshape(size, size)
    if not np.isfinite(grid).all() or grid.max() > 655.35:
        raise ValueError('invalid height grid')
    heights = np.ceil(np.maximum(grid.astype(float), 0)*100).astype('<u2')
    truth = cv2.imdecode(np.fromfile(folder/'minimap.png', np.uint8), -1)[:, :, 3] > 128
    def alignment(offset):
        sample = raw[:, offset:offset+inner, :, offset:offset+inner].reshape(size, size)
        def indices(km, n):
            return np.float32(((np.arange(n)+.5)/n-.5)*km/cell + size/2 - (.5 if offset==3 else 0))
        x,y = np.meshgrid(indices(dims['width_km'], truth.shape[1]),indices(dims['height_km'], truth.shape[0])[::-1])
        mask = cv2.remap(sample,x,y,cv2.INTER_LINEAR)>0
        union = (mask|truth).sum()
        return float((mask&truth).sum()/union) if union else None
    before, after = alignment(3), alignment(1)
    if after is not None and after < .7:
        raise ValueError('check map orientation ' + folder.name)
    payload = heights.tobytes()
    model = dict(schema=2, build=build_id, space=folder.name, frame='centered_east_north_km',
                 size=size, cellKm=cell, lowerKm=-half-cell/2, tile=TILE, rawPerUnit=.01,
                 widthKm=dims['width_km'], heightKm=dims['height_km'],
                 sourceSha256=meta['resources']['terrain.bin']['sha256'],
                 digest=hashlib.sha256(payload).hexdigest(), landCells=int(np.count_nonzero(heights)),
                 alphaIoU=after, data=base64.b64encode(zlib.compress(payload, 6)).decode('ascii'))
    target = folder/'terrain-columns.json'
    tmp = target.with_suffix('.tmp')
    tmp.write_text(json.dumps(model,separators=(',',':')), encoding='ascii')
    tmp.replace(target)
    return dict(space=folder.name, cellKm=cell, widthKm=model['widthKm'], heightKm=model['heightKm'],
                landCells=model['landCells'], bytes=target.stat().st_size, previousIoU=before, alphaIoU=after)


if __name__ == '__main__':
    catalog = json.loads((MAPS/'static-map-dimensions.json').read_bytes())
    if catalog['build'] != BUILD or catalog['native_unit_km'] != NATIVE_KM:
        raise ValueError('map version mismatch')
    report = [build(p.parent,catalog['maps']['spaces/'+p.parent.name.lower()])
              for p in sorted(MAPS.glob('*/manifest.json'))]
    (ROOT/'output/wp-reports/wp15-map-columns.json').write_text(json.dumps(report, indent=2))
    for k in ('previousIoU','alphaIoU'):
        print(len(report), k, np.mean([r[k] for r in report if r[k] is not None]))
