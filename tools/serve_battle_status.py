import ipaddress
"""Serve the fixed, read-only battle status page on localhost; no control endpoint."""
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from pathlib import Path
import argparse
import json
import re
from functools import lru_cache
from datetime import datetime,timezone
from threading import Lock
from urllib.parse import urlsplit,parse_qs
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from wows_autopilot.map_visualization import MapVisualizationAssets
from wows_autopilot.ship_names import decorate_frame
from wows_autopilot.runtime_paths import replay_directory
from wows_autopilot.sandbox_replay_codec import ReplayArchive,_apply,SUFFIXES,REPLAY_NAMES
MAPS=MapVisualizationAssets(ROOT)


class LiveZoneDisplay:
    """Reconstruct missing zones using the displayed source frame and its bound replay."""
    def __init__(self):
        self.lock=Lock()
        self.capture=None
        self.offset=0
        self.recent={}

    def enrich(self,status):
        sandbox=status.get('sandbox') or {}
        zones=sandbox.get('capture_zones') or []
        capture=status.get('capture_id','')
        if (not zones or all('radius_km' in z for z in zones) or
                not re.fullmatch(r'asymmetric-battle-[A-Za-z0-9_-]+',capture)):return
        frame_id=status.get('source_frame')
        folder=ROOT/'evidence/telemetry/trials'/capture
        sidecar=folder/'capture-zones.json'
        if sidecar.is_file():
            report=zone_rows(sidecar,sidecar.stat().st_mtime_ns)
            if report.get('capture_id')==capture and str(frame_id) in report['by_frame']:
                sandbox['capture_zones']=report['by_frame'][str(frame_id)]
                return
        if status.get('state')!='running' or type(frame_id) is not int:return
        from wows_autopilot.capture_zones import LiveZones,capture_zones
        from wows_autopilot.static_map_dimensions import load_default_static_maps
        from wows_autopilot.world_state import WorldBuilder
        with self.lock:
            if capture!=self.capture:
                bound=json.loads((folder/'asymmetric-bind-frame.json').read_text(encoding='utf8'))
                if bound['probe_sampling']['capture_limits']['id']!=capture:return
                builder=WorldBuilder(static_maps=load_default_static_maps())
                self.world=builder.build(bound,datetime.fromisoformat(bound['utc']).replace(tzinfo=timezone.utc))
                binding=json.loads((ROOT/'evidence/live-window.json').read_text(encoding='utf8'))
                self.replay=LiveZones(Path(binding['executable']).parents[3]/'replays')
                self.capture=capture
                self.offset=0
                self.recent={}
            if self.world.map_name!=(sandbox.get('map') or {}).get('name'):return
            with (folder/'director-frames.jsonl').open('rb') as source:
                source.seek(self.offset)
                while frame_id not in self.recent:
                    line=source.readline()
                    if not line.endswith(b'\n'):return
                    row=json.loads(line)
                    if row['sequence']>frame_id:return
                    self.offset=source.tell()
                    if row['probe_sampling']['capture_limits']['id']!=capture:return
                    self.recent[row['sequence']]=row
                    if len(self.recent)>8:del self.recent[next(iter(self.recent))]
            row=self.recent[frame_id]
            timeline=self.replay.update(row)
            if timeline:
                rebuilt=capture_zones(row,self.world,timeline)
                if [z['id'] for z in rebuilt]==[z['id'] for z in zones]:
                    sandbox['capture_zones']=rebuilt


LIVE_ZONES=LiveZoneDisplay()

def case_review(folder):
    path=folder/'case-review.json'
    if not path.is_file():return None
    review=json.loads(path.read_text(encoding='utf8'))
    return review if review.get('capture_id')==folder.name else None


NUMBER=rb'(-?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?)'
TIMELINE_OPS={'shot_input':'shot','consumable_key':'consumable','secondary_lock':'secondary'}


def timeline_row(line):
    """Cheap per-frame summary for the scrubber: clock, own HP, sunk count, discrete inputs."""
    head=line[:4096]
    def number(key):
        found=re.search(rb'"'+key+rb'"\s*:\s*'+NUMBER,head)
        return float(found[1]) if found else None
    events=[]
    at=line.rfind(b'"operations"')
    if at>=0:
        tail=line[at:]
        for kind,label in TIMELINE_OPS.items():
            if b'"'+kind.encode()+b'"' in tail:events.append(label)
    return {'t':number(b'game_clock'),'hp':number(b'own_hp'),'sunk':line.count(b'"alive": false'),'ev':events}


def frame_index(path, size, modified):
    offsets, sequences, _ = scan_frames(path, size, modified)
    return offsets, sequences


@lru_cache(maxsize=8)
def scan_frames(path, size, modified):
    offsets, sequences, summary = [], [], []
    with path.open('rb') as source:
        while source.tell() < size:
            offset = source.tell()
            line = source.readline()
            if not line.endswith(b'\n') or not line.strip():
                continue
            sequence = re.search(rb'"source_frame"\s*:\s*(\d+)', line[:2048])
            offsets.append(offset)
            sequences.append(int(sequence[1]) if sequence else json.loads(line).get('source_frame'))
            summary.append(timeline_row(line))
    return offsets, sequences, summary


def trials():
    return ROOT/'evidence/telemetry/trials'


def replay_path(capture):
    TRIALS=trials()
    store=replay_directory()
    if store and re.fullmatch(r'asymmetric-battle-\d{8}T\d{6,}Z',capture):
        for suffix in SUFFIXES:
            archived=store/(capture+suffix)
            if archived.is_file() and not archived.is_symlink():return archived
    for path in (*(TRIALS/capture/name for name in REPLAY_NAMES),TRIALS/capture/'battle-sandbox.jsonl',
                 ROOT/'output'/('sandbox-replay-'+capture+'.jsonl')):
        if path.is_file():return path
    return None


@lru_cache(maxsize=3)
def load_archive(path,size,modified):
    archive=ReplayArchive(path)
    timeline=[];dead=set();state=None
    for raw in archive.lines:
        state=_apply(state,json.loads(raw))
        sandbox=state.get('sandbox') if isinstance(state.get('sandbox'),dict) else {}
        dead.update(str(x.get('id')) for x in sandbox.get('ships') or () if isinstance(x,dict) and x.get('alive') is False)
        kinds={op.get('kind') for op in state.get('operations') or () if isinstance(op,dict)}
        timeline.append({'t':state.get('game_clock'),'hp':state.get('own_hp'),'sunk':len(dead),
                         'ev':[label for kind,label in TIMELINE_OPS.items() if kind in kinds]})
    archive.timeline=timeline
    return archive


def archive_for(path):
    stat=path.stat()
    return load_archive(path,stat.st_size,stat.st_mtime_ns)


def enrich_from_history(frame,archive,index):
    """Display-only: last-known heading/class for remembered contacts and final state of ships
    that left the visible list (sunk ships stop being reported a moment after sinking)."""
    sandbox=frame.get('sandbox')
    if not isinstance(sandbox,dict):return frame
    present={str(x.get('id')) for x in sandbox.get('ships') or () if isinstance(x,dict)}
    contacts=[]
    for contact in sandbox.get('last_seen') or ():
        if not isinstance(contact,dict) or str(contact.get('id')) in present:continue
        seen=archive.last_observation(contact.get('id'),index)
        if seen:
            contact.setdefault('heading',seen['heading']);contact.setdefault('kind',seen['kind'])
        contacts.append(contact)
    if 'last_seen' in sandbox:sandbox['last_seen']=contacts
    for row in sandbox.get('roster') or ():
        if not isinstance(row,dict) or str(row.get('id')) in present:continue
        seen=archive.last_observation(row.get('id'),index)
        if not seen:continue
        if archive.ever_dead(row.get('id'),index):row.setdefault('alive',False)
        row.setdefault('kind',seen['kind'])
        row.setdefault('last_position',{k:seen[k] for k in ('x','y','heading','at')})
    return frame


@lru_cache(maxsize=8)
def zone_rows(path, modified):
    return json.loads(path.read_text(encoding='utf8'))


def replay_data(capture,path,*,frames=None):
    folder=ROOT/'evidence/telemetry/trials'/capture
    if frames is None:
        with path.open(encoding='utf8') as source:
            frames=[json.loads(line) for line in source if line.strip()]
    sidecar=folder/'capture-zones.json'
    if sidecar.is_file():
        report=zone_rows(sidecar,sidecar.stat().st_mtime_ns)
        if report.get('capture_id')==capture:
            rows=report.get('by_frame',{})
            for frame in frames:
                zones=rows.get(str(frame.get('source_frame')))
                if zones is not None and isinstance(frame.get('sandbox'),dict):frame['sandbox']['capture_zones']=zones
    for frame in frames:decorate_frame(frame)
    return {'capture_id':capture,'frames':frames,'case_review':case_review(folder)}


class Handler(BaseHTTPRequestHandler):
    def send_data(self,data,kind='application/json; charset=utf-8'):
        self.send_response(200);self.send_header('Content-Type',kind);self.send_header('Cache-Control','no-store')
        self.send_header('Content-Length',str(len(data)));self.end_headers();self.wfile.write(data)

    def do_GET(self):
        if not peer_allowed(getattr(self,'client_address',('127.0.0.1',))[0]):
            self.send_error(403);return
        parsed=urlsplit(self.path);route=parsed.path;query=parse_qs(parsed.query)
        if route=='/view-version':
            version=(ROOT/'assets/battle-status.html').stat().st_mtime_ns
            self.send_data(json.dumps({'version':str(version)}).encode('utf8'));return
        if route=='/map':
            try:path=MAPS.image_path(query.get('name',[''])[0],layer=query.get('layer',['minimap'])[0])
            except (ValueError,OSError):self.send_error(400);return
            if path is None:self.send_error(404);return
            self.send_data(path.read_bytes(),'image/png');return
        if route=='/icon':
            name=query.get('name',[''])[0]
            if not re.fullmatch(r'icon_(?:(?:ally|enemy|white|division|sunk|enemy_sunk)_)?(?:destroyer|cruiser|battleship|aircarrier|submarine|auxiliary)',name):self.send_error(400);return
            path=ROOT/'assets/ui/13699633/gui/battle_hud/markers/ship'/(name+'.png')
            if not path.is_file():self.send_error(404);return
            self.send_data(path.read_bytes(),'image/png');return
        TRIALS=trials()
        if route=='/battles':
            names={p.parent.name for pattern in ('*/battle-sandbox.jsonl', *('*/'+name for name in REPLAY_NAMES)) for p in TRIALS.glob(pattern)}
            names.update(p.stem.removeprefix('sandbox-replay-') for p in (ROOT/'output').glob('sandbox-replay-*.jsonl'))
            store=replay_directory()
            if store:
                for suffix in SUFFIXES:
                    names.update(p.name.removesuffix(suffix) for p in store.glob('asymmetric-battle-*'+suffix)
                                 if p.is_file() and not p.is_symlink())
            entries=sorted(names,reverse=True)
            if query.get('annotated')==['1']:
                entries=[{'id':name,'case_title':(case_review(TRIALS/name) or {}).get('title')} for name in entries]
                entries.sort(key=lambda d:not bool(d['case_title']))
            self.send_data(json.dumps(entries,ensure_ascii=False).encode('utf8'));return
        if route=='/replay':
            capture=query.get('capture',[''])[0]
            if not re.fullmatch(r'[A-Za-z0-9_-]{1,120}',capture):self.send_error(400);return
            path=replay_path(capture)
            if path is None:self.send_error(404);return
            compact=path.name.endswith(SUFFIXES)
            if compact:
                archive=archive_for(path);count=len(archive)
                def frame_at(i):return replay_data(capture,path,frames=[enrich_from_history(archive.frame(i),archive,i)])['frames'][0]
            else:
                stat=path.stat();offsets,sequences,summary=scan_frames(path,stat.st_size,stat.st_mtime_ns);count=len(offsets)
                def frame_at(i):
                    with path.open('rb') as source:
                        source.seek(offsets[i])
                        return replay_data(capture,path,frames=[json.loads(source.readline())])['frames'][0]
            if 'frame' in query:
                index=query['frame'][0]
                if not re.fullmatch(r'[0-9]{1,9}',index) or int(index)>=count:self.send_error(400);return
                self.send_data(json.dumps(frame_at(int(index)),ensure_ascii=False).encode('utf8'));return
            if 'index' in query:
                data={'sequences':archive.sources if compact else sequences,'timeline':archive.timeline if compact else summary,
                      'case_review':case_review(TRIALS/capture),'storage':'compact-v2' if compact else 'plain-jsonl'}
                self.send_data(json.dumps(data,ensure_ascii=False).encode('utf8'));return
            if query.get('download')!=['1']:
                if not compact and path.stat().st_size>256*1024*1024:self.send_error(413);return
                data={'capture_id':capture,'frames':[frame_at(i) for i in range(count)],'case_review':case_review(TRIALS/capture)}
                self.send_data(json.dumps(data,ensure_ascii=False).encode('utf8'));return
            self.send_response(200)
            self.send_header('Content-Type','application/json; charset=utf-8')
            self.send_header('Content-Disposition','attachment; filename="battle-sandbox-replay.json"')
            self.end_headers()
            self.wfile.write(b'{"schema":1,"frames":[')
            for i in range(count):
                if i:self.wfile.write(b',')
                self.wfile.write(json.dumps(frame_at(i),ensure_ascii=False).encode('utf8'))
            self.wfile.write(b']}');return
        if route=='/status' and getattr(self.server,'guest_live',False):
            from http.client import HTTPConnection,HTTPException
            conn=HTTPConnection('wows-guest.mshome.net',8766,timeout=2)
            try:
                conn.request('GET','/status')
                response=conn.getresponse()
                data=response.read(8*1024*1024)
                if response.status!=200 or not isinstance(json.loads(data),dict):
                    raise ValueError('invalid guest status')
            except (OSError,HTTPException,ValueError):
                self.send_error(503,'Guest status unavailable')
                return
            finally:
                conn.close()
            self.send_data(data)
            return
        if route=='/':path=ROOT/'assets/battle-status.html';kind='text/html; charset=utf-8'
        elif route=='/status':path=ROOT/'output/live-battle-status.json';kind='application/json; charset=utf-8'
        else:self.send_error(404);return
        data=path.read_bytes() if path.exists() else json.dumps({'state':'waiting'}).encode()
        if route=='/status':
            status=json.loads(data)
            try:LIVE_ZONES.enrich(status)
            except (OSError,ValueError,KeyError,TypeError):pass
            decorate_frame(status)
            data=json.dumps(status,ensure_ascii=False).encode('utf8')
        self.send_data(data,kind)
    def log_message(self,*args):pass

def peer_allowed(address):
    # Read-only viewer; even when listening on a VM's network, answer only loopback/private peers.
    try:ip=ipaddress.ip_address(address.split('%')[0])
    except ValueError:return False
    if getattr(ip,'ipv4_mapped',None):ip=ip.ipv4_mapped
    return ip.is_loopback or (ip.is_private and not ip.is_unspecified)

if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--port',type=int,default=8766)
    parser.add_argument('--guest-live',action='store_true',help='Read live status from wows-guest and keep local archives')
    parser.add_argument('--listen',default='127.0.0.1',help='e.g. 0.0.0.0 inside a VM so the host can watch; only loopback/private peers are served')
    args=parser.parse_args()
    print(f'Read-only battle status: http://{args.listen}:{args.port}',flush=True)
    server=ThreadingHTTPServer((args.listen,args.port),Handler)
    server.guest_live=args.guest_live
    server.serve_forever()
