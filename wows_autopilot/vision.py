"""Local, region-based port perception. Does not capture or control Windows.

Reads frames supplied by the capture adapter. Recognized fields are evidence,
not permission to queue; battle perception is deliberately not fabricated.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import time
from pathlib import Path


REGIONS = {
    'mode': (1400, 0, 1660, 78),
    'ship': (2120, 120, 2550, 197),
    'port_daily': (0, 535, 320, 625),
    'daily_panel': (25, 270, 390, 480),
    'return_port': (45, 18, 150, 48),
    'daily_amount': (47, 315, 200, 341),
    'threshold_1': (63, 425, 114, 451),
    'threshold_2': (155, 425, 216, 451),
    'threshold_3': (288, 425, 349, 451),
    'next_box_remaining': (114, 579, 179, 610),
}


def hud_box(box, size, anchor):
    # Reference UI layout. Keep shapes square and anchor each panel separately.
    w,h=size
    scale=h/1440
    shift=(w-2560*scale)*anchor
    return tuple(round(v*scale+(shift if i%2==0 else 0)) for i,v in enumerate(box))


def normalize(text):
    return re.sub(r'\s+', '', text)


def character_mean_score(text, raw_score):
    # Pinned RapidOCR 1.2.3 CTCLabelDecode appends 1e-50 before averaging.
    # Undo that length-dependent zero bias; retain raw score in the audit output.
    # This is a model score, NOT a calibrated probability of correctness.
    return min(1.0, float(raw_score) * (len(text) + 1) / len(text)) if text else 0.0


def parse_port(regions, min_confidence=.90):
    def accepted(name):
        return [row for row in regions.get(name, []) if row['confidence'] >= min_confidence]
    mode_text = ''.join(normalize(v['text']) for v in accepted('mode'))
    ship_text = ''.join(normalize(v['text']) for v in accepted('ship'))
    return_text = ''.join(normalize(v['text']) for v in accepted('return_port'))
    panel = accepted('daily_panel')
    panel_text = ''.join(normalize(v['text']) for v in panel)
    port_text = ''.join(normalize(v['text']) for v in accepted('port_daily'))
    result = {'phase': 'unknown', 'ship': None, 'mode': None, 'daily_xp': None,
              'daily_goal': None, 'daily_thresholds': [], 'next_box_remaining': None,
              'daily_period': None, 'completion_verified': False, 'issues': []}
    def integer_region(name):
        rows = accepted(name)
        if len(rows) != 1:
            return None
        text = re.sub(r'[☆★✩✰*]$', '', normalize(rows[0]['text']))
        # XP is an integer; only correctly grouped thousands separators accepted.
        if not re.fullmatch(r'\d+|\d{1,3}(?:[.,，]\d{3})+', text):
            return None
        return int(re.sub(r'[.,，]', '', text))
    if '非对称战斗' in mode_text:
        result['mode'] = 'asymmetric'
    if '施里芬' in ship_text:
        result['ship'] = 'Schlieffen'
    if result['mode'] and result['ship']:
        result['phase'] = 'port'
    # Sidebar remaining XP is only the NEXT milestone, never the third-box total.
    if '补给箱' in port_text:
        result['next_box_remaining'] = integer_region('next_box_remaining')
    if '返回港口' in return_text and '每日补给箱' in panel_text:
        result['phase'] = 'daily_panel'
        result['daily_xp'] = integer_region('daily_amount')
        ordered = [integer_region(f'threshold_{i}') for i in range(1, 4)]
        if all(v is not None for v in ordered) and 0 < ordered[0] < ordered[1] < ordered[2]:
            result['daily_thresholds'] = ordered
            result['daily_goal'] = ordered[-1]
        if result['daily_xp'] is None or result['daily_goal'] is None:
            result['issues'].append('daily panel not completely recognized')
        else:
            result['completion_verified'] = result['daily_xp'] >= result['daily_goal']
    if result['phase'] == 'unknown':
        result['issues'].append('no supported scene recognized')
    # Server day has not been inferred from PC date, OCR engine confidence, or cached totals.
    result['issues'].append('server daily period not yet observed')
    return result


class PortReader:
    def __init__(self):
        from importlib.metadata import version
        from rapidocr_onnxruntime import RapidOCR
        if version('rapidocr_onnxruntime') != '1.2.3':
            raise RuntimeError('OCR score adapter requires pinned rapidocr_onnxruntime 1.2.3')
        self.engine = RapidOCR(use_angle_cls=False)
        self.numeric_engine = RapidOCR(use_angle_cls=False, use_text_det=False)
        original = self.numeric_engine.text_recognizer.postprocess_op
        self.numeric_engine.text_recognizer.postprocess_op = NumericDecoder(original.character)

    def read(self, path: Path):
        import numpy as np
        from PIL import Image
        start = time.perf_counter()
        frame = Image.open(path).convert('RGB')
        width, height = frame.size
        regions = {}
        for name, box in REGIONS.items():
            anchor={'mode':.5,'ship':1}.get(name,0)
            scaled=hud_box(box,frame.size,anchor)
            crop = frame.crop(scaled)
            # Match this version's PIL-based LoadImage path: RGB, not BGR.
            numeric = name in ('daily_amount', 'next_box_remaining') or name.startswith('threshold_')
            rows, _ = (self.numeric_engine if numeric else self.engine)(np.asarray(crop))
            values = []
            for bounds, text, confidence in rows or []:
                center = [sum(p[0] for p in bounds) / 4 + scaled[0], sum(p[1] for p in bounds) / 4 + scaled[1]]
                values.append({'text': text, 'confidence': float(confidence) if numeric else character_mean_score(text, confidence),
                               'raw_model_score': float(confidence),
                               'score_kind': 'minimum_digit_score' if numeric else 'mean_character_score',
                               'center': [(center[0]-width*anchor)*1440/height+2560*anchor, center[1]*1440/height]})
            regions[name] = values
        return {'source': 'local_ocr_actual_frame', 'frame_sha256': hashlib.sha256(path.read_bytes()).hexdigest(),
                'frame_size': [width, height], 'processing_ms': (time.perf_counter() - start) * 1000,
                'regions': regions, 'parsed': parse_port(regions), 'live_inputs_sent': 0}


class NumericDecoder:
    """CTC text unchanged; score only numeric glyphs, excluding decorative stars.

Rejects low-confidence digits rather than letting confident spaces mask them.
Non-digit letters stay in text and are rejected by the integer grammar.
"""
    def __init__(self, characters):
        self.characters = characters

    def __call__(self, predictions):
        indices = predictions.argmax(axis=2)
        probabilities = predictions.max(axis=2)
        result = []
        for ids, scores in zip(indices, probabilities):
            chars, digit_scores = [], []
            previous = None
            for identity, score in zip(ids, scores):
                if identity != 0 and identity != previous:
                    char = self.characters[int(identity)]
                    chars.append(char)
                    if char in '0123456789':
                        digit_scores.append(float(score))
                previous = identity
            result.append((''.join(chars), min(digit_scores) if digit_scores else 0.0))
        return result


def main():
    parser = argparse.ArgumentParser(description='Read saved game frames locally; sends no input')
    parser.add_argument('image', type=Path)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    result = PortReader().read(args.image)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
