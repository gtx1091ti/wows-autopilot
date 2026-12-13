"""Replay recorded selection opportunities only; no client, input or telemetry IO."""
import argparse
import hashlib
import json
import sys
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from wows_autopilot.main_factory import load_main_pipeline
from wows_autopilot.impact_aim_policy import select_impact_region


def review(path):
    weapons,_,_=load_main_pipeline(ROOT)
    selectors={kind:weapons.structured_main.models[parameter].armor_selector for kind,parameter in
               [('Battleship',4276041424),('Cruiser',4273911792)]}
    previous={};old_previous={};counts={};changes=[];samples=0
    for row in map(json.loads,path.read_text(encoding='utf-8').splitlines()):
        if row['kind']!='aim' or row.get('cadence',{}).get('state')!='new_preaim_trajectory':continue
        lead=row['lead'];old=lead['impact_selection'];target=lead['target_id'];kind=old['target_kind']
        if kind not in selectors:continue
        new=select_impact_region(kind,old['impact_pose'],selectors[kind],previous_part=previous.get(target))
        counts.setdefault(str(target),{'recorded_region_changes':0,'offline_region_changes':0,'held_equivalent_regions':0})
        count=counts[str(target)]
        count['recorded_region_changes']+=int(target in old_previous and old_previous[target]!=old['selected_part'])
        count['offline_region_changes']+=int(target in previous and previous[target]!=new['selected_part'])
        count['held_equivalent_regions']+=int(new['reason']=='held_region_with_equivalent_angle_support')
        if new['selected_part']!=old['selected_part']:
            changes.append({'game_clock':row['at'],'target_id':target,'recorded_part':old['selected_part'],
                'offline_part':new['selected_part'],'reason':new['reason'],
                'challenger_angle_advantage_degrees':new.get('challenger_angle_advantage_degrees')})
        previous[target]=new['selected_part'];old_previous[target]=old['selected_part'];samples+=1
    return {'source':str(path.relative_to(ROOT)),'source_sha256':hashlib.sha256(path.read_bytes()).hexdigest(),
        'selection_opportunities':samples,'targets':counts,'different_choices':changes,
        'scope':'selection-only counterfactual using recorded impact poses and current hull geometry',
        'limitations':['Changed mouse trajectories, flight-time feedback and resulting hits are not replayed.',
                      'Wide-camera motion continuity has synthetic tests only, not new live validation.'],
        'game_inputs_sent':0,'telemetry_started':False}


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--log',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    result=review(args.log.resolve())
    args.output.write_text(json.dumps(result,indent=2),encoding='utf-8')
    print(json.dumps({k:v for k,v in result.items() if k!='different_choices'}))


if __name__=='__main__':main()
