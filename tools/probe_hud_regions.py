import sys
from pathlib import Path
import numpy as np
from PIL import Image, ImageOps
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from wows_autopilot.vision import PortReader
r=PortReader()
for name in ('start','throttle-full','hydro-active','rudder-port','stopped'):
    im=Image.open(ROOT/'evidence/training'/f'{name}.png').convert('RGB')
    for field,box in {'hp_current':(192,1113,257,1140),'hp_max':(264,1113,324,1140),'time':(2272,8,2335,41)}.items():
        a=im.crop(box)
        for factor in (1,2,3):
            pic=a.resize((a.width*factor,a.height*factor))
            rows,_=r.numeric_engine(np.asarray(pic))
            print(name,field,factor,[(v[1],round(float(v[2]),3)) for v in rows or []])
