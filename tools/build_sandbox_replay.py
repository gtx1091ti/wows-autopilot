"""Derive a visual replay from recorded frames and decisions without operating the game."""
import argparse
from datetime import datetime,timezone
import json
from pathlib import Path
import sys
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from wows_autopilot.world_state import WorldBuilder
from wows_autopilot.battle_status import BattleSandbox
from wows_autopilot.world_state import component_rows
from wows_autopilot.static_map_dimensions import load_default_static_maps

def build(folder,destination):
    events=[json.loads(line) for line in (folder/'director-training.jsonl').read_text(encoding='utf8').splitlines()]
    strategies=[event for event in events if event.get('kind')=='director_strategy']
    strategies.sort(key=lambda event:event['observed_sequence']);cursor=0;current=None
    operations=[]
    tail_events=[]
    for index,event in enumerate(events):
        kind=event.get('kind')
        if event.get('kind')=='scoped_input':
            row=event.get('receipt') or {}
            if row.get('kind')!='camera_mouse' and isinstance(row.get('now_game'),(int,float)):
                operations.append((row['now_game'],dict(row,recorded_event_index=index)))
        elif kind in ('shot_input','shot_outcome','camera_phase','reload_view_cycle_started','reload_view_preaim_window'):
            # Feedback is observed after flight, never at the original input.
            # Legacy logs lacking feedback clocks retain an explicit estimate.
            keys=('feedback_observed_game_clock','terminal_game_clock') if kind=='shot_outcome' else ('game_clock','input_game_clock')
            key=next((k for k in keys if type(event.get(k)) in (int,float)),None)
            row=dict(event,recorded_event_index=index)
            if key is not None:
                stamp=event[key];row['replay_event_clock_source']=key
            elif kind=='shot_outcome' and all(type(event.get(k)) in (int,float) for k in ('input_game_clock','flight_time_s')):
                stamp=event['input_game_clock']+event['flight_time_s']+3
                row['replay_event_clock_source']='legacy_feedback_deadline_estimate'
                row['replay_event_clock_estimated']=True
            else:
                tail_events.append(row);continue
            row['replay_event_game_clock']=stamp
            operations.append((stamp,row))
        elif kind in ('training_battle_inactive','director_training_finished','director_training_failure','terminal_shot_feedback_unavailable'):
            tail_events.append(dict(event,recorded_event_index=index))
    operations.sort(key=lambda value:value[0]);operation_cursor=0
    tactical=[]
    for event in events:
        validation=(event.get('navigation') or {}).get('latest_execution_validation') or {}
        if event.get('kind')=='tactical_decision' and isinstance(validation.get('source_sequence'),int):
            tactical.append((validation['source_sequence'],event))
    tactical.sort(key=lambda item:item[0]);tactical_cursor=0;current_tactical={}
    raw_lines=(folder/'director-frames.jsonl').read_text(encoding='utf8').splitlines()
    first_frame=json.loads(raw_lines[0]) if raw_lines else {}
    info=component_rows(first_frame,'battleInfo');declaration=None
    archived_map=folder/'director-public-map.json'
    if not archived_map.exists():archived_map=folder/'director-ocean-public-map.json'
    if archived_map.exists() and len(info)==1:
        recorded_map=json.loads(archived_map.read_text(encoding='utf8'))
        if recorded_map.get('mapName')==info[0].get('mapName'):
            declaration={'build':str(first_frame.get('game_version','')).split(',')[-1].strip(),
                'map':recorded_map['mapName'],'scenario':info[0].get('scenario'),
                'width_km':recorded_map['widthKm'],'height_km':recorded_map['heightKm'],
                'source':'archived caller-declared public map: '+str(archived_map)}
    world_builder=WorldBuilder(map_dimensions=declaration,static_maps=load_default_static_maps());board=BattleSandbox();count=0
    last_status=None
    with destination.open('w',encoding='utf8') as output:
        for line in raw_lines:
            frame=json.loads(line)
            while cursor<len(strategies) and strategies[cursor]['observed_sequence']<=frame['sequence']:
                current=strategies[cursor]['proposal'];cursor+=1
            world=world_builder.build(frame,datetime.fromisoformat(frame['utc']).replace(tzinfo=timezone.utc))
            while tactical_cursor<len(tactical) and tactical[tactical_cursor][0]<=frame['sequence']:
                current_tactical=tactical[tactical_cursor][1];tactical_cursor+=1
            status=board.update(folder.name,current or {},world,frame,current_tactical,secondary_range_km=12.5)
            status['operations']=[]
            while operation_cursor<len(operations) and operations[operation_cursor][0]<=frame['game_clock']:
                status['operations'].append(operations[operation_cursor][1]);operation_cursor+=1
            status.update(state='replay',updated_utc=frame['utc'],derived_from_recording=True,
                reconstruction_limit='Original records contain raw observations and decisions; unavailable old local forecast paths are not regenerated as facts.')
            output.write(json.dumps(status,ensure_ascii=False)+'\n');count+=1;last_status=status
        # Late outcomes/terminal receipts remain visible without fabricating a
        # new world frame or claiming that the final position was resampled.
        remaining=[row for _,row in operations[operation_cursor:]]+tail_events
        if remaining and last_status is not None:
            remaining.sort(key=lambda row:row['recorded_event_index'])
            terminal=next((row for row in reversed(remaining) if row.get('kind') in
                ('director_training_finished','director_training_failure','training_battle_inactive')),None)
            tail=dict(last_status,operations=remaining,replay_tail_events_after_last_observation=True)
            if terminal:tail.update(state='ended',completion=terminal.get('completion',terminal.get('error',terminal.get('state'))))
            output.write(json.dumps(tail,ensure_ascii=False)+'\n');count+=1
    return count

if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--capture',required=True);args=parser.parse_args()
    if any(c not in 'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_' for c in args.capture):raise ValueError('invalid capture')
    folder=ROOT/'evidence/telemetry/trials'/args.capture
    output=ROOT/'output'/('sandbox-replay-'+args.capture+'.jsonl')
    print(json.dumps({'frames':build(folder,output),'output':str(output),'gameplay_inputs':0}))
