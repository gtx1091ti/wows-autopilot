import sys
from pathlib import Path
import numpy as np
from PIL import Image, ImageOps

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from wows_autopilot.vision import PortReader

reader = PortReader()
for name in ('start', 'hydro-active', 'stopped'):
    image = Image.open(ROOT / 'evidence/training' / (name + '.png')).convert('RGB')
    for field, box in {'hp': (188, 1105, 331, 1145), 'time': (2267, 3, 2341, 45),
                       'speed': (391, 1190, 477, 1340)}.items():
        crop = image.crop(box)
        arr = np.asarray(crop)
        variants = {'rgb': crop}
        for threshold in (160, 200, 230, 245):
            mask = np.max(arr, axis=2) > threshold
            # Bound the text tightly but preserve a uniform margin for the recognizer.
            ys, xs = np.where(mask)
            if len(xs):
                bw = Image.fromarray(np.uint8(mask) * 255).crop((xs.min(), ys.min(), xs.max()+1, ys.max()+1))
                variants[str(threshold)] = ImageOps.expand(bw, border=5, fill=0).convert('RGB')
        for variant, frame in variants.items():
            rows, _ = reader.numeric_engine(np.asarray(frame))
            print(name, field, variant, [(r[1], round(float(r[2]), 3)) for r in rows or []])
