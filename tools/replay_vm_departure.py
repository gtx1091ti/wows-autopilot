"""Replay actual opening receipts and cruise states with a recording-only activation backend."""
from collections import defaultdict
from pathlib import Path
import json, sys
from types import SimpleNamespace as NS
from unittest.mock import Mock

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from tools.audit_guest_helm_input import lines, read_frames
from wows_autopilot.combat_runtime import CombatRuntime
from wows_autopilot.control_feedback import ParallelHelmFeedback
from wows_autopilot.control_rollout import Controls


def replay(folder,guard):
    frames=read_frames(folder/'director-frames.jsonl',40)
    commands=defaultdict(list)
    orders={}
    for e in lines(folder/'director-training.jsonl',(b'tactical_decision',b'scoped_input')):
        if e['kind']=='tactical_decision':
            if e['source_frame']>40:break
            orders[e['source_frame']]=e['navigation'].get('control')
        receipt=e.get('receipt',{})
        if receipt.get('kind')=='navigation_key' and receipt.get('input_inserted'):
            commands[receipt['observed_sequence']].append(receipt)
    io=Mock()
    io.raw.backend.refresh_game_activation.return_value=dict(attempted=True,simulated=True)
    feedback=ParallelHelmFeedback()
    rt=NS(controller=NS(feedback=feedback),activation_guard=lambda:guard,_activation_tried=False,
          allow_navigation=True,training_gate=Mock(),events=[],input_handoff=None,suspend_inputs=Mock(),
          _own_view=CombatRuntime._own_view)
    last=None
    confirmed=False
    skipped=[]
    for frame in lines(folder/'director-frames.jsonl'):
        n=frame['sequence']
        if n>40:break
        if n not in frames:continue
        cruise=frames[n]
        current=Controls(*cruise['control'])
        jammed=tuple(name for name,value in zip(('telegraph','rudder'),cruise['jammed']) if value)
        feedback.acknowledge(current,n,cruise['t'],jammed)
        rt.world=NS(sequence=n,speed_knots=cruise['speed'],telegraph=current.telegraph,jammed_axes=jammed)
        rt.frame=frame
        rt.identity=(frame['session'],frame['battle_serial'],n)
        enemies=any(s['alive'] and s['teamId']!=frame['own_ship']['teamId'] for s in frame.get('visible_ships',[]))
        rt.decision=dict(state='engage' if enemies else 'approach',navigation=dict(control=last)) if last else None
        if CombatRuntime._restore_departure_focus(rt,io):
            assert rt.decision is None and rt._discard_through_sequence==n
            rt.training_gate.discard_decision.assert_called_once()
            rt.suspend_inputs.assert_called_once()
            break
        if not guard and feedback.departure_misses>=2:break
        if current.telegraph:
            confirmed=True
            break
        last=orders.get(n) or last
        # The prior engine did not use today's retry cadence. Reproduce only the
        # recorded W attempts, not new commands or the result of a focus change.
        for record in commands[n]:
            if record['key']=='w':
                desired=Controls(4,current.rudder)
                if 'w' not in feedback.keys(current,desired,n,record['now_game']):
                    skipped.append(n)
                    continue
                feedback.submitted('w',current,desired,n,record['now_game'])
    return dict(capture=folder.name,guard_assumed=guard,confirmed_before_cycle=confirmed,
                skipped_receipts=skipped,misses=feedback.departure_misses,cycles=io.raw.backend.refresh_game_activation.call_count,
                events=rt.events,game_inputs=0)


if __name__=='__main__':
    results=[]
    for folder in sys.argv[1:]:
        for guard in [True,False]:
            results.append(replay(Path(folder),guard))
    print(json.dumps(results,indent=2))

