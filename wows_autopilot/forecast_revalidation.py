"""Validate asynchronous predictions, then anchor them to a newer observed pose.

No new physics rollout runs in this path. Existing speed/power history remains
in the worker forecast; current position and orientation are measured anew.
"""
from dataclasses import replace
from math import cos, sin, hypot, isfinite, pi
from .path_intercept import TargetPath
from .motion_observation import SPEED_SOURCES,predicted_observed_speed,predicted_observed_turn_rate


class RebasedTargetPath(TargetPath):
    """Exact time/rigid-pose view; do not copy hundreds of points per branch."""
    def __init__(self, source, lag, kind, origin, destination, angle):
        self.source=source;self.lag=lag;self.kind=kind;self.origin=origin;self.destination=destination
        self.angle=angle;self.c=cos(angle);self.s=sin(angle)
        self.duration=source.times[-1]-lag
        if not 0 <= lag < source.times[-1] or kind not in ('position','heading','speed'):
            raise ValueError('invalid trajectory rebase')

    def at(self,t):
        if not isfinite(t) or not 0 <= t <= self.duration:
            raise ValueError('target path does not cover flight time')
        x,z=self.source.at(min(self.source.times[-1],t+self.lag))
        if self.kind=='position':
            x,z=x-self.origin[0],z-self.origin[1]
            return (self.destination[0]+self.c*x+self.s*z,self.destination[1]-self.s*x+self.c*z)
        return (x+self.angle,z) if self.kind=='heading' else (x,z)

    @property
    def times(self):
        return [0.]+[t-self.lag for t in self.source.times if t>self.lag+1e-9]

    @property
    def points(self):
        return tuple((t,*self.at(t)) for t in self.times)


def revalidate_forecast(world, result, observations, *, speed_source,
                        max_age_s=2., speed_tolerance_knots=1.5,
                        position_tolerance_m=25., heading_tolerance_degrees=3.,turn_rate_tolerance_deg_s=.25):
    inference = result['inference']
    context = world.source_session+'/'+str(world.battle_serial)
    target_id = inference['target_id']
    target = next((s for s in world.ships if s.entity_id == target_id and s.alive), None)
    if context != inference['context'] or target is None or target.parameter_id != inference['ship_parameter_id']:
        raise ValueError('forecast belongs to another battle or target')
    if speed_source not in SPEED_SOURCES or speed_source != inference['speed_source']:
        raise ValueError('aligned motion speed source required')
    has_turn_rate=bool(observations) and all('turn_rate_window' in o for o in observations)
    if any('turn_rate_window' in o for o in observations) and not has_turn_rate:
        raise ValueError('turn-rate observations must cover validation history')
    limits = (speed_tolerance_knots, position_tolerance_m, heading_tolerance_degrees)
    if has_turn_rate:limits+=(turn_rate_tolerance_deg_s,)
    if not all(isfinite(v) and v > 0 for v in (*limits, max_age_s)) or max_age_s > 5:
        raise ValueError('bounded forecast lifetime and positive tolerances required')
    lag = world.game_clock-inference['observed_at']
    base = {'predictions': (), 'inference_source_frame': inference['source_frame'],
            'source_frame': world.sequence, 'lag_seconds': lag, 'diagnostics': [],
            'input_sent': False, 'weapon_release_authorized': False}
    if not 0 <= lag <= max_age_s or world.sequence < inference['source_frame']:
        return dict(base, state='forecast_expired')
    if not observations or len(observations) > 12:
        raise ValueError('bounded fresh observation sequence required')
    latest = observations[-1]
    if (latest['sequence'], latest['game_clock']) != (world.sequence, world.game_clock):
        raise ValueError('validation must reach the current world observation')
    if target.metric_xz_km is None or tuple(latest['position_km']) != tuple(target.metric_xz_km):
        raise ValueError('validation position differs from current target')
    for row in observations:
        if not all(isfinite(v) for v in (row['game_clock'], row['speed_knots'], row['heading_radians'], *row['position_km'])):
            raise ValueError('finite motion observations required')
        if not inference['observed_at'] <= row['game_clock'] <= world.game_clock or row['sequence'] < inference['source_frame']:
            raise ValueError('validation observations predate inference')
    if any(b['sequence'] <= a['sequence'] or not 0 < b['game_clock']-a['game_clock'] <= 1
           for a,b in zip(observations, observations[1:])):
        raise ValueError('out-of-order or gapped validation observations')
    # Every interval since the worker epoch must have an observed endpoint.
    if observations[0]['game_clock']-inference['observed_at'] > 1:
        return dict(base, state='validation_observation_gap')
    forecasts = result['forecast']['predictions']
    if not forecasts:
        return dict(base, state=result['forecast']['state'])
    kept = []
    diagnostics = []
    for prediction in forecasts:
        if (prediction.context, prediction.target_id, prediction.source_frame, prediction.observed_at) != (
                context, target_id, inference['source_frame'], inference['observed_at']):
            raise ValueError('prediction identity differs from inference')
        if prediction.heading_path is None or prediction.speed_path is None or prediction.path.times[-1] <= lag:
            return dict(base, state='forecast_motion_data_missing')
        errors = []
        for row in observations:
            t = row['game_clock']-prediction.observed_at
            position = prediction.path.at(t)
            heading = prediction.heading_path.at(t)[0]
            measured_speed=predicted_observed_speed(prediction.path,prediction.speed_path,
                lambda t:prediction.heading_path.at(t)[0],row,prediction.observed_at,speed_source)
            error=(abs(measured_speed-row['speed_knots']),
                hypot(position[0]-row['position_km'][0], position[1]-row['position_km'][1])*1000,
                abs((heading-row['heading_radians']+pi)%(2*pi)-pi)*180/pi)
            if has_turn_rate:
                error+=(abs(predicted_observed_turn_rate(lambda t:prediction.heading_path.at(t)[0],row,prediction.observed_at)-row['turn_rate_rad_s'])*180/pi,)
            errors.append(error)
        worst = tuple(max(e[i] for e in errors) for i in range(len(limits)))
        accepted = all(e <= limit for e,limit in zip(worst, limits))
        diagnostics.append({'model': prediction.model_id, 'maximum_speed_error_knots': worst[0],
            'maximum_position_error_m': worst[1], 'maximum_heading_error_degrees': worst[2],
            'maximum_turn_rate_error_deg_s':worst[3] if has_turn_rate else None,'compatible': accepted})
        if not accepted:
            continue
        origin = prediction.path.at(lag)
        angle = (latest['heading_radians']-prediction.heading_path.at(lag)[0]+pi)%(2*pi)-pi
        def shifted(path, kind):
            if path is None:
                return None
            return RebasedTargetPath(path,lag,kind,origin,latest['position_km'],angle)
        kept.append(replace(prediction, source_frame=world.sequence, observed_at=world.game_clock,
            source=prediction.source+f'; revalidated from frame {prediction.source_frame}, pose anchored after {lag:.3f}s',
            path=shifted(prediction.path,'position'), impact_path=shifted(prediction.impact_path,'position'),
            heading_path=shifted(prediction.heading_path,'heading'), speed_path=shifted(prediction.speed_path,'speed')))
    return dict(base, state='revalidated_current_forecasts' if kept else 'new_motion_rejects_all_forecasts',
                predictions=tuple(kept), diagnostics=diagnostics,
                original_candidate_count=len(forecasts), retained_candidate_count=len(kept),
                future_controls_assumed_held=True)
