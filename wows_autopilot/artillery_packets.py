"""Minimal, read-only artillery fields from the build 13699633 temporary stream.

The replay time is not the HUD clock. XYZ is east, up, north in *native*
map metres (30 m per BW unit). Yaw is clockwise from map north in degrees.
These records make no assertions about the selected opponent or damage.
"""
from __future__ import annotations

from dataclasses import dataclass
import math
import struct

BUILD = '13699633'
METRES = 30.
UNKNOWN_BARREL = 0x7fff
SHOTS, ENDS, SHOOT, SYNC, AIM = 127, 131, 30, 69, 20
_HEADER = struct.Struct('<III')
_SHOT = struct.Struct('<8fHH3f')
_END = struct.Struct('<3fHB')
_LAST = struct.Struct('<6fBf')
_SYNC = struct.Struct('<BBffBfB')


@dataclass(frozen=True, slots=True)
class Round:
    clock: float
    owner: int
    ammo: int
    group: int
    serial: int
    barrel: int
    start: tuple[float, float, float]
    target: tuple[float, float, float]
    pitch: float
    speed: float
    server_left: float
    shooter_height: float
    hit_distance: float

    @property
    def key(self):
        return self.owner, self.serial

    @property
    def bearing(self):
        return math.degrees(math.atan2(self.target[0]-self.start[0], self.target[2]-self.start[2])) % 360

    @property
    def distance(self):
        return math.hypot(self.target[0]-self.start[0], self.target[2]-self.start[2])

    @property
    def mount(self):
        # Shots already in flight on first replication carry a sentinel.
        if self.barrel == UNKNOWN_BARREL or self.group < 0 or self.barrel & 0x8000:
            return None
        return self.barrel & 31

    def source_fields(self):
        """Preserve every numerical source value. Only the HUD rounds for display."""
        return dict(clock=self.clock,vehicle=self.owner,ammo=self.ammo,group=self.group,
                    sid=self.serial,barrel=self.barrel,start_m=self.start,target_m=self.target,
                    pitch_rad=self.pitch,speed_mps=self.speed,server_left=self.server_left,
                    shooter_height_m=self.shooter_height,hit_distance_m=self.hit_distance)

    @classmethod
    def from_record(cls, row):
        """Rebuild a flight from its original observation, never from the outcome."""
        return cls(row['clock'],row['vehicle'],row['ammo'],row['group'],row['sid'],row['barrel'],
                   tuple(row['start_m']),tuple(row['target_m']),row['pitch_rad'],row['speed_mps'],
                   row['server_left'],row['shooter_height_m'],row['hit_distance_m'])


@dataclass(frozen=True, slots=True)
class Termination:
    clock: float
    owner: int
    serial: int
    point: tuple[float, float, float]
    hit_type: int
    # Optional terminal state can be *after* deflection/penetration. Keep
    # separate from both the first contact and the model's arrival tangent.
    terminal: dict | None

    @property
    def key(self):
        return self.owner, self.serial


def _coordinate(x, y, z):
    if not all(math.isfinite(v) and abs(v) < 1e4 for v in (x, y, z)):
        raise ValueError('invalid artillery coordinate')
    return x*METRES, y*METRES, z*METRES


def _count(payload, i, maximum):
    count = payload[i]
    i += 1
    if count == 255:
        if i+3 > len(payload):
            raise ValueError('truncated artillery array')
        count = int.from_bytes(payload[i:i+3], 'little')
        i += 3
    if count > maximum:
        raise ValueError('artillery array too large')
    return count, i


def _decode_batch(p, t, method):
    # Parse an entire RPC before exposing any of its effects.
    n, i = _count(p, 12, 256)
    out = []
    for _ in range(n):
        if method == SHOTS:
            ammo, owner, group = struct.unpack_from('<IIi', p, i)
            count, i = _count(p, i+12, 64)
            if not count or i + count*_SHOT.size > len(p):
                raise ValueError('invalid shell group')
            for _ in range(count):
                x, y, z, pitch, speed, tx, ty, tz, sid, gun, ttl, height, distance = _SHOT.unpack_from(p, i)
                i += _SHOT.size
                if not (0 < speed <= 10000 and 0 < ttl <= 120 and abs(pitch) < math.pi/2
                        and abs(height) < 1e4 and abs(distance) < 1e4):
                    raise ValueError('invalid shot data')
                out.append(Round(t, owner, ammo, group, sid, gun, _coordinate(x,y,z),
                                 _coordinate(tx,ty,tz), pitch, speed, ttl, height*METRES, distance*METRES))
        else:
            owner, hit = struct.unpack_from('<IB', p, i)
            count, i = _count(p, i+5, 512)
            for _ in range(count):
                x, y, z, sid, extra = _END.unpack_from(p, i)
                i += _END.size
                end = None
                if extra == 1:
                    a,b,c,vx,vy,vz,active,angle = _LAST.unpack_from(p, i)
                    if active > 1 or not all(math.isfinite(v) for v in (vx,vy,vz,angle)):
                        raise ValueError('invalid terminal state')
                    i += _LAST.size
                    end = dict(position_m=_coordinate(a,b,c), velocity_raw=(vx,vy,vz),
                               detonator=bool(active), material_angle_rad=angle)
                elif extra:
                    raise ValueError('invalid optional terminal marker')
                out.append(Termination(t,owner,sid,_coordinate(x,y,z),hit,end))
        if len(out) > 1024:
            raise ValueError('artillery batch too large')
    if i != len(p):
        raise ValueError('trailing artillery data')
    return out


def batch(packet):
    """Return all projectiles or all ends in an RPC, or () for other methods."""
    if packet.kind != 8 or len(packet.payload) < 12:
        return ()
    _, method, length = _HEADER.unpack_from(packet.payload)
    if method not in (SHOTS, ENDS):
        return ()
    if length != len(packet.payload)-12 or length < 1:
        raise ValueError('artillery envelope length')
    try:
        return _decode_batch(packet.payload, packet.clock, method)
    except (IndexError, struct.error) as exc:
        raise ValueError('truncated artillery batch') from exc


def gun_event(packet):
    """(vehicle, event, payload). Matching to a world contact is the caller's job."""
    k, p = packet.kind, packet.payload
    if k == 5:
        # Initial targetLocalPos in a Vehicle create. Only this exact
        # property prefix is verified. No names, account data or other fields.
        if (len(p) >= 87 and p[42] >= 21 and p[81] == 19 and p[84] == AIM
                and len(p)-42 == struct.unpack_from('<I',p,38)[0]
                and p[43:81:2] == bytes(range(19))):
            return struct.unpack_from('<I',p)[0], 'appear', struct.unpack_from('<H',p,85)[0]
        return None
    if k == 10 and len(p) == 45:
        owner, parent = struct.unpack_from('<II',p)
        yaw = struct.unpack_from('<f',p,32)[0]
        if not parent and math.isfinite(yaw) and abs(yaw) < 7:
            return owner, 'heading', math.degrees(yaw) % 360
        return None
    if k not in (7, 8) or len(p)<12:
        return None
    owner, code, length = _HEADER.unpack_from(p)
    if length != len(p)-12:
        return None
    if k == 7 and code == AIM and length == 2:
        return owner, 'aim', struct.unpack_from('<H',p,12)[0]
    if k != 8:
        return None
    if code == SHOOT and length == 5 and not p[12]:
        return owner, 'fire', struct.unpack_from('<I',p,13)[0]
    if code == SYNC and length == _SYNC.size and p[12] == 0:
        _, mount, yaw, pitch, alive, fraction, count = _SYNC.unpack_from(p,12)
        if (not count and mount < 32 and alive <= 1 and 0 <= fraction <= 1
                and abs(yaw) <= 7 and abs(pitch) <= 7):
            return owner, 'sync', (mount, math.degrees(yaw)%360,
                                    (math.degrees(pitch)+180)%360-180, bool(alive), fraction)
    return None


def aim_estimate(word):
    """Empirical world bearing / range pair. 0xffff explicitly releases it."""
    if type(word) is not int or not 0 <= word < 0xffff:
        return None
    return ((word & 255)*360/255-180) % 360, (word >> 8)*45000/255
