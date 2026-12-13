"""Transport a frozen hull-relative aim without revising the firing decision."""
from dataclasses import dataclass
from .observation_expiry import ObservationExpired
from math import isfinite,isclose
from .coarse_aim_points import PARTS, ship_offset_to_world, world_offset_to_ship


@dataclass(frozen=True)
class LockedAimReference:
    context: tuple
    target_id: int
    part: str
    offset_native_ship: tuple
    native_unit_km: float
    issued_at: float
    expires_at: float

    @classmethod
    def from_decision(cls, world, decision, part, *, lifetime_s=5.):
        if part not in PARTS or not isfinite(lifetime_s) or not 0 < lifetime_s <= 5:
            raise ValueError('bounded held aim and known part required')
        if decision['source_frame'] != world.sequence:
            raise ValueError('decision must belong to the current frame')
        offset = tuple(decision['relative_offsets_native_ship_axes'][part])
        issued = decision['issued_at_game_clock']
        if len(offset) != 3 or not all(isfinite(v) for v in (*offset, issued, world.native_unit_km)) or world.native_unit_km <= 0:
            raise ValueError('finite ship-relative aim and world scale required')
        if not 0 <= issued-world.game_clock <= 1:
            raise ValueError('decision is not current')
        return cls((world.source_session, world.battle_serial), decision['target_id'], part,
                   offset, world.native_unit_km, issued, issued+lifetime_s)

    def projection(self, world, motion, now_game, *, locked_target_id, sampled_hoop_native=None,
                   projection_delay=.1):
        if (world.source_session, world.battle_serial) != self.context or motion.context[:2] != self.context:
            raise ValueError('held aim belongs to a different battle')
        if motion.target_id != self.target_id or locked_target_id != self.target_id:
            raise ValueError('held aim requires the same locked target')
        if motion.source_frame != world.sequence or motion.observed_at != world.game_clock:
            raise ValueError('current pose observation required')
        if not isclose(world.native_unit_km,self.native_unit_km,rel_tol=1e-12,abs_tol=0.):
            raise ValueError('world scale changed during held aim')
        if not all(isfinite(v) for v in (now_game, projection_delay)) or not 0 <= projection_delay <= .5:
            raise ValueError('invalid projection timing')
        if now_game>self.expires_at or now_game-motion.observed_at>1:
            raise ObservationExpired('held aim or pose expired')
        if not self.issued_at <= now_game <= self.expires_at or not 0 <= now_game-motion.observed_at <= 1:
            raise ValueError('held aim or pose expired')
        if motion.heading_radians is None or not isfinite(motion.heading_radians):
            raise ValueError('observed ship orientation required')
        dt = now_game+projection_delay-motion.observed_at
        # Only transport the already decided offset to the projection epoch.
        # Longitudinal acceleration belongs to the final decision, not this
        # short camera-pose update, even if another estimator selected CA.
        model = 'constant_turn' if motion.turn_rate_rad_s is not None else 'constant_velocity'
        center = motion.at(dt, model=model)
        heading = motion.heading_at(dt)

        def place(offset):
            rotated = ship_offset_to_world(offset, heading)
            return (center[0]/self.native_unit_km+rotated[0], rotated[1],
                    center[1]/self.native_unit_km+rotated[2])

        points = {self.part: place(self.offset_native_ship)}
        sampled_offset = None
        if sampled_hoop_native is not None:
            if len(sampled_hoop_native) != 3 or not all(isfinite(v) for v in sampled_hoop_native):
                raise ValueError('finite sampled hoop point required')
            # Hoop and target pose must be sampled from the same full frame.
            delta = (sampled_hoop_native[0]-motion.position_km[0]/self.native_unit_km,
                     sampled_hoop_native[1],
                     sampled_hoop_native[2]-motion.position_km[1]/self.native_unit_km)
            sampled_offset = world_offset_to_ship(delta, motion.heading_radians)
            points['predicted_hit'] = place(sampled_offset)
        return {'target_id': self.target_id, 'source_frame': world.sequence, 'issued_at_game_clock': now_game,
                'points': points, 'projection_reference_game_clock': now_game+projection_delay,
                'relative_offsets_native_ship_axes': {self.part: self.offset_native_ship},
                'sampled_hoop_offset_native_ship': sampled_offset,
                'held_decision_issued_at': self.issued_at, 'lead_recomputed': False,
                'camera_movement_requested': False, 'weapon_release_authorized': False}
