"""Evidence-backed distinction between UI distance and locked hoop trajectory."""
from .client_data import profile as client_profile
import hashlib,json
from pathlib import Path
from math import hypot
from .world_state import component_rows
from .ship_identity import reviewed_ui_ship


class ReviewedRangingSemantics:
    def __init__(self,review,payload,*,formal_ui=None):
        self.formal_ui=formal_ui
        if (review.get('review_status')!='human_controlled_lock_comparison_reviewed' or
            review.get('flight_time_hoop_pair_supported_in_scope') is not True or
            hashlib.sha256(payload).hexdigest()!=review['source_sha256']):
            raise ValueError('unreviewed or changed ranging evidence')
        frames={f['sequence']:f for f in (json.loads(line) for line in payload.splitlines() if line)}
        for pair in review['pairs']:
            before=frames[pair['before']];after=frames[pair['after']]
            a=component_rows(before,'aimAssist')[0];b=component_rows(after,'aimAssist')[0]
            ac=component_rows(before,'camera')[0];bc=component_rows(after,'camera')[0]
            if (abs(a['distance']-b['distance'])>.005 or abs(ac['yaw']-bc['yaw'])>1e-6 or
                before['session']!=after['session']):raise ValueError('controlled comparison changed')
            def distance(f):
                h=f['own_ship']['fire_control']['hoop'];g=h['gunPos'];p=h['hitPos']
                return hypot(p['x']-g['x'],p['z']-g['z'])*f['world_units']['native_unit_meters']/1000
            dr=abs(distance(before)-distance(after));dt=abs(a['collisionTime']-b['collisionTime'])
            if pair['case'].startswith('far_sea'):
                if dr<1 or dt<.5:raise ValueError('far-side lock response absent')
            elif dr>.005 or dt>.02:raise ValueError('near-side control changed')
        if {p['case'] for p in review['pairs']}!={'far_sea_unlock','far_sea_relock','near_sea_unlock','near_sea_relock'}:
            raise ValueError('incomplete controlled comparisons')
        self.review=review

    def supports(self,frame,target_id):
        r=self.review;own=frame.get('own_ship') or {};info=component_rows(frame,'battleInfo')
        ammo=getattr(self.formal_ui,'ammo_id',None)
        allowed=(ammo,) if ammo is not None else r['ammo_ids']
        if self.formal_ui is not None and getattr(self.formal_ui,'parameter_id',None) is not None:
            from .fleet_weapons import shell_type
            fc=own.get('fire_control') or {}
            current=(fc.get('selected_ammo_ids') or {}).get('main')
            kind=shell_type(self.formal_ui.parameter_id,current)
            if not kind:
                from .fixed_training import TrialBattery
                if type(self.formal_ui) is not TrialBattery or not self.formal_ui.matches(frame):return False
                kind=fc['ammo_parameters']['main']['ammoType']
            if current!=ammo:
                observed=(fc.get('ammo_parameters') or {}).get('main') or {}
                if observed.get('id')!=current or observed.get('ammoType')!=kind:return False
            allowed=(current,)
        target=next((s for s in frame.get('visible_ships',[]) if s.get('uiId')==target_id),None)
        return (client_profile.calibrated(str(frame.get('game_version','')).split(',')[-1],r['build']) and
            reviewed_ui_ship(frame,r['own_ship_parameter_id'],r['build'],self.formal_ui) and
            own.get('fire_control',{}).get('selected_ammo_ids',{}).get('main') in allowed and
            len(info)==1 and (self.formal_ui is not None or
                info[0].get('battleType')==r['battle_type'] and info[0].get('scenario') in r['scenarios']) and
            target is not None and target.get('alive') in (True,1) and target.get('teamId')!=own.get('teamId'))


def load_reviewed_ranging(root,*,formal_ui=None):
    from .runtime_paths import reviewed_evidence
    root=Path(root).resolve()
    review=json.loads((root/'assets/ui/13699633/ranging-semantics-live-validation.json').read_text(encoding='utf-8'))
    source=reviewed_evidence(root,review['source_jsonl'])
    if not source.is_relative_to(root/'evidence/telemetry'):raise ValueError('unexpected evidence directory')
    return ReviewedRangingSemantics(review,source.read_bytes(),formal_ui=formal_ui)
