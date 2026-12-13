import sys
from pathlib import Path
import numpy as np
from PIL import Image, ImageOps
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from wows_autopilot.vision import PortReader
r=PortReader()
for name in ('start','throttle-full','hydro-active','rudder-port','stopped'):
 im=Image.open(ROOT/'evidence/training'/f'{name}.png').convert('RGB').crop((388,1185,480,1344))
 rows,_=r.engine(np.asarray(im))
 for bounds,text,score in rows or []:
  if 'k' not in text.lower():continue
  x0=min(p[0] for p in bounds);y0=min(p[1] for p in bounds);x1=max(p[0] for p in bounds);y1=max(p[1] for p in bounds)
  for pad in (4,6,8):
   pic=im.crop((max(0,x0-pad),max(0,y0-pad),min(im.width,x1+pad),min(im.height,y1+pad)))
   pic=ImageOps.invert(pic.convert('L')).convert('RGB')
   out,_=r.numeric_engine(np.asarray(pic))
   print(name,pad,[(v[1],round(float(v[2]),3)) for v in out or []])
