"""Shot-bound camera phases; countdown estimates never authorize firing."""
from math import isfinite
from statistics import median


def number(value):
    return type(value) in (int, float) and isfinite(value)


class ReloadViewCycle:
    def __init__(self, nominal_reload_seconds=None, preaim_seconds=5., *, duration_source='unknown'):
        if nominal_reload_seconds is not None and (not number(nominal_reload_seconds) or not .5 <= nominal_reload_seconds <= 120):
            raise ValueError('bounded nominal reload estimate required')
        if not number(preaim_seconds) or not 0 <= preaim_seconds <= 15:
            raise ValueError('bounded preaim lead time required')
        self.nominal = nominal_reload_seconds
        self.preaim_seconds = preaim_seconds
        self.duration_source = duration_source
        self.context = None
        self.seen = set()
        self.cycle = None
        self.durations = []
        self.events = []

    def bind(self, world):
        context = (world.source_session, world.battle_serial, world.own_id)
        if self.context != context:
            self.context = context
            self.seen.clear()
            self.cycle = None
            self.durations.clear()

    def observe_shots(self, shots, world, now_game):
        self.bind(world)
        if not number(now_game):
            raise ValueError('finite reload-view clock required')
        for shot in shots:
            if shot.get('input_inserted') is not True or tuple(shot.get('context', ())) != self.context[:2]:
                continue
            key = (*self.context[:2], shot.get('number'))
            if key in self.seen:
                if self.cycle and self.cycle['shot']==key and shot.get('ready_without_reload'):
                    self.cycle['not_fired']={int(i) for i in shot['ready_without_reload']}
                continue
            stamp = shot.get('input_game_clock')
            if not number(stamp) or stamp > now_game:
                raise ValueError('confirmed shot needs a current input timestamp')
            ids = shot.get('aimed_ready_guns_before') or shot.get('ready_guns_before') or []
            if any(type(i) is not int or i < 0 for i in ids):
                raise ValueError('invalid shot gun identities')
            self.seen.add(key)
            estimate = median(self.durations[-3:]) if self.durations else self.nominal
            self.cycle = {'shot': key, 'shot_at': stamp, 'guns': frozenset(ids), 'phase': 'wide_reload',
                'salvo': shot.get('fire_mode')=='salvo', 'seen_reload': set(), 'pending_ready': set(),
                'not_fired':{int(i) for i in shot.get('ready_without_reload',{})},
                'estimate': estimate, 'busy_at': None, 'learned': False, 'last_frame': None,
                'reason': 'confirmed_shot_input', 'remaining_source': 'observed_reload_edges_estimate' if self.durations else self.duration_source,
                'estimate_source': 'observed_reload_edges_estimate' if self.durations else self.duration_source,
                'remaining_seconds': estimate, 'real_countdown_used': False}
            self.events.append({'kind': 'reload_view_cycle_started', 'shot_number': shot.get('number'),
                'game_clock': now_game, 'shot_at': stamp, 'estimated_reload_seconds': estimate,
                'estimate_source': self.cycle['remaining_source'], 'weapon_release_authorized': False})

    def _remaining(self, observation, world, now_game, ui):
        c = self.cycle
        if not isinstance(observation, dict) or observation.get('state') != 'decoded_reload_observation' or observation.get('unit_semantics_verified') is not True:
            return None
        if (tuple(observation.get('context', ())) != self.context[:2] or observation.get('own_id') != world.own_id or
                observation.get('source_frame') != world.sequence or not number(observation.get('observed_at')) or
                not 0 <= now_game-observation['observed_at'] <= .75 or observation['observed_at'] <= c['shot_at']):
            return None
        values = observation.get('remaining_seconds_by_gun')
        if not isinstance(values, dict) or not c['guns']:
            return None
        if (isinstance(ui,dict) and ui.get('state')=='decoded_ui_observation' and
                ui.get('source_frame')==world.sequence and
                ui.get('context')==world.source_session+'/'+str(world.battle_serial)):
            aligned=[g['ui_gun_id'] for g in ui.get('guns',[]) if g.get('state_name')=='RELOAD'
                     and g.get('aim_ready_from_ui') is True and not g.get('unreachable') and not g.get('invalid')]
            timers=[values.get(i,values.get(str(i))) for i in aligned]
            if timers and all(number(v) and 0<=v<=120 for v in timers):
                earliest = min(timers)
                return earliest, frozenset(i for i, value in zip(aligned, timers) if value == earliest)
        relevant = [values.get(i, values.get(str(i))) for i in c['guns']]
        if any(not number(v) or not 0 <= v <= 120 for v in relevant):
            return None
        # This schedules a camera transition only. Actual ready/aligned guns
        # and the existing final-fire checks remain authoritative.
        return max(relevant), c['guns']

    def observe(self, world, ui, now_game, *, reload_observation=None, ready_reopen_allowed=False):
        self.bind(world)
        c = self.cycle
        if c is None:
            progress=reload_observation or {}
            rows=list((progress.get('progress_by_gun') or {}).values())
            if (self.nominal and rows and progress.get('state') in ('reload_progress_candidate','decoded_reload_observation')
                    and progress.get('source_frame')==world.sequence and progress.get('own_id')==world.own_id
                    and tuple(progress.get('context',()))==self.context[:2]
                    and number(progress.get('observed_at')) and 0<=now_game-progress['observed_at']<=.75
                    and all(r.get('state')=='RELOAD' and number(r.get('max')) and r['max']>0
                            and number(r.get('value')) and 0<=r['value']<=r['max'] for r in rows)):
                values=progress.get('remaining_seconds_by_gun') or {}
                measured=(progress.get('unit_semantics_verified') is True and
                          progress.get('state')=='decoded_reload_observation' and
                          len(values)==len(rows) and all(number(v) and 0<=v<=120 for v in values.values()))
                remaining=min(values.values()) if measured else min(self.nominal*(1-r['value']/r['max']) for r in rows)
                wide=remaining>self.preaim_seconds
                return dict(self.status(),phase='wide_reload' if wide else 'scope_preaim',wide_reload=wide,
                    reason='initial_battery_loading',remaining_seconds=remaining,
                    real_countdown_used=measured,
                    remaining_source='verified_live_reload_countdown' if measured else 'initial_reload_fraction_times_nominal_estimate')
            return self.status()
        phase_before = c['phase']
        if not number(now_game) or not 0 <= now_game-world.game_clock <= .75:
            raise ValueError('fresh world required for reload view')
        valid_ui = (isinstance(ui, dict) and ui.get('state') == 'decoded_ui_observation' and
            ui.get('source_frame') == world.sequence and ui.get('context') == world.source_session+'/'+str(world.battle_serial))
        fresh_ui = valid_ui and c['last_frame'] != world.sequence and world.game_clock > c['shot_at']
        if fresh_ui:
            c['last_frame'] = world.sequence
            states = {g['ui_gun_id']: g.get('state_name') for g in ui.get('guns', [])}
            c['seen_reload'].update(i for i in c['guns'] if states.get(i)=='RELOAD')
            if c['seen_reload'] and c['busy_at'] is None:
                c['busy_at'] = world.game_clock
            aimed={i for i in ui.get('ui_ready_and_aimed_gun_ids') or () if states.get(i)=='READY'}
            # A double-click volley reaches the gun UI one turret at a time.
            # READY from a participating turret can still be its pre-shot
            # state. A true spare, or a gun with a new READY edge, can be
            # used immediately. For a split salvo, require a second frame.
            unsettled=(aimed & c['guns'])-c['seen_reload'] if c['salvo'] else set()
            available=(aimed-unsettled) | (unsettled & c['pending_ready'])
            c['pending_ready']=unsettled if c['seen_reload'] else set()
            if aimed & c.get('not_fired',set()):
                # Camera scheduling only. A new order still has to acquire,
                # aim and pass every final release check independently.
                c.update(phase='scope_preaim', reason='ready_without_reload')
            elif ready_reopen_allowed is True and c['busy_at'] is not None and available:
                c.update(phase='scope_preaim', reason='available_unfired_guns')
            elif (c['reason']=='available_unfired_guns' and c['salvo'] and
                    all(states.get(i)=='RELOAD' for i in c['guns']) and not aimed):
                c.update(phase='wide_reload',reason='salvo_reload_confirmed')
            ready = bool(c['guns']) and c['busy_at'] is not None and all(states.get(i) == 'READY' for i in c['guns'])
            if ready:
                if not c['learned']:
                    span = world.game_clock-c['busy_at']
                    if .5 <= span <= 120:
                        self.durations.append(span)
                        self.events.append({'kind': 'reload_duration_observed', 'seconds': span,
                            'source_frame': world.sequence, 'shot_number': c['shot'][-1],
                            'semantics': 'first observed RELOAD to first all-shot-guns READY; sampled estimate'})
                    c['learned'] = True
                c.update(phase='scope_preaim', reason='actual_shot_guns_ready', remaining_seconds=0.,
                         remaining_source='actual_READY_edges', real_countdown_used=False)
        remaining, timer_guns = self._remaining(reload_observation, world, now_game, ui) or (None, c['guns'])
        if remaining is not None and (remaining > 0 or c['busy_at'] is not None):
            c.update(remaining_seconds=remaining, remaining_source='verified_live_reload_countdown', real_countdown_used=True)
        elif c['reason'] != 'actual_shot_guns_ready':
            c['remaining_seconds'] = max(0., c['shot_at']+c['estimate']-now_game) if c['estimate'] is not None else None
            c.update(remaining_source=c['estimate_source'], real_countdown_used=False)
            # A new hull may lack measured seconds/unit. A normalized same-
            # gun fraction times the current configured duration is suitable
            # for camera scheduling only, never for a release decision.
            raw=reload_observation or {}
            period=raw.get('fitted_period_s')
            if (raw.get('state')=='reload_progress_candidate' and number(period) and .5<=period<=120
                    and raw.get('source_frame')==world.sequence and raw.get('own_id')==world.own_id
                    and tuple(raw.get('context',()))==self.context[:2] and c.get('busy_at') is not None
                    and number(raw.get('observed_at')) and 0<=now_game-raw['observed_at']<=.75):
                rows=raw.get('progress_by_gun') or {}
                selected=[rows.get(str(i)) for i in c['guns']]
                if selected and all(isinstance(v,dict) and v.get('state')=='RELOAD'
                                   and number(v.get('value')) and number(v.get('max'))
                                   and v['max']>0 and 0<=v['value']<=v['max'] for v in selected):
                    c.update(remaining_seconds=max(period*(1-v['value']/v['max']) for v in selected),
                             remaining_source='fitted_period_times_remaining_fraction')
            remaining = None
        # A per-turret countdown may still belong to the previous round
        # while a salvo propagates. Revoke a forecast only when its guns
        # have cycled or are no longer usable, never on a missing sample
        # or merely because a different mount became better aligned.
        if (fresh_ui and remaining is not None and remaining > self.preaim_seconds
                and c['reason'] in ('verified_countdown_preaim_window', 'estimated_preaim_window')
                and c['busy_at'] is not None and c['guns'] <= c['seen_reload']
                and all(states.get(i) == 'RELOAD' for i in c['guns'])):
            values = reload_observation['remaining_seconds_by_gun']
            def superseded(i):
                timer = values.get(i, values.get(str(i)))
                if states.get(i) == 'READY':
                    return i not in aimed
                return states.get(i) == 'RELOAD' and number(timer) and self.preaim_seconds < timer <= 120
            if all(superseded(i) for i in c.get('preaim_guns', c['guns'])):
                c.update(phase='wide_reload', reason='preaim_reload_replaced')
                self.events.append({'kind':'reload_view_preaim_cancelled', 'game_clock':now_game,
                    'source_frame':world.sequence, 'shot_number':c['shot'][-1], 'reason':c['reason'],
                    'remaining_seconds':remaining, 'weapon_release_authorized':False})
        if c['phase'] == 'wide_reload' and c['remaining_seconds'] is not None and c['remaining_seconds'] <= self.preaim_seconds:
            c['preaim_guns'] = timer_guns
            c.update(phase='scope_preaim', reason='verified_countdown_preaim_window' if remaining is not None else 'estimated_preaim_window')
        if phase_before == 'wide_reload' and c['phase'] == 'scope_preaim':
            self.events.append({'kind': 'reload_view_preaim_window', 'game_clock': now_game,
                'reason': c['reason'], 'remaining_seconds': c['remaining_seconds'], 'weapon_release_authorized': False})
        return self.status()

    def status(self):
        c = self.cycle
        return {'phase': c['phase'] if c else 'scope_preaim', 'wide_reload': bool(c and c['phase'] == 'wide_reload'),
            'shot_number': c['shot'][-1] if c else None, 'reason': c['reason'] if c else 'no_confirmed_shot_cycle',
            'remaining_seconds': c['remaining_seconds'] if c else None,
            'remaining_source': c['remaining_source'] if c else None,
            'real_countdown_used': bool(c and c['real_countdown_used']), 'preaim_seconds': self.preaim_seconds,
            'weapon_release_authorized': False}

    def drain_events(self):
        events, self.events = self.events, []
        return events
