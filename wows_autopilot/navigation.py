"""Receding-horizon candidate evaluation, using observable contacts only.

This is a kinematic planner, not a ship physics or damage simulator.
It evaluates the whole turning path, not only the final heading.
"""
from math import atan2, cos, degrees, hypot, radians, sin

from .model import Contact, MapGeometry, Observation, Profile


def angle_delta(a, b):
    return (a - b + 180) % 360 - 180


def bearing(x, y):
    return degrees(atan2(x, y)) % 360


def segment_distance(px, py, ax, ay, bx, by):
    dx, dy = bx - ax, by - ay
    u = max(0, min(1, ((px - ax) * dx + (py - ay) * dy) / (dx * dx + dy * dy))) if dx or dy else 0
    return hypot(px - ax - u * dx, py - ay - u * dy)


def inside(x, y, polygon):
    result = False
    for a, b in zip(polygon, polygon[1:] + polygon[:1]):
        if (a[1] > y) != (b[1] > y) and x < (b[0] - a[0]) * (y - a[1]) / (b[1] - a[1]) + a[0]:
            result = not result
    return result


def land_clearance(x, y, geometry: MapGeometry):
    xmin, ymin, xmax, ymax = geometry.bounds
    result = min(x - xmin, xmax - x, y - ymin, ymax - y)
    for polygon in geometry.islands:
        if len(polygon) < 3:
            raise ValueError('island needs at least three vertices')
        if inside(x, y, polygon):
            return -1.0
        for a, b in zip(polygon, polygon[1:] + polygon[:1]):
            result = min(result, segment_distance(x, y, *a, *b))
    return result


def broadside_risk(x, y, heading, enemy: Contact, t, profile):
    dx, dy = enemy.x + enemy.vx * t - x, enemy.y + enemy.vy * t - y
    distance = hypot(dx, dy)
    if enemy.kind != 'BB' or distance > profile.bb_danger_range:
        return 0.0
    angle = abs(angle_delta(bearing(dx, dy), heading))
    angle = min(angle, 180 - angle)
    exposure = max(0, (angle - profile.broadside_min_angle) / (90 - profile.broadside_min_angle))
    return exposure * (2 - min(1, distance / profile.bb_danger_range))


def evaluate(obs: Observation, contacts, torpedoes, target, heading, throttle, profile: Profile):
    own = obs.own
    x, y, yaw, speed = own.x, own.y, own.heading, own.speed
    collision = torpedo = exposure = separation = 0.0
    min_clearance = float('inf')
    target_distance = None
    for index in range(1, int(profile.horizon / profile.step) + 1):
        t = index * profile.step
        speed += max(-profile.acceleration * profile.step,
                     min(profile.acceleration * profile.step, throttle * profile.max_speed - speed))
        # Low-speed turn response still needs actual calibration.
        max_turn = profile.turn_rate * profile.step * min(1, abs(speed) / max(0.01, profile.max_speed * .5))
        yaw += max(-max_turn, min(max_turn, angle_delta(heading, yaw)))
        x += sin(radians(yaw)) * speed * profile.step
        y += cos(radians(yaw)) * speed * profile.step
        clearance = land_clearance(x, y, obs.map)
        min_clearance = min(min_clearance, clearance)
        collision += max(0, profile.hull_clearance - clearance) * profile.step
        for item in torpedoes:
            age = obs.observed_at - item.observed_at
            distance = hypot(item.x + item.vx * (t + age) - x, item.y + item.vy * (t + age) - y)
            torpedo += max(0, profile.hull_clearance - distance) * profile.step
        for item in contacts:
            exposure += broadside_risk(x, y, yaw, item, t, profile) * profile.step
            distance = hypot(item.x + item.vx * t - x, item.y + item.vy * t - y)
            if item.torpedo_capable and item.kind in ('DD', 'CA', 'SS'):
                separation += max(0, profile.small_ship_danger_range - distance) / profile.small_ship_danger_range * profile.step
    if target:
        target_distance = hypot(target.x + target.vx * profile.horizon - x, target.y + target.vy * profile.horizon - y)
        desired = profile.secondary_range * .8
        progress = abs(target_distance - desired)
    elif obs.nav_goal:
        progress = hypot(obs.nav_goal[0] - x, obs.nav_goal[1] - y)
    else:
        progress = 0.0
    # Unsafe paths are evaluated for recovery, never labelled absolutely safe.
    # Collisions/torpedoes dominate; broadside exposure dominates output positioning.
    score = (round(collision + torpedo * 2, 4), round(exposure, 3),
             round(separation, 3), round(progress + abs(angle_delta(heading, own.heading)) * .002, 4))
    return {'heading': heading % 360, 'throttle': throttle, 'score': score,
            'collision_risk': collision, 'torpedo_risk': torpedo,
            'broadside_exposure': exposure, 'close_torpedo_ship_exposure': separation,
            'min_land_clearance': min_clearance, 'target_distance': target_distance}


def plan(obs, contacts, torpedoes, target, profile):
    offsets = (0, -15, 15, -30, 30, -60, 60, -90, 90, -135, 135, 180)
    headings = {(obs.own.heading + offset) % 360 for offset in offsets}
    if target:
        direction = bearing(target.x - obs.own.x, target.y - obs.own.y)
        headings.update((direction, (direction + 180) % 360))
    candidates = [evaluate(obs, contacts, torpedoes, target, heading, throttle, profile)
                  for heading in sorted(headings) for throttle in (0, .25, .5, 1)]
    return min(candidates, key=lambda v: (v['score'], abs(angle_delta(v['heading'], obs.own.heading)), -v['throttle']))
