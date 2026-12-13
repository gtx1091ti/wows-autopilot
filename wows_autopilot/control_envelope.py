"""Keep tactical allowances separate from measured/model uncertainty.

Bounds must be supplied with evidence. This checker never enlarges a tactical
allowance to accommodate model error, and missing bounds are not zero error.
"""
from dataclasses import dataclass,asdict
from math import isfinite
import hashlib,json
from pathlib import Path
from copy import deepcopy

MODEL_SOURCE_FILES=('control_rollout.py','propulsion.py','motion_dynamics.py','heading_capture.py','heading_trial.py','actuator_profile.py','navigation_receipts.py')


def model_source_hashes():
    root=Path(__file__).resolve().parent
    return {name:hashlib.sha256((root/name).read_bytes()).hexdigest() for name in MODEL_SOURCE_FILES}


def physics_signature(candidate):
    calibration=candidate.get('propulsion_calibration') or {}
    payload={'parameters':candidate['parameters'],'actuator':candidate.get('actuator'),
             'propulsion':calibration.get('parameters'),'profile_binding':calibration.get('profile_binding')}
    return hashlib.sha256(json.dumps(payload,sort_keys=True,separators=(',',':')).encode()).hexdigest()


class StoppingErrorEnvelope:
    def __init__(self,candidate):
        self.validation=candidate['control_validation']
        if self.validation['physics_signature']!=physics_signature(candidate):raise ValueError('stopping bound/model mismatch')
        if self.validation.get('model_code_sha256')!=model_source_hashes():raise ValueError('stopping envelope/model code mismatch; revalidate forecasts')
        previous=0.
        for row in self.validation['stopping_position_bounds']:
            speed,bound=row['up_to_speed_knots'],row['error_bound_km']
            if not isfinite(speed) or speed<=previous or not isfinite(bound) or bound<0:raise ValueError('ordered finite stopping bounds required')
            previous=speed
        if previous<=0:raise ValueError('stopping validation coverage required')
        self.maximum_speed_knots=previous

    def __call__(self,state,brake_gear):
        if state.speed_knots<-.5 or brake_gear not in self.validation['supported_brake_gears']:return None
        for row in self.validation['stopping_position_bounds']:
            if abs(state.speed_knots)<=row['up_to_speed_knots']:return row['error_bound_km']
        return None


class TrajectoryErrorEnvelope:
    """Upper-step empirical bounds, with explicit state and horizon coverage."""
    def __init__(self,report,candidate):
        if report['physics_signature']!=physics_signature(candidate) or report['model_code_sha256']!=model_source_hashes():
            raise ValueError('trajectory envelope/model mismatch')
        self.report=deepcopy(report);self.rows=self.report['bounds']
        self.speed_range=self.report['supported_speed_range_knots'];self.gears=set(self.report['supported_telegraph_states'])
        if len(self.speed_range)!=2 or not all(isfinite(v) for v in self.speed_range) or self.speed_range[0]>self.speed_range[1]:
            raise ValueError('finite ordered trajectory speed coverage required')
        if not self.gears or not self.gears.issubset({-1,0,1,2,3,4}):raise ValueError('valid trajectory telegraph coverage required')
        required={'longitudinal_km','lateral_km','heading_deg','speed_knots'};previous={};last=0.
        if not self.rows:raise ValueError('trajectory prediction bounds required')
        for row in self.rows:
            horizon=row['horizon_seconds'];values=row['error_bounds']
            if not isfinite(horizon) or horizon<=last:raise ValueError('strictly increasing finite trajectory horizons required')
            if not required.issubset(values) or set(values)-required-{'arrival_seconds'}:
                raise ValueError('complete pose error bounds required')
            for key,value in values.items():
                if not isfinite(value) or value<previous.get(key,0.):raise ValueError('finite nonnegative monotone error bounds required')
            previous=values;last=horizon

    def at(self,seconds,state):
        if not isfinite(seconds) or seconds<0:return None
        if not self.speed_range[0]<=state.speed_knots<=self.speed_range[1] or state.engine_previous_gear not in self.gears:return None
        for row in self.rows:
            if seconds<=row['horizon_seconds']+1e-9:return MotionDeviation(**row['error_bounds'])
        return None


@dataclass(frozen=True)
class MotionDeviation:
    longitudinal_km: float | None=None
    lateral_km: float | None=None
    heading_deg: float | None=None
    speed_knots: float | None=None
    arrival_seconds: float | None=None


@dataclass(frozen=True)
class PredictionErrorBounds:
    error: MotionDeviation
    evidence_id: str
    supported: bool=True
    assurance: str='empirical validation bound; not a universal formal guarantee'


class TacticalControlEnvelope:
    def __init__(self,allowed:MotionDeviation,*,purpose):
        self.allowed=asdict(allowed);self.purpose=purpose
        if not purpose or not any(v is not None for v in self.allowed.values()):raise ValueError('explicit tactical purpose and allowances required')
        if any(v is not None and (not isfinite(v) or v<=0) for v in self.allowed.values()):raise ValueError('positive finite tactical allowances required')

    def evaluate(self,nominal:MotionDeviation,bounds:PredictionErrorBounds):
        deviations=asdict(nominal);uncertainty=asdict(bounds.error);margins={};reasons=[]
        if not bounds.supported or not bounds.evidence_id:reasons.append('prediction_bound_not_supported')
        for key,allowed in self.allowed.items():
            if allowed is None:continue
            value,error=deviations[key],uncertainty[key]
            if value is None or error is None or not isfinite(value) or not isfinite(error) or error<0:
                reasons.append('missing_or_invalid_bound:'+key);continue
            value=(value+180)%360-180 if key=='heading_deg' else value
            margin=allowed-abs(value)-error;margins[key]={'allowance':allowed,'nominal_error':abs(value),'uncertainty':error,'remaining':margin,'fraction':margin/allowed}
            if margin<0:reasons.append('envelope_exceeded:'+key)
        minimum=min((r['fraction'] for r in margins.values()),default=None)
        return {'permitted':not reasons,'purpose':self.purpose,'evidence_id':bounds.evidence_id,
                'margins':margins,'minimum_margin_fraction':minimum,'near_boundary':minimum is not None and minimum<.2,
                'reasons':reasons,'allowances_automatically_relaxed':False,'control_authority':False}
