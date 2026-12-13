"""Verify a combined trial against captured ship state and raw hit events."""
import argparse,hashlib,json,sys
from pathlib import Path
from math import hypot
import numpy as np
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from wows_autopilot.world_state import component_rows


def read(path):return json.loads(path.read_text(encoding='utf-8'))
def lines(path):return [json.loads(s) for s in path.read_text(encoding='utf-8').splitlines()]


def main():
    parser=argparse.ArgumentParser();parser.add_argument('capture');parser.add_argument('--run-name',default='combined-nav');args=parser.parse_args()
    for value in (args.capture,args.run_name):
        if not value or any(c not in 'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_' for c in value):raise ValueError('invalid evidence name')
    folder=ROOT/'evidence/telemetry/trials'/args.capture;summary=read(folder/(args.run_name+'-summary.json'))
    frames=lines(folder/'frames.jsonl');events=lines(folder/(args.run_name+'.jsonl'));by_sequence={f['sequence']:f for f in frames}
    assert summary['failure'] is None and summary['all_requested_shots_observed'] and summary['stopped_verified']
    assert all(f['probe_sampling']['capture_limits']['id']==args.capture for f in frames)
    assert len({(f['session'],f['battle_serial']) for f in frames})==1
    records=[]
    for shot in summary['shots']:
        f=by_sequence[shot['check']['frame']];cruise=component_rows(f,'cruise')
        motion={r['type']:r for r in cruise};window=[r for r in frames if
            shot['input_game_clock']<=r['game_clock']<=shot['input_game_clock']+shot['flight_time_s']+3]
        def hp(row):return row['components']['visible_entities'][str(shot['target_id'])]['health']['value']
        assert hp(f)==shot['hp_before']
        assert shot['hp_before']-min(hp(r) for r in window)==shot['observed_hp_loss']
        raw={r['sequence']:r for r in window[-1]['ribbon_capture']['events']}
        assert all(raw[r['sequence']]==r for r in shot['ribbon_events'])
        assert shot['reload_transition_observed'] and shot['input_inserted']
        fresh=shot['input_freshness']
        assert fresh['locally_current'] and all(0<=v<=fresh['limits_seconds'][k] for k,v in fresh['ages_seconds'].items())
        records.append({'number':shot['number'],'target_id':shot['target_id'],'own_speed_knots':motion[0]['value'],
            'own_telegraph':motion[0]['state'],'own_rudder_command':motion[1]['state'],
            'hp_loss':shot['observed_hp_loss'],'ribbon_ids':[r['ribbon_id'] for r in shot['ribbon_events']],
            'aim_error_ui_pixels':shot['check']['aim_error_ui_pixels'],'observed_ages_seconds':fresh['ages_seconds']})
    final_cruise={r['type']:r for r in component_rows(frames[-1],'cruise')}
    assert final_cruise[0]['state']==0 and abs(final_cruise[0]['value'])<.05 and final_cruise[1]['state']==0
    pauses=read(folder/'pause-status.json');assert pauses['sampling_active'] is False
    nav=[e['input'] for e in events if e['kind']=='tactical_decision' and e.get('input') and e['input']['kind']=='navigation']
    times=[e['monotonic'] for e in events if e['kind']=='mouse']
    # Exclude holds between strokes; these intervals describe active packet
    # groups, not end-to-end control latency or every scheduler tick.
    gaps=[(b-a)*1000 for a,b in zip(times,times[1:]) if 0<b-a<.1]
    matches={name:hashlib.sha256((ROOT/name).read_bytes()).hexdigest()==digest for name,digest in read(folder/'implementation.json')['files'].items()}
    assert all(matches.values())
    first=frames[0]['own_ship']['position'];last=frames[-1]['own_ship']['position'];unit=frames[-1]['world_units']['native_unit_meters']
    report={'capture_id':args.capture,'shots':records,'navigation_inputs':nav,
        'accepted_tactical_decisions':summary['accepted_decisions'],'expired_tactical_decisions':summary['expired_decisions'],
        'projection_replies':summary['projection_replies'],'main_mouse_packets':summary['main_mouse_packets'],
        'active_packet_gap_ms':{'median':float(np.median(gaps)),'p95':float(np.percentile(gaps,95)),'max':max(gaps)},
        'own_net_displacement_game_m':hypot(last['x']-first['x'],last['z']-first['z'])*unit,
        'final_stopped_and_rudder_neutral':True,'probe_paused':True,'current_sources_match_live_trial':matches,
        'limitations':['Client field update epoch remains unknown; ages measure local reads.',
            'One Ocean/ST_Test joint trial, Schlieffen AP versus Yamato; not a universal hit-rate claim.',
            'Coarse body reference selection does not prove the exact armor plate hit.',
            'Background-worker test and main fire do not establish completion of the daily-container loop.']}
    (folder/'combined-runtime-review.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
    (ROOT/'output/combined-runtime-live-review.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
    print(json.dumps(report,indent=2))


if __name__=='__main__':main()
