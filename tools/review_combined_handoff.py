"""Audit native lock, acquired route and rebuilt motion history in a live handoff."""
import argparse,json,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from wows_autopilot.main_lock_decoder import load_reviewed_main_lock


def read(path):return json.loads(path.read_text(encoding='utf-8'))
def lines(path):return [json.loads(s) for s in path.read_text(encoding='utf-8').splitlines()]


def main():
    parser=argparse.ArgumentParser();parser.add_argument('capture');parser.add_argument('--run-name',default='handoff-nav');args=parser.parse_args()
    for value in (args.capture,args.run_name):
        if not value or any(c not in 'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_' for c in value):raise ValueError('invalid evidence name')
    folder=ROOT/'evidence/telemetry/trials'/args.capture
    summary=read(folder/(args.run_name+'-summary.json'));base=read(folder/'combined-runtime-review.json')
    assert base['capture_id']==args.capture and all(base['current_sources_match_live_trial'].values())
    selected=summary['target_handoff_schedule'];assert len(selected)==2 and selected[0]!=selected[1]
    assert [s['target_id'] for s in summary['shots']]==selected
    events=lines(folder/(args.run_name+'.jsonl'));frames={f['sequence']:f for f in lines(folder/'frames.jsonl')}
    request=next(i for i,e in enumerate(events) if e['kind']=='global_handoff_requested')
    start=next(i for i in range(request+1,len(events)) if events[i]['kind']=='camera_phase' and
               events[i]['phase']=='acquire' and events[i]['target_id']==selected[1])
    locked=next(i for i in range(start+1,len(events)) if events[i]['kind']=='camera_phase' and
                events[i]['phase']=='aim' and events[i]['target_id']==selected[1])
    routes=[e['route'] for e in events[start:locked] if e['kind']=='acquisition']
    expected=('zoom_out','track_wide','zoom_in_after_wide_trajectory');cursor=0
    for route in routes:
        if cursor<len(expected) and route==expected[cursor]:cursor+=1
    assert cursor==len(expected),routes
    decoder=load_reviewed_main_lock(ROOT,allow_multi_target=True)
    stages=[]
    for target in selected:
        aims=[e for e in events if e['kind']=='aim' and e['motion']['target_id']==target]
        assert aims
        for e in aims:
            assert e['lead']['target_id']==e['measurement']['target_ui_id']==target
            lock=decoder.observe(frames[e['frame']]);assert lock is not None and lock.target_id==target
        assert 2<=aims[0]['motion']['history_span_s']<2.5
        stages.append({'target_id':target,'aim_observations':len(aims),
            'first_motion_history_seconds':aims[0]['motion']['history_span_s'],
            'all_native_locks_and_measurement_identities_match':True,
            'first_aim_game_clock':aims[0]['at']})
    assert not any(e['kind']=='aim' and e['motion']['target_id']==selected[0] for e in events[start:])
    # Target handoff is established by lock/identity/history and the input
    # route. Hit feedback remains a separate outcome; alignment cannot turn a
    # shot with no hit event into a successful hit.
    hits=[any(r['ribbon_id'] in (8,14,15,16,17) for r in s['ribbon_events']) for s in summary['shots']]
    stroke_intervals=[]
    for index,event in enumerate(events):
        if event['kind']=='acquisition' and event['route']=='track_wide':
            end=next(i for i in range(index+1,len(events)) if events[i]['kind']=='acquisition' and
                     events[i]['route']=='zoom_in_after_wide_trajectory')
            assert not any(e['kind']=='acquisition' and e['route']=='track_wide' for e in events[index+1:end])
            assert not any(e['kind']=='tactical_decision' and e.get('input') is not None for e in events[index+1:end])
            stroke_intervals.append(events[end]['monotonic']-event['monotonic'])
    report={'capture_id':args.capture,'selected_target_ids':selected,'stages':stages,'handoff_routes':routes,
        'acquire_to_native_lock_seconds':events[locked]['game_clock']-events[start]['game_clock'],
        'old_target_aim_after_new_acquisition':False,'shots':base['shots'],
        'registered_main_hit_by_shot':hits,'hit_success_not_assumed_from_alignment':True,
        'uninterrupted_wide_stroke_seconds':stroke_intervals,
        'ordinary_navigation_deferrals':sum(bool(e.get('ordinary_navigation_deferred_for_camera')) for e in events),
        'stopped_and_rudder_neutral':base['final_stopped_and_rudder_neutral'],'probe_paused':base['probe_paused'],
        'limitations':['Controlled global target schedule exercises handoff, not tactical target-ranking optimality.',
                       'Two configured ship models; coarse hull references and inferred motion remain as documented.']}
    (folder/'combined-handoff-review.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
    (ROOT/'output/combined-handoff-live-review.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
    print(json.dumps(report,indent=2))


if __name__=='__main__':main()
