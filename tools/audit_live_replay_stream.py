"""Bounded read-only audit of the game's growing temporary replay packet stream."""
import json,struct,time,hashlib,math,statistics
from pathlib import Path
from collections import Counter
ROOT=Path(__file__).resolve().parents[1]


def main():
    path=Path('D:/Games/World_of_Warships/replays/temp.wowsreplay')
    capture='motion-interface-20261204T074708564525Z'
    frames=[json.loads(line) for line in (ROOT/'evidence/telemetry/trials'/capture/'frames.jsonl').read_bytes().splitlines()]
    frame=frames[-1];enemy,=[s for s in frame['visible_ships'] if s['teamId']!=frame['own_ship']['teamId']]
    entity=frame['components']['visible_entities'][str(enemy['uiId'])]['vehicle']['id']
    schema=json.loads((ROOT/'sandbox/references/motion-research/schema-audit/field-index.json').read_text())
    wanted={'enginePower':'B','engineDir':'b','serverSpeedRaw':'H','speedSignDir':'b','ruddersAngle':'f','isOnForsage':'?','maxServerSpeedRaw':'I'}
    initial=path.stat();file_id=(initial.st_dev,initial.st_ino);offset=0;buffer=b'';counts=Counter();values={};positions=[];deliveries=[]
    started=time.monotonic();last_growth=started;last_clock=None;previous_latest=None;failure=None
    def decode(data):
        nonlocal buffer,last_clock
        buffer+=data;cursor=0;new_positions=[]
        while cursor+12<=len(buffer):
            size,kind,clock=struct.unpack_from('<IIf',buffer,cursor)
            if size>4*1024*1024 or kind>65535 or not math.isfinite(clock) or clock<0:
                raise ValueError('invalid raw packet header; no speculative resynchronization')
            if cursor+12+size>len(buffer):break
            payload=buffer[cursor+12:cursor+12+size];cursor+=12+size;counts[kind]+=1;last_clock=clock
            if kind==10 and size==45:
                identity,space,*v,ground=struct.unpack('<II9fB',payload)
                if identity==entity:
                    record={'clock':clock,'position_native':v[:3],'rotation':v[6:9]}
                    positions.append(record);new_positions.append(record)
            if kind==7 and size>=12:
                identity,field,length=struct.unpack_from('<III',payload);name=schema.get(str(field),[''])[0]
                if identity==entity and name in wanted and length==struct.calcsize(wanted[name]) and size==12+length:
                    values[name]={'last_change_clock':clock,'raw_value':struct.unpack_from('<'+wanted[name],payload,12)[0]}
        buffer=buffer[cursor:]
        return new_positions
    try:
        with path.open('rb') as source:
            data=source.read(initial.st_size);offset=len(data);decode(data)
            initial_position_count=len(positions)
            baseline_clock=last_clock
            print(json.dumps({'state':'watching_growth','source_bytes':offset,'latest_packet_clock':last_clock,'matched_enemy_entity':entity}),flush=True)
            while time.monotonic()-started<30:
                stat=path.stat()
                if (stat.st_dev,stat.st_ino)!=file_id or stat.st_size<offset:raise ValueError('replay file changed or truncated')
                available=stat.st_size-offset
                if available:
                    if available>4*1024*1024:raise ValueError('unexpected replay growth exceeds audit bound')
                    chunk=source.read(available);offset+=len(chunk);new=decode(chunk);now=time.monotonic()
                    deliveries.append({'elapsed_wall_s':now-started,'gap_wall_s':now-last_growth,'bytes':len(chunk),
                        'latest_packet_clock':last_clock,'new_enemy_positions':len(new),
                        'latest_enemy_position_clock':positions[-1]['clock'] if positions else None})
                    last_growth=now
                time.sleep(.05)
    except Exception as error:failure=str(error)
    stream_drift=[]
    if deliveries:
        first=deliveries[0]
        stream_drift=[d['elapsed_wall_s']-first['elapsed_wall_s']-(d['latest_packet_clock']-first['latest_packet_clock']) for d in deliveries]
    intervals=[b['clock']-a['clock'] for a,b in zip(positions,positions[1:]) if b['clock']>a['clock']]
    report={'capture_binding':capture,'source_path':str(path),'failure':failure,'duration_wall_s':time.monotonic()-started,
        'file_id':list(file_id),'bytes_consumed':offset,'trailing_partial_bytes':len(buffer),'packet_counts':dict(counts),
        'matched_ui_id':enemy['uiId'],'matched_entity_id':entity,'initial_enemy_positions':initial_position_count,
        'new_enemy_positions':len(positions)-initial_position_count,'latest_fields':values,'deliveries':deliveries,
        'median_position_packet_interval_s':statistics.median(intervals) if intervals else None,
        'maximum_growth_gap_s':max((d['gap_wall_s'] for d in deliveries),default=None),
        'relative_clock_drift_range_s':[min(stream_drift),max(stream_drift)] if stream_drift else None,
        'absolute_state_age_verified':False,'live_aiming_authorized_by_data':False,
        'limitations':['UI/entity binding is from the completed 30-second capture, not a continuously refreshed visibility guard.',
            'Property decoding is current-build schema-bound; initial values with no update remain absent.',
            'Relative clock drift is not absolute network/render latency.'],
        'game_inputs_sent':0,'probe_resumed':False}
    (ROOT/'output/live-replay-stream-audit.json').write_text(json.dumps(report,indent=2))
    # Save only the matched ship's kinematics, not unrelated packet payloads.
    (ROOT/'output/live-replay-enemy-positions.json').write_text(json.dumps(positions))
    print(json.dumps({k:v for k,v in report.items() if k not in ('deliveries','packet_counts')},indent=2),flush=True)


if __name__=='__main__':main()
