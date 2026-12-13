"""Evidence-backed goal progress; no client control or live-state probing.

Offline audits, completed historical native trials, and unfinished captures have
separate scopes. Regeneration must not restore the old paused/zero-input story.
"""
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = 'output/engagement-goal-progress.json'
NOMINAL_IDS = ('open-32-complete', 'islands-36-complete', 'wide-48x36-transfer')


def read(root, path, default=None):
    try:
        return json.loads((root/path).read_text(encoding='utf-8-sig'))
    except (OSError, ValueError):
        return default


def sha(root, path):
    file = root/path
    return hashlib.sha256(file.read_bytes()).hexdigest() if file.is_file() else None


def source_status(root, recorded, cache):
    """Check current hashes instead of trusting an artifact's old green flag."""
    changed, missing = [], []
    for path, expected in (recorded or {}).items():
        if path not in cache:
            cache[path] = sha(root, path)
        if cache[path] is None:
            missing.append(path)
        elif cache[path] != expected:
            changed.append(path)
    return {'recordedSourceCount': len(recorded or {}),
            'allCurrent': bool(recorded) and not changed and not missing,
            'changed': changed, 'missing': missing}


def reference(root, path):
    return {'path': path, 'sha256': sha(root, path)}


def offline_case(root, path, audited, cache):
    report = read(root, path, {})
    hashes = {}
    for field in ('implementationHashes', 'inputHashes', 'secondarySourceHashes'):
        hashes.update(report.get(field) or {})
    current = source_status(root, hashes, cache)
    checks = (audited or {}).get('checks') or []
    summaries_match = bool(audited) and report.get('summary') == audited.get('summary')
    passed = bool(checks) and all(c.get('passed') is True for c in checks) and summaries_match and current['allCurrent']
    summary = report.get('summary') or {}
    return {'report': reference(root, path), 'id': summary.get('id'),
            'incoming': summary.get('incomingEnabled'), 'currentVersionAuditPassed': passed,
            'recordedAuditPassed': (audited or {}).get('passed'),
            'auditSummaryMatchesReport': summaries_match, 'sourceValidation': current,
            'summary': {k: summary.get(k) for k in
                ('battleStatus', 'clock', 'allEnemiesEliminated', 'ownAlive', 'ownHealth',
                 'mainSalvos', 'mainBarrels', 'fullBatterySalvos', 'ownNavigationContacts',
                 'incomingTorpedoHits', 'elapsedSeconds', 'clientInputs')},
            'liveCombatAcceptance': False}


def completed_live_trials(root, cache):
    trials, excluded = [], []
    for directory in sorted((root/'evidence/telemetry/trials').glob('director-training-*')):
        relative = directory.relative_to(root).as_posix()
        summary = read(root, relative+'/director-training-summary.json')
        if not isinstance(summary, dict) or not summary.get('completion'):
            excluded.append({'capture': directory.name,
                'reason': 'no finalized readable summary; not credited as completed'})
            continue
        shots = summary.get('shots') or []
        reserved = (summary.get('scope_budget') or {}).get('reserved') or {}
        recovery = summary.get('stop_recovery') or {}
        shutdown = summary.get('secondary_shutdown') or {}
        downs = sum((s.get('input_progress') or {}).get('mouse_downs_confirmed', 0) for s in shots)
        not_started = summary.get('accepted_decisions') == 0 and summary.get('scope_budget') is None
        zero_inputs = (not_started and not shots and summary.get('camera_mouse_packets_all_owners') == 0
            and summary.get('camera_key_pulses') == 0 and not recovery.get('input_receipts')
            and not shutdown.get('input_receipts'))
        witness = read(root, relative+'/ui-terminal-witness.json')
        trials.append({'capture': directory.name,
            'summary': reference(root, relative+'/director-training-summary.json'),
            'completion': summary['completion'], 'failure': summary.get('failure'),
            'framesArchived': summary.get('frames_archived'),
            'acceptedDecisions': summary.get('accepted_decisions'),
            'expiredDecisions': summary.get('expired_decisions'),
            'navigationEnabled': summary.get('navigation_enabled'),
            'secondaryEnabledForTrial': summary.get('secondary_lock_enabled', False),
            'consumablesEnabledForTrial': summary.get('consumables_enabled', False),
            'stoppedObserved': summary.get('stopped_observed') is True,
            'secondaryDisabledObserved': shutdown.get('disabled_observed') is True,
            'probePauseRequested': summary.get('probe_pause_requested') is True,
            'confirmedMainMouseDowns': downs,
            'completeMainInputEvents': sum(s.get('input_sequence_complete') is True for s in shots),
            'partialMainInputEvents': sum(s.get('input_partial') is True for s in shots),
            'observedAllExpectedMountReloadEvents': sum(
                s.get('all_expected_aimed_guns_entered_reload') is True for s in shots),
            'mainActorMousePackets': summary.get('main_mouse_packets'),
            'allOwnerCameraMousePackets': summary.get('camera_mouse_packets_all_owners'),
            'cameraKeyPulses': summary.get('camera_key_pulses'),
            'reservedNavigationPulses': reserved.get('navigation_inputs', 0 if not_started else None),
            'reservedSecondaryLocks': reserved.get('secondary_locks', 0 if not_started else None),
            'recoveryKeyReceipts': len(recovery.get('input_receipts') or []),
            'secondaryShutdownKeyReceipts': len(shutdown.get('input_receipts') or []),
            'zeroControllerInputsRecorded': zero_inputs,
            'inputCountsScope': 'Recorded controller only; reservations are not confirmations. Setup/manual inputs are excluded.',
            'consumableAcknowledgments': summary.get('consumable_acknowledgments') or [],
            'terminalReceipt': summary.get('battle_terminal'),
            'uiTerminalWitness': {'report': reference(root, relative+'/ui-terminal-witness.json'),
                                  'record': witness} if witness else None,
            'sourceHashesUnchangedDuringCapture': summary.get('source_hashes_unchanged'),
            'strategicKernelDuringCapture': (summary.get('source_hashes') or {}).get('wows_autopilot/sustained_tactics.js'),
            'currentRuntimeSourceComparison': source_status(root, summary.get('source_hashes'), cache)})
    return trials, excluded


def build_report(root=ROOT):
    root, cache = Path(root), {}
    audit = read(root, 'output/full-battle/audit.json', {})
    nominal = []
    for identity in NOMINAL_IDS:
        for incoming in (False, True):
            case = next((c for c in audit.get('cases', [])
                         if c.get('id') == identity and c.get('incomingEnabled') is incoming), None)
            path = 'output/full-battle/'+identity+('-incoming' if incoming else '-outgoing')+'.json'
            nominal.append(offline_case(root, path, case, cache))
    six_current = len(nominal) == 6 and all(c['currentVersionAuditPassed'] for c in nominal)
    critical_audit = read(root, 'output/gear-stability/critical-audit.json', {})
    critical = [offline_case(root, c['file'], c, cache)
                for c in critical_audit.get('cases', []) if c.get('file')]
    live, pending = completed_live_trials(root, cache)
    by_capture = {c['capture']: c for c in live}
    audit_snapshot = read(root, 'output/overall-goal-evidence-audit.json', {})
    coverage = deepcopy(audit_snapshot.get('goal_components') or [])
    consumables = read(root, 'output/consumable-training-binding-checks.json', {})
    consumable_sources = source_status(root, consumables.get('source_sha256'), cache)
    activation_evidence = [{'capture': c['capture'], 'acknowledgment': ack}
        for c in live for ack in c['consumableAcknowledgments']
        if ack.get('kind') == 'consumable_acknowledgment' and ack.get('confirmed') is True
        and ack.get('reason') == 'new_active_or_charge_edge']
    activated = {name: any(e['acknowledgment'].get('name') == name for e in activation_evidence)
                 for name in ('damage_control', 'repair', 'hydro')}
    for item in coverage:
        if item.get('objective') == '消耗品、弹种和其他火力执行':
            item.update(
                established='AP→HE→AP选择与装填已实测；当前限定R/T门控及新帧ACK链已做离线验证；历史旧控制器有T激活ACK。',
                not_established='当前director的R/T真实激活与承伤生存闭环、Y水听和自身鱼雷联合实机仍未验收；开启配置不等于发生过输入或ACK。',
                evidence_level='live_ammo_component_plus_offline_scoped_RT_binding',
                updated_evidence='output/consumable-training-binding-checks.json')
            if activation_evidence:
                item['established'] += ' 已完成director记录中的激活ACK：'+', '.join(n for n, ok in activated.items() if ok)+'。'
                item['not_established'] = '消耗品真实效果/生存闭环及未列为已确认的动作仍需验收；自身鱼雷联合实机未验收。'
    terminal = read(root, 'output/training-terminal-replay.json', {})
    gear = read(root, 'output/gear-stability/review.json', {})
    ammo_replay = read(root, 'output/ammunition-feedback-live-replay.json', {})
    ammo_live = read(root, 'evidence/telemetry/trials/ammo-observation-20261205T101140Z/ammo-trial-summary.json', {})
    meaningful = [c for c in live if c['uiTerminalWitness'] or
                  (c['failure'] is None and (c['confirmedMainMouseDowns'] > 0
                                           or (c['allOwnerCameraMousePackets'] or 0) > 0))]
    kernel = sha(root, 'wows_autopilot/sustained_tactics.js')
    recognized_terminal = [c for c in live if (c['terminalReceipt'] or {}).get('recognized') is True]
    kernel_live = [c['capture'] for c in live if c['strategicKernelDuringCapture'] == kernel
                   and c['confirmedMainMouseDowns'] > 0]
    if recognized_terminal:
        latest_terminal_id = recognized_terminal[-1]['capture']
        for item in coverage:
            if item.get('objective') == '从正常出生点开局选线、接敌、消灭后转场及搜索':
                item['not_established'] = ('正常非对称出生至接敌、击沉后前往另一真实战场及失联搜索仍未验收；'
                    '122843终局处理缺口的后续复测已有配对inactive回执，见'+latest_terminal_id+'。')
            elif item.get('objective') == '敌我体位/火力扇面/目标耦合及船钟操舵':
                item['not_established'] = ('有还击、多目标交叉火力、突进小船、真实来雷及不同出生布置仍未验收；'
                    '新换钟内核已在'+latest_terminal_id+'执行，稳定性量化与新镜头需求需分别验收。')
            elif item.get('objective') == '自动终局/回港/非对称连战/三箱停止':
                item['established'] += ' 后续训练已识别配对battle_not_active回执并结束runner；UI胜利仍为独立证据。'
    state = {
        'schemaVersion': 2, 'generatedAtUtc': datetime.now(timezone.utc).isoformat(),
        'goalStatus': 'active', 'fullGoalAccepted': False, 'realUnattendedCombatAccepted': False,
        'formalAsymmetricContinuityAccepted': False, 'dailyThreeContainersStopAccepted': False,
        'currentMilestone': ('moving_unarmed_training_victory_with_bound_terminal_receipt_reload_camera_refinement_pending'
            if recognized_terminal else 'bounded_live_main_secondary_navigation_demonstrated_full_goal_pending'),
        'liveAuthorization': '允许自动恢复所有测试',
        'liveTestsAuthorized': True, 'liveGameOperationPaused': False,
        'authorizationScope': 'User-requested test pause was lifted. This report is not an input permit; current bounded execution scopes still apply.',
        'controllerRunning': None, 'probeSamplingActive': None,
        'runtimeStateScope': 'Evidence reporting only: current processes, client UI and installed probe are not observed by this script.',
        'reportingScriptNativeInputs': 0,
        'inputAccounting': {'offlineSimulationClientInputs': 0,
            'historicalLiveInputsExist': any(c['confirmedMainMouseDowns'] > 0 for c in live),
            'liveCountsReportedPerCapture': True, 'globalLiveInputTotal': None,
            'reasonNoGlobalTotal': 'Older acquisition logs and setup/manual inputs are incomplete; the whole project must not be labelled clientInputs=0.'},
        'completed': [
            'Real bounded director camera, navigation, main firing and observed stop have completed in training.',
            'AP→HE→AP selection and full UI reload cycles were recorded; selection ACK is distinct from loaded readiness.',
            'Four loaded-and-aimed mounts and four subsequent reload transitions were verified before three-salvo trials.',
            'Fast own-weapon observations, target leases and continuous camera execution are connected to the real input owner.',
            'Secondary on/off state, priority-click ACK, joint main/secondary output and single unarmed-target UI victories were observed.',
            'Current offline map evidence is rechecked against implementation and input hashes on every report regeneration.'],
        'offline': {'scope': 'Synthetic maps and uncalibrated expected incoming damage; not live survival probability.',
            'currentSustainedTacticsSha256': kernel, 'sixNominalCurrentVersionPassed': six_current,
            'audit': reference(root, 'output/full-battle/audit.json'), 'nominalScenarios': nominal,
            'criticalCases': critical, 'clientInputs': 0,
            'policyComparison': {'artifact': reference(root, 'output/full-battle/policy-comparison.json'),
                'interpretation': 'Historical comparison; no blanket current-version or global-optimality claim is inherited.'}},
        'wholeBattleAuditPassed': six_current,
        'live': {'scope': 'Finalized bounded training captures; historical validation applies to captured versions and conditions.',
            'completedCaptures': live, 'unfinishedOrStagedCapturesNotCredited': pending,
            'latestFinalizedAttempt': live[-1]['capture'] if live else None,
            'latestMeaningfulCompletedEvidence': meaningful[-1]['capture'] if meaningful else None,
            'latestFinalizedRunnerEnded': bool(live),
            'runnerEndIsNotUserPause': True,
            'latestBoundTerminalReceiptCapture': recognized_terminal[-1]['capture'] if recognized_terminal else None,
            'ammunition': {'capture': ammo_live.get('capture_id'), 'completed': ammo_live.get('completed'),
                'nativeKeyPulses': ammo_live.get('native_key_pulses'),
                'fullUiReloadRoundTrip': (ammo_replay.get('feedback_replay') or {}).get('complete_forced_reload_round_trip'),
                'report': reference(root, 'output/ammunition-feedback-live-replay.json')},
            'moving122843': {'capture': by_capture.get('director-training-20261205T122843Z'),
                'review': reference(root, 'output/director-moving-navigation-live-review.json'),
                'actualArchivedTerminalPair': terminal.get('actual_archived_terminal_pair'),
                'syntheticReconstructionIsNotLiveTerminalAcceptance': True,
                'interpretation': 'Enemy death and an independent UI victory witness exist. The host overwrote the original pause, so the real archived terminal receipt pair remains unverified. No physical-stop claim is substituted.'}},
        'latestOfflineFixes': {
            'terminalReplay': reference(root, 'output/training-terminal-replay.json'),
            'terminalReplayClassifierMatchesCurrent': terminal.get('classifier_source_sha256') == sha(root, 'wows_autopilot/training_terminal.py'),
            'gearStability': reference(root, 'output/gear-stability/review.json'),
            'gearKernelMatchesCurrent': (gear.get('sources') or {}).get('current') == kernel,
            'currentKernelExecutedInCompletedLiveCaptures': kernel_live,
            'boundTerminalReceiptsInCompletedLiveCaptures': [c['capture'] for c in recognized_terminal],
            'liveRetestAcceptance': 'Bound terminal receipts are credited only from completed summaries. Gear stability metrics and requested reload-camera changes remain separate acceptance items.'},
        'currentDevelopmentFocus': {
            'task': 'Post-shot scope exit and coarse target tracking during reload, then scope/final aim near readiness.',
            'basis': 'Latest user steering relayed by the parent; implementation work is not a user-requested test pause.',
            'liveAcceptanceClaimed': False},
        'consumableIntegration': {
            'report': reference(root, 'output/consumable-training-binding-checks.json'),
            'recordedOfflineChecks': consumables.get('checks'), 'sourceValidation': consumable_sources,
            'currentDirectorLiveRTActivationAccepted': activated['damage_control'] and activated['repair'],
            'liveActivationConfirmedByName': activated, 'liveActivationEvidence': activation_evidence,
            'scope': 'R/T is wired and offline-tested; enabled flags alone do not establish live activation. Hydro is outside this acceptance.'},
        'overallEvidenceAudit': {
            'report': reference(root, 'output/overall-goal-evidence-audit.json'),
            'snapshotAsOfCapture': audit_snapshot.get('as_of_known_capture'), 'goalCoverage': coverage,
            'supersededSnapshotStatements': [
                {'statement': 'six nominal reports still retain old37118 source', 'currentStatus': six_current,
                 'replacementEvidence': 'offline.nominalScenarios hashes and output/full-battle/audit.json'},
                {'statement': 'current director runtime excludes R/T entirely',
                 'replacementEvidence': 'consumableIntegration: scoped implementation/offline tests, distinct from live activation'}]},
        'nextMilestones': [
            {'task': 'Implement and validate requested post-shot zoom-out/coarse reload tracking.',
             'acceptance': 'Continuous target ownership, bounded handoff and timely final aim; completed prior in-scope trials do not verify the new behavior.'},
            {'task': 'Review telegraph stability and continue terminal regression checks.',
             'acceptance': 'Actual gear/input ACK records and original terminal receipts; no post-death push or inappropriate post-terminal cleanup.'},
            {'task': 'Complete a bounded armed moving-target case with R/T activation evidence when needed.',
             'acceptance': 'Enemy fire, own damage, selected consumable activation ACK and terminal outcome; unarmed full health is not survival validation.'},
            {'task': 'Test multiple armed opponents and the coupled posture/side/target relationship.',
             'acceptance': 'Threat-driven target/sector changes, appropriate different main/secondary targets, torpedo approaches and full-roster result.'},
            {'task': 'Validate real island-map spawning, routes, transfers, search and projectile clearance.',
             'acceptance': 'Actual terrain/mount/visibility evidence; synthetic circles are insufficient.'},
            {'task': 'Connect real port progress, asymmetric queue, consecutive battles and three-container stop.',
             'acceptance': 'Current daily progress, at least two complete live loops, verified stop threshold and measured intervention/call cost.'}],
        'limits': [
            'Historical live evidence and current-runtime hash agreement are distinct and reported separately.',
            'Single stationary/moving unarmed Yamato victories do not establish armed or multi-opponent unattended combat.',
            'Inactivity alone does not establish victory or distinguish disconnects; UI witnesses remain independent.',
            'Offline aiming, incoming damage and obstacles are declared models, not measured live accuracy or survival.',
            'This reporting script never starts controllers, changes plans, resumes the probe or sends input.']}
    return state


def main():
    state = build_report()
    (ROOT/OUTPUT).write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps({'goalStatus': state['goalStatus'], 'sixNominalCurrent': state['wholeBattleAuditPassed'],
        'finalizedLiveCaptures': len(state['live']['completedCaptures']),
        'unfinishedCapturesNotCredited': len(state['live']['unfinishedOrStagedCapturesNotCredited']),
        'latestFinalizedAttempt': state['live']['latestFinalizedAttempt'],
        'realUnattendedCombatAccepted': False, 'reportingScriptNativeInputs': 0}))


if __name__ == '__main__':
    main()

