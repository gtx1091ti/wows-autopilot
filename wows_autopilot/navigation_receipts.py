"""Recorded key timing to discrete controls; no native input authority."""
from datetime import datetime,timezone
from .control_rollout import Controls


def after_key(current,key):
    if key in ('w','s'):
        return Controls(max(-1,min(4,current.telegraph+(1 if key=='w' else -1))),current.rudder)
    if key in ('q','e'):
        return Controls(current.telegraph,max(-2,min(2,current.rudder+(1 if key=='e' else -1))))
    raise ValueError('navigation key required')


def receipt_programs(records):
    rows=[r for r in records if r['kind']=='sample'];inputs={}
    for r in records:
        if r['kind']=='input':inputs.setdefault(r['sequence'],[]).append(r)
    result=[];timings=[]
    for a,b in zip(rows,rows[1:]):
        current=Controls(a['telegraph'],a['rudder_command']);start=a['game_clock'];end=b['game_clock'];segments=[]
        for event in inputs.get(a['sequence'],[]):
            if 'command_game_clock' in event:at=event['command_game_clock'];estimated=False
            else:
                # Legacy logs timestamp the end of a 60 ms pulse. Its midpoint
                # is an estimate, not an exact server input acceptance time.
                utc=datetime.fromisoformat(a['utc']).replace(tzinfo=timezone.utc).timestamp()
                at=a['game_clock']+event['wall_time']-.03-utc;estimated=True
            if not start-.05<=at<=end+.05:raise ValueError('input timestamp outside associated frame interval')
            at=max(start,min(end,at))
            if at>start:segments.append((current,at-start))
            current=after_key(current,event['key']);timings.append({'at':at,'controls':current,'estimated':estimated,'source_sequence':a['sequence']})
            start=at
        if end>start:segments.append((current,end-start))
        if current!=Controls(b['telegraph'],b['rudder_command']):
            raise ValueError('observed control change not explained by receipts')
        result.append(segments)
    return result,timings
