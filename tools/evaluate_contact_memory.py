"""Historical CombatLoop replay with explicitly synthetic spotting loss."""
import copy,hashlib,json,sys
from dataclasses import replace
from datetime import datetime,timezone
from pathlib import Path
from types import SimpleNamespace
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from wows_autopilot.combat_loop import CombatLoop


def main():
    profile=json.loads((ROOT/'output/live-motion-profile.json').read_text())
    arena={'map':'IDS_SPACES/00_CO_OCEAN','scenario':'domination_3point','build':'13699633','width_km':36,'height_km':36}
    loop=CombatLoop(profile,arena,ROOT/'assets/parameters/13699633',SimpleNamespace(width=2560,height=1440),
                    lambda x,n:not .5<x<35.5 or not .5<n<35.5,verify_loadout=False)
    source=ROOT/'evidence/telemetry/integrated-combat-frames.jsonl';rows=[];target_id=None;checks=[];warmup=0
    with source.open(encoding='utf-8') as stream:
        for line in stream:
            original=json.loads(line)
            if original['sequence']>530:break
            if original['sequence']<500:
                # Initialize the hidden engine state from the genuinely stopped
                # beginning, not an invented power value at a moving midpoint.
                utc=datetime.fromisoformat(original['utc']).replace(tzinfo=timezone.utc)
                world=loop.builder.build(original,utc)
                loop.motion.update(replace(world,map_width_km=36,map_height_km=36));warmup+=1
                continue
            f=copy.deepcopy(original);sequence=f['sequence']
            enemies=[s for s in f['visible_ships'] if s['teamId']!=f['own_ship']['teamId']]
            if target_id is None:target_id=enemies[0]['uiId']
            masked=510<=sequence<520
            if masked:
                f['visible_ships']=[s for s in f['visible_ships'] if s['uiId']!=target_id]
                f['components']['visible_entities'].pop(str(target_id),None)
            utc=datetime.fromisoformat(f['utc']).replace(tzinfo=timezone.utc)
            decision=loop.prepare(f,f['game_clock'],utc)
            remembered=[c for c in decision['contacts'] if c['id']==target_id]
            contact=remembered[0] if remembered else None
            check=(contact is not None and contact['currently_visible'] is (not masked) and
                   (not masked or (decision['focus_id']!=target_id and decision['view_action'] is None and
                                   (decision['auxiliary'] or {}).get('kind')!='secondary_lock')))
            checks.append(check)
            rows.append({'sequence':sequence,'synthetic_spotting_loss':masked,'focus_id':decision['focus_id'],
                         'observed_ids':decision['tactical_intent']['observed_enemy_ids'],
                         'remembered_ids':decision['tactical_intent']['remembered_threat_ids'],
                         'contact':contact,'control':decision['navigation']['control'],'risks':decision['navigation']['risks'],
                         'view_action':decision['view_action'],'check':check})
    lost=[r['contact'] for r in rows if r['synthetic_spotting_loss']]
    regained=next(r['contact'] for r in rows if r['sequence']==520)
    report={'source':str(source),'source_sha256':hashlib.sha256(source.read_bytes()).hexdigest(),
            'historical_state_with_synthetic_spotting_mask':True,'masked_sequences':[510,519],
            'historical_motion_warmup_frames':warmup,
            'game_inputs_sent':0,'live_verified':False,'rows':rows,
            'checks':{'all_frame_targeting_checks':all(checks),'target_retained_during_loss':len(lost)==10,
                      'radius_grows_during_loss':all(b['position_uncertainty_km']>a['position_uncertainty_km'] for a,b in zip(lost,lost[1:])),
                      'reacquisition_resets_radius':regained['position_uncertainty_km']==.05},
            'limitations':['temporary disappearance is injected, not observed live in this recording',
                           'speed cap 0.15 km/game-second and 0.05 km position margin are provisional assumptions',
                           'possible-position disks ignore islands, turn limits and directional motion evidence',
                           'overlapping a possible-position region is not proof of an actual collision']}
    (ROOT/'output/contact-memory-replay.json').write_text(json.dumps(report,indent=2))
    print(json.dumps({'frames':len(rows),'checks':report['checks'],'lost_radii_km':[c['position_uncertainty_km'] for c in lost],
                      'reacquired_radius_km':regained['position_uncertainty_km'],'game_inputs_sent':0},indent=2))


if __name__=='__main__':main()
