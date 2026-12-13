import sys
from pathlib import Path
import numpy as np
from PIL import Image, ImageOps
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from wows_autopilot.vision import PortReader
r=PortReader()
for name in ('start','hydro-active','stopped'):
 im=Image.open(ROOT/'evidence/training'/f'{name}.png').convert('RGB')
 for field,box in {'current':(192,1113,257,1140),'maximum':(264,1113,324,1140)}.items():
  a=np.asarray(im.crop(box))
  for ch in (0,1,2):
   for inv in (False,True):
    pic=Image.fromarray(a[:,:,ch]);pic=ImageOps.invert(pic) if inv else pic
    rows,_=r.numeric_engine(np.asarray(pic.convert('RGB')))
    print(name,field,ch,inv,[(v[1],round(float(v[2]),3)) for v in rows or []])
