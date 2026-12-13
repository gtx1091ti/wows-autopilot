"""Compare inserted startup commands and observed controls without imputing human input."""
import argparse,json,sys,math
from collections import Counter,defaultdict
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from wows_autopilot.control_rollout import Controls


def audit(folder):
    by_seq=defaultdict(list)
    focus=[];last=None;acks=Counter();keys=Counter()
    with (folder/'director-training.jsonl').open('rb') as stream:
        for line in stream:
            if not line.endswith(b'\n'):continue
            e=json.loads(line)
            if e.get('kind')=='support_acknowledgment' and e['action']['kind']=='secondary_lock':
                acks['confirmed' if e['confirmed'] else 'not_confirmed']+=1
            if e.get('kind') in ('input_focus_wait','input_focus_resumed','input_owner_released','input_owner_returned','departure_activation'):
                focus.append(dict(event=e['kind'],at_or_after_frame=e.get('source_frame') or last))
            r=e.get('receipt') or {}
            last=e.get('source_frame') or e.get('observed_sequence') or r.get('observed_sequence') or last
            if r.get('input_inserted') and r.get('kind')=='navigation_key':
                by_seq[r['observed_sequence']].append(r)
    pending=None;misses=0
    result=dict(capture=folder.name,focus_events=focus,secondary_acks=acks,first_w=None,
                first_nonzero=None,first_full=None,first_activation_candidate=None,
                note='A nonzero telegraph does not prove automation. Candidate uses observed inputs; no window operation.')
    anchor=None
    with (folder/'director-frames.jsonl').open('rb') as fp:
        for l in fp:
            f=json.loads(l)
            g=f['components']['global'];seq=f['sequence'];now=f['game_clock']
            controls={row['data']['type']:row['data'] for row in g.get('cruise',[])}
            if not {0,1}<=controls.keys():continue
            tele=controls[0];rud=controls[1];c=Controls(tele['state'],rud['state'])
            cam=g['camera'][0]['data']
            stamp=dict(frame=seq,t=now,battle_time=g['battleTimer'][0]['data']['battleTime'])
            if anchor is None:anchor=cam['yaw']
            if c.telegraph!=0 and not result['first_nonzero']:
                result['first_nonzero']=dict(stamp,gear=c.telegraph)
                result['insertions_before_response']=dict(keys)
            if c.telegraph==4:
                result['first_full']=stamp
                break
            if result['first_nonzero']:continue
            if abs((cam['yaw']-anchor+math.pi)%(2*math.pi)-math.pi)>.05:
                result.setdefault('camera_changed',stamp)
            jammed=[name for name,row in [('telegraph',tele),('rudder',rud)] if row.get('jammed')]
            if pending and not jammed and seq>pending['frame']:
                pending['observations']+=1
                # A receipt can post after the source frame's clock. Once
                # superseded, the old pulse must not be submitted again.
                if pending['observations']>=3 and now-pending['sent']>=1.5:
                    misses+=1;pending=None
            if (misses>=2 and not result['first_activation_candidate'] and
                    not jammed and abs(tele['value'])<.5 and cam['isAnimating'] is False and cam['observing'] is False
                    and cam['isTactical'] is False and cam.get('observedShipId')==f['own_ship']['status']['vehicle_id']):
                result['first_activation_candidate']=dict(stamp,misses=misses)
            for r in by_seq[seq]:
                keys[r['key']]+=1
                if r['key']=='w':
                    if result['first_w'] is None:result['first_w']=dict(stamp,sent=r['now_game'])
                    pending=dict(frame=seq,sent=r['now_game'],observations=0)
    return result


if __name__=='__main__':
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('folders',nargs='+',type=Path);ap.add_argument('--output',type=Path,required=True)
    args=ap.parse_args()
    results=[audit(f) for f in args.folders]
    args.output.write_text(json.dumps(results,indent=2),encoding='utf8')
    for r in results:print(r['capture'],r['first_w'],r['first_nonzero'],r['first_activation_candidate'])

