"""Initial battle HUD reader, calibrated to the recorded 2560x1440 layout.

Does not infer hidden positions or fill missing combat data with defaults.
"""
import json
import re
import time
from pathlib import Path

from .vision import PortReader, character_mean_score, hud_box


class BattleHudReader:
    def __init__(self):
        self.ocr = PortReader()

    def read(self, path):
        import numpy as np
        from PIL import Image, ImageOps
        start = time.perf_counter()
        image = Image.open(path).convert('RGB')
        def crop_panel(box):
            centre=(box[0]+box[2])/2
            anchor=0 if centre<640 else 1 if centre>1920 else .5
            panel=image.crop(hud_box(box,image.size,anchor))
            return panel.resize((box[2]-box[0],box[3]-box[1]),Image.Resampling.LANCZOS)
        def region(box, numeric=True, channel=None, invert=False):
            crop = crop_panel(box)
            if channel is not None:
                crop = Image.fromarray(np.asarray(crop)[:, :, channel]).convert('RGB')
            if invert:
                crop = ImageOps.invert(crop)
            rows, _ = (self.ocr.numeric_engine if numeric else self.ocr.engine)(np.asarray(crop))
            return [{'text': text, 'score': float(score) if numeric else character_mean_score(text, score)}
                    for _, text, score in rows or []]
        raw = {
            'hp_current': region((192, 1113, 257, 1140), channel=0),
            'hp_max': region((264, 1113, 324, 1140), channel=1, invert=True),
            'speed': [],
            'time': region((2272, 8, 2335, 41)),
            'hydro_charges': region((1602, 1324, 1620, 1349)),
        }
        # Speed text moves vertically as the ship accelerates. Locate the line,
        # then recognize with padding; tight detector crops were clipping glyphs.
        speed_crop = crop_panel((388, 1185, 480, 1344))
        rows, _ = self.ocr.engine(np.asarray(speed_crop))
        for bounds, text, score in rows or []:
            if not re.search(r'kts', text, re.I):
                continue
            for padding in (4, 8):
                box = (max(0, min(p[0] for p in bounds)-padding),
                       max(0, min(p[1] for p in bounds)-padding),
                       min(speed_crop.width, max(p[0] for p in bounds)+padding),
                       min(speed_crop.height, max(p[1] for p in bounds)+padding))
                crop = ImageOps.invert(speed_crop.crop(box).convert('L')).convert('RGB')
                candidates, _ = self.ocr.numeric_engine(np.asarray(crop))
                raw['speed'].extend({'text': t, 'score': float(s), 'padding': padding}
                                    for _, t, s in candidates or [])
        parsed = {'hp': None, 'max_hp': None, 'speed_knots': None, 'time_remaining_seconds': None,
                  'hydro_charges': None, 'hydro_active_candidate': None,
                  'desired_rudder_candidate': None, 'battle_ready': False}
        def integer_field(name):
            values = {int(t) for row in raw[name] if row['score'] >= .9
                      and (t := re.sub(r'\s+', '', row['text'])).isdigit()}
            return values.pop() if len(values) == 1 else None
        hp, maximum = integer_field('hp_current'), integer_field('hp_max')
        if hp is not None and maximum is not None and 0 <= hp <= maximum <= 200000:
            parsed['hp'], parsed['max_hp'] = hp, maximum
        speeds = set()
        for row in raw['speed']:
            match = re.fullmatch(r'(-?\d+(?:\.\d+)?)\s*kts', row['text'], re.IGNORECASE)
            if match and row['score'] >= .9 and -30 <= float(match[1]) <= 80:
                speeds.add(float(match[1]))
        if len(speeds) == 1:
            parsed['speed_knots'] = speeds.pop()
        for row in raw['time']:
            match = re.fullmatch(r'(\d{1,2}):(\d{2})', row['text'])
            if match and row['score'] >= .9 and int(match[2]) < 60:
                parsed['time_remaining_seconds'] = int(match[1]) * 60 + int(match[2])
        for row in raw['hydro_charges']:
            if row['text'].isdigit() and row['score'] >= .9 and int(row['text']) <= 9:
                parsed['hydro_charges'] = int(row['text'])
        def green_fraction(box):
            a = np.asarray(crop_panel(box)).astype('int16')
            return float(((a[:, :, 1] > 100) & (a[:, :, 1] > a[:, :, 0] * 1.35) &
                          (a[:, :, 1] > a[:, :, 2] * 1.1)).mean())
        raw['hydro_green_fraction'] = green_fraction((1543, 1324, 1618, 1400))
        # Color evidence is a candidate until correlated with cooldown/charges over time.
        if parsed['hp'] is not None and parsed['time_remaining_seconds'] is not None:
            parsed['hydro_active_candidate'] = raw['hydro_green_fraction'] > .45
        raw['rudder_left_green'] = green_fraction((1121, 1050, 1146, 1077))
        raw['rudder_right_green'] = green_fraction((1414, 1050, 1438, 1077))
        if raw['rudder_left_green'] > .35 and raw['rudder_right_green'] < .1:
            parsed['desired_rudder_candidate'] = 'port'
        elif raw['rudder_right_green'] > .35 and raw['rudder_left_green'] < .1:
            parsed['desired_rudder_candidate'] = 'starboard'
        hud_present = parsed['hp'] is not None and parsed['time_remaining_seconds'] is not None
        parsed['hud_present'] = hud_present
        targets = self.read_targets(image) if hud_present else []
        return {'source': 'saved_training_frame', 'file': str(path), 'parsed': parsed, 'raw': raw,
                'targets': targets,
                'processing_ms': (time.perf_counter() - start) * 1000,
                'remaining_missing': ['target_detection', 'ship_heading', 'map_coordinates',
                                      'firing_solution', 'consumable_readiness_confirmation']}

    def read_targets(self, image):
        import cv2
        import numpy as np
        # Detect red health-bar rectangles only in the world-view area. Map/roster
        # icons are excluded. A red rectangle alone never becomes a valid target.
        offset_x, offset_y = 400, 120
        array = np.asarray(image.crop((400, 120, 1940, 1100))).astype('int16')
        mask = ((array[:,:,0] > 165) & (array[:,:,0] > array[:,:,1]*1.45) &
                (array[:,:,0] > array[:,:,2]*1.6) & (array[:,:,1] < 160)).astype('uint8')*255
        mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((2,7), dtype='uint8'))
        count, labels, stats, centers = cv2.connectedComponentsWithStats(mask)
        targets = []
        for x, y, w, h, area in stats[1:]:
            if not 45 <= w <= 210 or not 9 <= h <= 25 or area/(w*h) < .45:
                continue
            x, y, w, h = int(x+offset_x), int(y+offset_y), int(w), int(h)
            # Current HP fill can shrink, so search a wider, centered OCR region.
            left, right = max(400, x-5), min(1940, x+max(w,125)+5)
            hp_image = image.crop((left,y-4,right,y+h+4))
            rows, _ = self.ocr.numeric_engine(np.asarray(hp_image))
            valid = []
            for _, text, score in rows or []:
                match = re.fullmatch(r'(\d+)/(\d+)', re.sub(r'\s+', '', text))
                if match and float(score) >= .9:
                    hp, maximum = map(int,match.groups())
                    if 0 < hp <= maximum <= 200000:
                        valid.append((hp,maximum))
            if len(valid) != 1:
                continue
            distance_image = image.crop((left,y+h-1,right,y+h+28))
            rows, _ = self.ocr.numeric_engine(np.asarray(distance_image))
            distances=[]
            for _,text,score in rows or []:
                match = re.fullmatch(r'(\d+(?:\.\d+)?)\s*(?:公里|km)',text,re.I)
                if match and float(score)>=.9 and 0<float(match[1])<60:
                    distances.append(float(match[1]))
            if len(distances)!=1:
                continue
            targets.append({'health_bar': [x,y,w,h], 'marker_click': [x+w/2,y+h/2],
                            'hp':valid[0][0], 'max_hp':valid[0][1], 'distance_km':distances[0],
                            'identity': None, 'ship_kind': None, 'priority_lock_verified': False,
                            'evidence': 'red_health_bar_plus_valid_hp_and_distance'})
        return targets


if __name__ == '__main__':
    import sys
    reader = BattleHudReader()
    results = [reader.read(Path(p)) for p in sys.argv[1:]]
    print(json.dumps(results, ensure_ascii=False, indent=2))
