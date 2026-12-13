"""Evidence-bound battle outcomes. Missing results never become victories/zeros."""
import hashlib,json
from math import isfinite
from pathlib import Path

FAILURE_CODES=('target_acquisition','camera_state','telemetry_gap','input_unacknowledged','input_focus',
    'binding_or_own_state','prediction_out_of_scope','budget_exhausted','planning_infeasible',
    'terminal_unverified','manual_takeover','undetermined')
METRIC_UNITS={'battle_duration_s':'seconds','survival_s':'seconds','damage_main':'hp','damage_secondary':'hp',
    'damage_received':'hp','main_hit_rate':'ratio','kills':'ships','main_fire_events':'events',
    'reload_ready_unavailable_s':'seconds','target_idle_s':'seconds','unnecessary_stop_s':'seconds',
    'unnecessary_side_changes':'events','recovery_s':'seconds','experience':'xp','experience_per_minute':'xp/min',
    'daily_progress':'game_display_units','ai_cost':'currency','human_interventions':'events','human_intervention_s':'seconds'}


def digest(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def classify(failure,terminal,manual):
    labels=[];reason=(failure or '').lower()
    rules=(('target_acquisition',('target lock',)),('camera_state',('camera','scope close')),
           ('telemetry_gap',('observation gap','fresh observation','probe stopped','probe paused')),
           ('input_unacknowledged',('input was not acknowledged',)),('input_focus',('lost focus','foreground')),
           ('binding_or_own_state',('living own ship','binding','context changed')),
           ('prediction_out_of_scope',('estimate exceeds','outside declared','model mismatch')),
           ('budget_exhausted',('budget exhausted','insufficient remaining capture','duration exceeded')),
           ('planning_infeasible',('no feasible','no route progress')))
    for code,terms in rules:
        if any(term in reason for term in terms):labels.append({'code':code,'evidence':'summary#/failure','detail':failure,'root_cause_verified':False})
    if manual is True:labels.append({'code':'manual_takeover','evidence':'manual_annotation','detail':'explicit capture-bound confirmation','root_cause_verified':False})
    if terminal.get('recognized') is True and terminal.get('battle_outcome') in (None,'unknown'):
        labels.append({'code':'terminal_unverified','evidence':'summary#/battle_terminal','detail':'inactive/ended observation does not prove outcome','root_cause_verified':False})
    return labels or [{'code':'undetermined','evidence':'summary','detail':failure or 'insufficient outcome/quality evidence','root_cause_verified':False}]


def build_outcome(summary,*,summary_source,summary_sha256,manual_annotation=None):
    terminal=summary.get('battle_terminal') or {};identity=summary['capture_id']
    annotation=manual_annotation if manual_annotation and manual_annotation.get('capture_id')==identity else {}
    manual=annotation.get('manual_takeover_confirmed',summary.get('manual_takeover_confirmed'))
    if type(manual) is not bool:manual=None
    # An explicit non-unknown value alone is not independent verification.
    result=terminal.get('battle_outcome','unknown');verified=terminal.get('outcome_verified') is True or (terminal.get('victory_verified') is True and result=='victory')
    if not verified or result not in ('victory','defeat','draw'):result='unknown';verified=False
    metrics={name:{'value':None,'unit':unit,'availability':'unavailable','source':None,'reason':'not established by archived summary'} for name,unit in METRIC_UNITS.items()}
    count=summary.get('complete_fire_input_events')
    if type(count) is int and count>=0:
        metrics['main_fire_events']={'value':count,'unit':'events','availability':'observed','source':'summary#/complete_fire_input_events','reason':None}
    failure=summary.get('failure')
    outcome={'schema_version':1,'capture_id':identity,'context':summary.get('context'),'battle_binding':summary.get('battle_binding'),
        'result':{'value':result,'verified':verified,'source':'summary#/battle_terminal' if terminal else None},
        'automation':{'completion':summary.get('completion','not_recorded'),'failure':failure,'runtime_interrupted':failure is not None,
            'unattended_complete_verified':None,'manual_takeover_confirmed':manual,'input_handoff':summary.get('input_handoff'),
            'stop_recovery':summary.get('stop_recovery'),'stopped_observed':summary.get('stopped_observed')},
        'classification':classify(failure,terminal,manual),'metrics':metrics,'damage_sources':None,
        'daily_goal_complete':None,'daily_stop_correct':None,'ai_cost_currency':None,
        'provenance':{'summary':{'path':str(summary_source),'sha256':summary_sha256},'manual_annotation':annotation or None,
            'decision_log':'director-training.jsonl','frame_log':'director-frames.jsonl','source_index':'source-snapshot-index.json',
            'frame_sequence_field':'source_sequence / sourceSequence (inspect each record kind)','interpretation':'runtime failure categories, not inferred game defeat'},
        'limitations':['Unknown metrics are null, not zero. Fire input count does not establish hit rate or damage.',
            'A closed journal does not prove unattended whole-battle completion or victory.',
            'Failure labels classify observed symptoms; they do not establish root cause.']}
    validate_outcome(outcome);return outcome


def validate_outcome(value):
    if value.get('schema_version')!=1 or not isinstance(value.get('capture_id'),str):raise ValueError('versioned capture identity required')
    if value['result']['value'] not in ('unknown','victory','defeat','draw'):raise ValueError('invalid battle result')
    if value['result']['value']=='unknown' and value['result']['verified']:raise ValueError('unknown result cannot be verified')
    if not value['classification'] or any(r['code'] not in FAILURE_CODES for r in value['classification']):raise ValueError('classification required')
    if set(value['metrics'])!=set(METRIC_UNITS):raise ValueError('all product metrics must be explicitly represented')
    for key,item in value['metrics'].items():
        if item['unit']!=METRIC_UNITS[key]:raise ValueError('metric unit mismatch')
        if item['availability']=='unavailable' and item['value'] is not None:raise ValueError('unavailable metric must be null')
        if item['value'] is not None and (type(item['value']) not in (int,float) or not isfinite(item['value']) or item['value']<0):raise ValueError('invalid metric')
        if item['value'] is not None and not item['source']:raise ValueError('observed metric source required')
    return True


def write_outcome(summary_path,output_path,*,manual_annotation=None):
    source=Path(summary_path);summary=json.loads(source.read_text(encoding='utf8'))
    result=build_outcome(summary,summary_source=source,summary_sha256=digest(source),manual_annotation=manual_annotation)
    target=Path(output_path);target.parent.mkdir(parents=True,exist_ok=True)
    target.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf8');return result


def outcome_schema():
    nullable_num={'type':['number','null'],'minimum':0};nullable_bool={'type':['boolean','null']}
    metric={'type':'object','required':['value','unit','availability','source','reason'],'additionalProperties':False,
        'properties':{'value':nullable_num,'unit':{'type':'string'},'availability':{'enum':['unavailable','observed','derived']},
                      'source':{'type':['string','null']},'reason':{'type':['string','null']}},
        'allOf':[{'if':{'properties':{'availability':{'const':'unavailable'}}},'then':{'properties':{'value':{'type':'null'}}}}]}
    properties={'schema_version':{'const':1},'capture_id':{'type':'string','minLength':1},'context':{'type':['array','null']},
        'battle_binding':{'type':['object','null']},'result':{'type':'object','required':['value','verified','source'],
            'properties':{'value':{'enum':['unknown','victory','defeat','draw']},'verified':{'type':'boolean'},'source':{'type':['string','null']}}},
        'automation':{'type':'object','required':['completion','failure','runtime_interrupted','unattended_complete_verified','manual_takeover_confirmed'],
            'properties':{'completion':{'type':'string'},'failure':{'type':['string','null']},'runtime_interrupted':{'type':'boolean'},
                'unattended_complete_verified':nullable_bool,'manual_takeover_confirmed':nullable_bool}},
        'classification':{'type':'array','minItems':1,'items':{'type':'object','required':['code','evidence','detail','root_cause_verified'],
            'properties':{'code':{'enum':list(FAILURE_CODES)},'evidence':{'type':'string'},'detail':{'type':'string'},'root_cause_verified':{'type':'boolean'}}}},
        'metrics':{'type':'object','required':list(METRIC_UNITS),'additionalProperties':False,
            'properties':{name:{**metric,'properties':{**metric['properties'],'unit':{'const':unit}}} for name,unit in METRIC_UNITS.items()}},
        'damage_sources':{'type':['array','null']},'daily_goal_complete':nullable_bool,'daily_stop_correct':nullable_bool,
        'ai_cost_currency':{'type':['string','null']},'provenance':{'type':'object'},'limitations':{'type':'array','items':{'type':'string'}}}
    return {'$schema':'https://json-schema.org/draft/2020-12/schema','title':'Evidence-bound battle outcome','type':'object',
            'required':list(properties),'additionalProperties':False,'properties':properties}
