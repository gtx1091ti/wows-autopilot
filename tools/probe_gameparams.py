import sys,zlib,pickletools,collections
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT));sys.path.insert(0,'D:/code/wows_battle_intel')
from client_resources import Resources
from extract_arena_assets import inflate
r=Resources('D:/Games/World_of_Warships','13699633','system_data')
raw=inflate(r.read('content/GameParams.data'))
d=zlib.decompressobj();payload=d.decompress(raw[::-1],256*1024*1024)
if not d.eof:raise ValueError('oversized or truncated GameParams')
out=ROOT/'assets/parameters/13699633';out.mkdir(parents=True,exist_ok=True)
(out/'GameParams.pickle').write_bytes(payload)
globals=collections.Counter(arg for op,arg,pos in pickletools.genops(payload) if op.name=='GLOBAL')
print('bytes',len(payload),'globals',globals)
