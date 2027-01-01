"""Reconstruct clipped coastal relief for shell paths only (build 13699633).

The raw height columns have an exact +4 shelf even at the sea edge. Fit a
continuous slope between water and the nearest higher land, with a steep
fallback for broad shelves and islets lacking a higher point. No change to
navigation, torpedo water or the original asset pack. No runtime OpenCV.
"""
import base64
import hashlib
import json
from pathlib import Path
import zipfile
import zlib

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
BUILD = '13699633'
SHELF = 400  # hundredths of a raw unit
RAMP_KM = .320
MIN_SHORE = 50  # keep at least 15 m even on one-cell rocks


def reconstruct(data, *, build_id=BUILD):
    raw = zlib.decompress(base64.b64decode(data['data'], validate=True))
    if (data['schema'] != 2 or data['build'] != build_id or data['rawPerUnit'] != .01
            or hashlib.sha256(raw).hexdigest() != data['digest']):
        raise ValueError('invalid source terrain')
    grid = np.frombuffer(raw, dtype='<u2').reshape((data['size'],)*2)
    mask = grid == SHELF
    if not mask.any():
        return None
    # Training archive: 832 projected endpoints on the shelf. Use the
    # greater of the two estimates, not a global scaling of ridge heights.
    distance = cv2.distanceTransform((grid > 0).astype('uint8'), cv2.DIST_L2, 5)[mask] - .5
    to_peak = cv2.distanceTransform((grid <= SHELF).astype('uint8'), cv2.DIST_L2, 5)[mask]
    fraction = np.maximum(distance / (distance + to_peak), distance * data['cellKm'] / RAMP_KM)
    fitted = np.clip(np.ceil(SHELF * fraction), MIN_SHORE, SHELF).astype('<u2')
    payload = fitted.tobytes()
    return dict(source=data['digest'], count=int(fitted.size),
                digest=hashlib.sha256(payload).hexdigest(),
                heights=base64.b64encode(zlib.compress(payload, 9)).decode('ascii'))


def build():
    catalogue = {}
    pack = ROOT/'runtime-data'
    for key, entries in json.loads((pack/'files.json').read_bytes()).items():
        maps = [name for name in entries if name.endswith('/terrain-columns.json')]
        if not maps:
            continue
        with zipfile.ZipFile(pack/key) as archive:
            for name in maps:
                blob = archive.read(name)
                if hashlib.sha256(blob).hexdigest() != entries[name]:
                    raise ValueError(name)
                data = json.loads(blob)
                profile = reconstruct(data)
                if profile:
                    catalogue[data['space']] = profile
    if not catalogue:
        raise ValueError('no map data')
    out = ROOT/'assets/ballistics'/BUILD/'coasts'
    out.mkdir(parents=True, exist_ok=True)
    for space, profile in catalogue.items():
        (out/(space+'.json')).write_text(json.dumps(dict(schema=1, build=BUILD, space=space, **profile),
                                                   separators=(',', ':')), encoding='ascii')
    print(len(catalogue), 'maps', sum(v['count'] for v in catalogue.values()), 'shelf samples')


if __name__ == '__main__':
    build()
