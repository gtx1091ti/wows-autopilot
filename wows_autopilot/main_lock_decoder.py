"""Reviewed, evidence-bound main lock decoder; training or a bound formal battle."""
import hashlib,json
from pathlib import Path
from .fire_trial_validation import inspect_capture
from .main_fire_control import MainLockObservation
from .weapon_ui import decode_main_ui,decode_reference_ui, observed_weapon_mode
from .world_state import component_rows
from .ship_identity import reviewed_ui_ship


class ReviewedMainLockDecoder:
    def __init__(self,schema,review,frames_payload,*,formal_ui=None):
        self.formal_ui=formal_ui
        if (review.get('review_status')!='controlled_actions_and_visible_lock_rings_reviewed' or
            review.get('main_lock_semantics_verified_within_scope') is not True or
            review.get('build')!=schema['build'] or review.get('main_lock_bit')!=schema['main_lock_bit_candidate'] or
            review.get('battle_type')!='TrainingBattle' or
            hashlib.sha256(frames_payload).hexdigest()!=review['source_jsonl_sha256']):
            raise ValueError('unreviewed or mismatched main lock evidence')
        frames=[json.loads(line) for line in frames_payload.splitlines() if line]
        audit=inspect_capture(frames,schema,capture_id=review['capture_id'],
            ship_parameter_id=review['own_ship_parameter_id'],allowed_ammo_ids=set(review['allowed_ammo_ids']),
            pause_status=review['pause_status'],actions=review['actions'])
        pairs=[p for p in audit['controlled_lock_pairs'] if p['observed_pair_matches_logged_action']]
        if (not audit['trial_steps_supported'] or len(pairs)<4 or
            sum(p['action']['expected_after_target_id'] is None for p in pairs)<2 or
            sum(p['action']['expected_after_target_id'] is not None for p in pairs)<2):
            raise ValueError('controlled lock evidence no longer passes')
        self.schema=schema;self.review=review
        self.multi_target_review=None
        self.evidence_source='reviewed main lock capture '+review['capture_id']+' sha256:'+review['source_jsonl_sha256']

    def enable_multi_target(self,review,payload):
        if (review.get('review_status')!='controlled_target_round_trip_and_visible_rings_reviewed' or
            review.get('build')!=self.schema['build'] or review.get('battle_type')!='TrainingBattle' or
            review.get('own_ship_parameter_id')!=self.review['own_ship_parameter_id'] or review.get('visible_hostile_count')!=3 or
            hashlib.sha256(payload).hexdigest()!=review.get('source_sha256')):raise ValueError('unreviewed multi-target evidence')
        segments=review.get('segments',[])
        if len(segments)!=3 or segments[0]['expected_target_id']!=segments[2]['expected_target_id'] or segments[0]['expected_target_id']==segments[1]['expected_target_id']:
            raise ValueError('complete target round trip required')
        frames={f['sequence']:f for f in (json.loads(s) for s in payload.splitlines())};previous=-1
        for segment in segments:
            sequences=segment['sequences']
            if len(sequences)<5 or sequences!=sorted(set(sequences)) or sequences[0]<=previous:raise ValueError('ordered multi-target evidence required')
            previous=sequences[-1]
            for seq in sequences:
                f=frames[seq];own=f['own_ship'];visible=[s for s in f['visible_ships'] if s.get('alive') in (True,1) and s.get('teamId')!=own['teamId']]
                info=component_rows(f,'battleInfo')
                if (str(f.get('game_version','')).split(',')[-1]!=review['build'] or own['parameter_binding']['parameter_id']!=review['own_ship_parameter_id'] or
                    len(info)!=1 or info[0].get('battleType')!=review['battle_type'] or info[0].get('scenario')!=review['scenario'] or len(visible)!=3 or
                    segment['expected_target_id'] not in [s['uiId'] for s in visible] or
                    decode_reference_ui(f,self.schema)['main_lock_candidate_ids']!=[segment['expected_target_id']]):raise ValueError('multi-target lock evidence changed')
        self.multi_target_review=review
        self.evidence_source+='; multi-target sha256:'+review['source_sha256']

    def observe(self,frame):
        own=frame.get('own_ship') or {};info=component_rows(frame,'battleInfo')
        formal=self.formal_ui is not None
        if not reviewed_ui_ship(frame,self.review['own_ship_parameter_id'],self.review['build'],self.formal_ui):return None
        if (len(info)!=1 or (not formal and info[0].get('battleType')!=self.review['battle_type']) or
            frame.get('battle_started') not in (True,1) or
            observed_weapon_mode(frame,allow_legacy=True)!=self.schema['weapon_types']['ARTILLERY'] or
            not isinstance(frame.get('session'),str) or not frame['session'] or
            type(frame.get('battle_serial')) is not int or type(frame.get('sequence')) is not int):return None
        visible=[s for s in frame.get('visible_ships',[]) if s.get('alive') in (True,1) and s.get('teamId')!=own.get('teamId')]
        if formal:
            # The same build exposes one flag per visible enemy. Without the
            # entire set a single flagged row would not establish uniqueness.
            ids=[s.get('uiId') for s in visible]
            if not self.multi_target_review or not 1<=len(ids)<=64 or any(type(i) is not int for i in ids) or len(set(ids))!=len(ids):return None
            entities=(frame.get('components') or {}).get('visible_entities') or {}
            flags=[(entities.get(str(i),{}).get('target') or {}).get('flags') for i in ids]
            if any(type(f) is not int or f<0 for f in flags):return None
        elif len(visible)!=1:
            if not self.multi_target_review or not 1<=len(visible)<=self.multi_target_review['visible_hostile_count'] or info[0].get('scenario')!=self.multi_target_review['scenario']:return None
        ui=decode_main_ui(frame,self.schema)
        ids=ui.get('main_lock_candidate_ids',[])
        if ui['state']!='decoded_ui_observation' or ui['missing'] or len(ids)!=1 or ids[0] not in [s['uiId'] for s in visible]:return None
        source=self.evidence_source+(' (same-build schema applied in bound asymmetric battle)' if formal else '')
        return MainLockObservation(ui['context'],frame['sequence'],ids[0],source,True)


def load_reviewed_main_lock(root,*,allow_multi_target=False,formal_ui=None):
    from .runtime_paths import reviewed_evidence
    root=Path(root).resolve();schema_path=root/'assets/ui/13699633/weapon-ui-schema.json'
    review=json.loads((root/'assets/ui/13699633/main-lock-live-validation.json').read_text(encoding='utf-8'))
    if hashlib.sha256(schema_path.read_bytes()).hexdigest()!=review['schema_sha256']:raise ValueError('schema changed since review')
    source=reviewed_evidence(root,review['source_jsonl'])
    if not source.is_relative_to(root/'evidence/telemetry'):raise ValueError('evidence outside expected directory')
    decoder=ReviewedMainLockDecoder(json.loads(schema_path.read_text(encoding='utf-8')),review,source.read_bytes(),formal_ui=formal_ui)
    if allow_multi_target:
        multi=json.loads((root/'assets/ui/13699633/main-lock-multi-live-validation.json').read_text())
        if hashlib.sha256(schema_path.read_bytes()).hexdigest()!=multi['schema_sha256']:raise ValueError('multi-target schema changed')
        source=reviewed_evidence(root,multi['source_jsonl'])
        if not source.is_relative_to(root/'evidence/telemetry'):raise ValueError('unexpected multi-target evidence path')
        decoder.enable_multi_target(multi,source.read_bytes())
    return decoder
