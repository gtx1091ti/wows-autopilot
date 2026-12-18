"""ShipBuilder-derived longitudinal propulsion; no fitted curve coefficients.

Port of WoWs-Builder-Team AccelerationCalculator (MIT), commit
538e63027a55f0d08212d985e62220043f44fe61. See THIRD_PARTY_NOTICES.md.
Turning drag is an optional approximation. Damaged engines and borders are not modeled.
"""
from dataclasses import dataclass
from math import isfinite

@dataclass(frozen=True)
class PropulsionParameters:
    max_forward: float
    max_reverse: float
    power_forward: float
    power_reverse: float
    spool_forward: float
    spool_reverse: float
    boost_forward: float
    boost_reverse: float
    boost_limit_forward: float
    boost_limit_reverse: float

    def __post_init__(self):
        values=vars(self)
        if not all(isfinite(v) for v in values.values()):raise ValueError('finite propulsion parameters required')
        if any(getattr(self,k)<=0 for k in ('max_forward','max_reverse','power_forward','power_reverse','spool_forward','spool_reverse')):
            raise ValueError('positive speed, power and spool parameters required')
        if min(self.boost_forward,self.boost_reverse,self.boost_limit_forward,self.boost_limit_reverse)<0:
            raise ValueError('negative low-speed enhancement')

    @classmethod
    def from_components(cls,hull,engine,modifiers=None,*,active_boost_logic=None):
        m=modifiers or {};boost=active_boost_logic or {};speed_multiplier=m.get('speedCoef',1.0)
        bonus=boost.get('boostCoeff',0.)
        if not isfinite(bonus) or bonus<0:raise ValueError('invalid engine boost bonus')
        # ShipBuilder ManeuverabilityDataContainer adds active boost to the
        # ordinary speed multiplier. A +5% signal and +8% boost give 1.13.
        if bonus:speed_multiplier+=bonus+m.get('boostCoeffForsage',0.)
        def enhanced(engine_key,modifier_key):
            value=boost.get(engine_key,0.)
            if not isfinite(value) or value<0:raise ValueError('invalid engine boost override')
            # Active consumable values override, rather than multiply, normal
            # low-speed enhancement. Zero is the upstream inheritance sentinel.
            return value if value else engine[engine_key]*m.get(modifier_key,1)
        maximum=hull['maxSpeed']*(1+engine['speedCoef'])
        forward=(hull['enginePower']/hull['tonnage'])**.42*speed_multiplier**2
        # The game resource supplies the ship-specific ratio directly.
        backward=forward/hull['backwardPowerCoef']*speed_multiplier**2
        return cls(maximum*speed_multiplier,(maximum/4+4.9)*speed_multiplier,forward,backward,
                   engine['forwardEngineUpTime']/2.61*m.get('engineForwardUpTime',1),
                   engine['backwardEngineUpTime']/2.61*m.get('engineBackwardUpTime',1),
                   enhanced('forwardEngineForsag','engineForwardForsagePower'),
                   enhanced('backwardEngineForsag','engineBackwardForsagePower'),
                   enhanced('forwardEngineForsagMaxSpeed','engineForwardForsageMaxSpeed'),
                   enhanced('backwardEngineForsagMaxSpeed','engineBackwardForsageMaxSpeed'))

@dataclass(frozen=True)
class PropulsionState:
    speed: float=0.0
    power: float=0.0
    previous_gear: int=0
    downshift: bool=False
    cruising: bool=False
    rebuilding: bool=False

def advance(initial,gear,parameters,duration,turn_drag_multiplier=1.0,*,cruise_turn_compensation=None,braking_turn_drag_fraction=1.,allow_turn_cruise_snap=True,require_balanced_cruise_snap=False,preserve_power_reversal=False,downshift_from_speed=False,brake_release_fraction=0.):
    if gear not in (-1,0,1,2,3,4) or not 0<duration<=3:raise ValueError('invalid gear or integration interval')
    if not all(isfinite(v) for v in (initial.speed,initial.power,turn_drag_multiplier)) or turn_drag_multiplier<1:raise ValueError('invalid propulsion state or turning drag')
    if cruise_turn_compensation is not None and (not isfinite(cruise_turn_compensation) or not 0<=cruise_turn_compensation<=2):
        raise ValueError('bounded experimental cruise compensation required')
    if not isfinite(braking_turn_drag_fraction) or not 0<=braking_turn_drag_fraction<=1:
        raise ValueError('bounded braking/turn interaction required')
    p=parameters;s=initial.speed;power=initial.power;down=initial.downshift
    cruising=initial.cruising if gear==initial.previous_gear else False
    limit=gear/4*p.max_forward if gear>=0 else -p.max_reverse
    # The detent can go down while the ship is still accelerating below
    # the new requested speed. Only cap thrust for an actual deceleration.
    if 0<gear<initial.previous_gear:
        down=not downshift_from_speed or s>=limit
    elif gear>initial.previous_gear:down=False
    # During a braking-to-ahead reversal, passing a detent speed does
    # not mean the engine has built the forward thrust to hold that speed.
    rebuilding=preserve_power_reversal and (
        initial.rebuilding if gear==initial.previous_gear else
        0<initial.previous_gear<gear<4 and power<0)
    release=brake_release_fraction if down and 0<gear<4 and cruise_turn_compensation is not None else 0.
    balance=p.power_forward*(gear/4)**2 if rebuilding or release else 0.
    remaining=duration;travel=0.0
    while remaining>1e-10:
        dt=min(.01,remaining);direction=0
        braking=release and power<0
        if braking and s<=limit:
            # A continuous, empirical hand-off. Light braking retains some
            # speed-hold thrust; a sustained reversal must spool back up.
            # Never move the measured ship to the requested detent speed.
            opposing=-power/(p.power_reverse*release)
            steady=balance*(1+cruise_turn_compensation*(1-(gear/4)**2)*(turn_drag_multiplier-1))
            power=min(p.power_forward,steady)/(1+opposing**4)
            rebuilding=True;cruising=True;release=0.
        elif rebuilding and not cruising and power>=balance:rebuilding=False
        if (cruise_turn_compensation is not None and gear!=0 and not rebuilding
                and not braking and abs(s-limit)<.06):cruising=True
        cap=p.power_forward*((gear/4)**2 if down else 1)
        if cruise_turn_compensation is not None and cruising and gear>0:
            f=gear/4
            cap=min(p.power_forward,p.power_forward*f*f*(1+cruise_turn_compensation*(1-f*f)*(turn_drag_multiplier-1)))
        holding_cruise=cruise_turn_compensation is not None and cruising and gear!=0
        if holding_cruise:
            # Once the commanded cruise regime is established, measurement
            # noise or turn-induced speed loss must not flip thrust direction.
            # A new telegraph command clears this mode above.
            if rebuilding:
                # Braking into a detent has a bounded cruise request. It does
                # not request full propulsion just because speed undershot.
                # Empirical settling after reverse thrust. A partial
                # detent needs less ramp time than a full-ahead restart.
                recovery=max(p.spool_reverse,p.spool_forward*(gear/4))
                power=min(power+dt*p.power_forward/recovery,cap)
                if power>=cap:rebuilding=False
            else:
                power=cap if gear>0 else -p.power_reverse
        elif limit>s or (rebuilding and limit==s):
            power=min(max(power,0)+dt*p.power_forward/p.spool_forward,
                      cap)
            direction=1
        elif limit<s:
            power=max(min(power,0)-dt*p.power_reverse/p.spool_reverse,-p.power_reverse)
            direction=-1
        else:power=(cap if cruise_turn_compensation is not None and cruising else p.power_forward*(gear/4)**2) if s>=0 else -p.power_reverse
        drag=-s*abs(s)/(p.max_forward**2 if s>0 else p.max_reverse**2)*(p.power_forward if s>0 else p.power_reverse)
        # Optional turning extension, not part of ShipBuilder's straight-line
        # formula. A multiplier 1 / retention**2 yields that steady speed ratio.
        if s>0:
            fraction=braking_turn_drag_fraction if power*s<0 else 1.
            drag*=1+(turn_drag_multiplier-1)*fraction
        # The upstream straight-line solver can freeze at an exact throttle
        # limit. Extra turn drag must still decelerate a ship at that limit.
        acceleration=(power+drag)*(1 if turn_drag_multiplier>1 or holding_cruise else abs(direction))
        if not holding_cruise and 0<=s<p.boost_limit_forward and power>0:acceleration=p.power_forward*p.boost_forward+drag
        elif not holding_cruise and -p.boost_limit_reverse<s<=0 and power<0:acceleration=-p.power_reverse*p.boost_reverse+drag
        new=s+dt*acceleration
        if ((limit<new and direction==1) or (limit>new and direction==-1)) and power*new>0:new=limit
        if (allow_turn_cruise_snap or not holding_cruise or turn_drag_multiplier<=1) and abs(new-limit)<.055 and abs(acceleration)<.25:
            if not (require_balanced_cruise_snap and holding_cruise and gear>0 and turn_drag_multiplier>1):
                new=limit
            elif abs(p.max_forward*(power/(p.power_forward*turn_drag_multiplier))**.5-limit)<.055:
                new=limit
        travel+=(s+new)*.5*.0026854*dt
        s=new;remaining-=dt
    return PropulsionState(s,power,gear,down,cruising,rebuilding and (cruising or power<balance)),travel
