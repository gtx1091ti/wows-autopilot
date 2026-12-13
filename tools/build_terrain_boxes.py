"""Reduce a decoded height grid to a few stacked boxes per island (WP15, user design 2026-12-13).

Each island is cut at doubling heights (0, 0.5, 1, 2, 4 ... raw units, up to its peak). The region above a level
is covered by oriented rectangles whose top is the next level (the top layer reaches the peak), so the stack never
lies below the real terrain, and the boxes at the shoreline stay low (evaluation 2026-12-13: thirds of the peak put
a third of a tall island's height over the shoreline water and blocked clear shots at targets near islands). A region that one rectangle covers poorly (fill < MIN_FILL) is split along its
long axis. Output frame: centred east/north km, as the navigation field (x = native_x * 0.03, n = native_z * 0.03).
Heights stay in raw grid units; the shell-clearance check applies the measured vertical scale."""
import json
import sys
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
BUILD = '13699633'
NATIVE_KM = .03
LEVELS = (0, .5, 1, 2, 4, 8, 16, 32, 64, 128)
MIN_FILL = float(__import__('os').environ.get('BOX_MIN_FILL', .75))
MIN_CELLS = 4
MAX_DEPTH = 5


def load_grid(space):
    folder = ROOT / 'assets/maps' / BUILD / space
    meta = json.loads((folder / 'manifest.json').read_text(encoding='utf8'))['decoded_grid']
    n, t = meta['header_low16'], meta['header_high16']
    raw = np.fromfile(folder / 'heights.f32', dtype='<f4').reshape(meta['height'], meta['width'])
    inner = t - 3
    grid = raw.reshape(n, t, n, t)[:, 3:3 + inner, :, 3:3 + inner].reshape(n * inner, n * inner)
    return grid, 100 / inner, n * 50.


def rectangles(mask, depth=0):
    """Oriented rectangles (cell units) covering a single connected mask."""
    ys, xs = np.nonzero(mask)
    if len(xs) < MIN_CELLS:
        if not len(xs):
            return []
        pts = np.stack([xs, ys], 1).astype(np.float32)
        return [cv2.minAreaRect(pts)]
    pts = np.stack([xs, ys], 1).astype(np.float32)
    rect = cv2.minAreaRect(pts)
    (w, h) = rect[1]
    area = max((w + 1) * (h + 1), 1)
    if len(xs) / area >= MIN_FILL or depth >= MAX_DEPTH:
        return [rect]
    # split along the long axis through the centroid
    angle = np.radians(rect[2] + (0 if w >= h else 90))
    axis = np.array([np.cos(angle), np.sin(angle)])
    proj = (pts - pts.mean(0)) @ axis
    out = []
    for part in (proj < 0, proj >= 0):
        sub = np.zeros_like(mask)
        sub[ys[part], xs[part]] = True
        count, labels = cv2.connectedComponents(sub.astype(np.uint8), connectivity=8)
        for k in range(1, count):
            out += rectangles(labels == k, depth + 1)
    return out


def build(space, playable_half_km=None):
    grid, cell, half = load_grid(space)
    land = grid > 0
    count, islands = cv2.connectedComponents(land.astype(np.uint8), connectivity=8)
    boxes = []
    for island in range(1, count):
        region = islands == island
        peak = float(grid[region].max())
        levels = [l for l in LEVELS if l < peak]
        for i, floor in enumerate(levels):
            top = levels[i + 1] if i + 1 < len(levels) else peak
            above = region & (grid > floor)
            n, parts = cv2.connectedComponents(above.astype(np.uint8), connectivity=8)
            for p in range(1, n):
                part = parts == p
                part_top = min(top, float(grid[part].max()))
                for (cx, cy), (w, h), ang in rectangles(part):
                    # cell (col, row) -> native: col -> x, row -> z (row index grows north)
                    x = (cx + .5) * cell - half
                    z = (cy + .5) * cell - half
                    boxes.append({'island': int(island), 'layer': i,
                                  'x': round(x * NATIVE_KM, 4), 'n': round(z * NATIVE_KM, 4),
                                  'halfLengthKm': round((w + 1) * cell * NATIVE_KM / 2, 4),
                                  'halfWidthKm': round((h + 1) * cell * NATIVE_KM / 2, 4),
                                  # minAreaRect angle is measured in (col, row) = (east, north) space
                                  'angleDeg': round(float(ang), 3),
                                  'topRaw': round(part_top, 3)})
    return {'schema': 1, 'build': BUILD, 'space': space, 'frame': 'centered_east_north_km',
            'height_units': 'raw_grid', 'levels_raw': list(LEVELS), 'min_fill': MIN_FILL,
            'cell_km': cell * NATIVE_KM, 'islands': int(count - 1), 'boxes': boxes}


def coverage_check(space, model):
    """Box stack must never lie below the terrain: report the worst underestimate on land cells."""
    grid, cell, half = load_grid(space)
    top = np.full(grid.shape, -np.inf)
    rows, cols = np.mgrid[0:grid.shape[0], 0:grid.shape[1]]
    for b in model['boxes']:
        cx = (b['x'] / NATIVE_KM + half) / cell - .5
        cy = (b['n'] / NATIVE_KM + half) / cell - .5
        a = np.radians(b['angleDeg'])
        hl = b['halfLengthKm'] / NATIVE_KM / cell
        hw = b['halfWidthKm'] / NATIVE_KM / cell
        r0, r1 = int(max(0, cy - hl - hw - 2)), int(min(grid.shape[0], cy + hl + hw + 3))
        c0, c1 = int(max(0, cx - hl - hw - 2)), int(min(grid.shape[1], cx + hl + hw + 3))
        dx = cols[r0:r1, c0:c1] - cx
        dy = rows[r0:r1, c0:c1] - cy
        u = dx * np.cos(a) + dy * np.sin(a)
        v = -dx * np.sin(a) + dy * np.cos(a)
        inside = (np.abs(u) <= hl + .5) & (np.abs(v) <= hw + .5)
        view = top[r0:r1, c0:c1]
        view[inside] = np.maximum(view[inside], b['topRaw'])
    land = grid > 0
    gap = grid[land] - top[land]
    return {'land_cells': int(land.sum()), 'uncovered_cells': int(np.isneginf(top[land]).sum()),
            'max_underestimate_raw': float(np.max(gap[np.isfinite(gap)])) if np.isfinite(gap).any() else None,
            'box_area_over_land_area': float(np.isfinite(top).sum() / max(1, land.sum()))}


def main():
    spaces = sys.argv[1:]
    for space in spaces:
        model = build(space)
        model['coverage'] = coverage_check(space, model)
        target = ROOT / 'assets/maps' / BUILD / space / 'terrain-boxes.json'
        target.write_text(json.dumps(model, separators=(',', ':')), encoding='utf8')
        print(space, 'islands', model['islands'], 'boxes', len(model['boxes']), 'coverage', model['coverage'],
              'bytes', target.stat().st_size)


if __name__ == '__main__':
    main()
