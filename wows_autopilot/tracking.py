"""Local temporal filtering for contacts supplied by the future vision adapter.

Stable IDs must come from that adapter; this module does not invent identity from
screen proximity and does not expose invisible targets to the firing policy.
"""
from collections import deque
from dataclasses import replace
from math import hypot
from statistics import median

from .model import Contact


class ContactTracker:
    def __init__(self, max_age=1.5, max_speed=.25, history_size=5):
        self.max_age = max_age
        self.max_speed = max_speed
        self.history_size = history_size
        self.histories = {}
        self.battle_id = None

    def update(self, battle_id, contacts, now):
        if battle_id != self.battle_id:
            self.histories.clear()
            self.battle_id = battle_id
        seen = set()
        result = []
        for contact in contacts:
            if contact.id in seen:
                raise ValueError('duplicate contact identity within a frame')
            seen.add(contact.id)
            if not contact.visible or not 0 <= now - contact.observed_at <= self.max_age:
                self.histories.pop(contact.id, None)
                continue
            history = self.histories.setdefault(contact.id, deque(maxlen=self.history_size))
            if history and contact.observed_at <= history[-1].observed_at:
                continue  # do not turn duplicate snapshots into extra velocity samples
            if history:
                previous = history[-1]
                dt = contact.observed_at - previous.observed_at
                apparent_speed = hypot(contact.x - previous.x, contact.y - previous.y) / dt
                if dt > self.max_age or previous.team != contact.team or previous.kind != contact.kind:
                    history.clear()
                elif apparent_speed > self.max_speed:
                    # Reacquire identity/position; never turn an OCR jump into an aiming lead.
                    history.clear()
                    contact = replace(contact, confidence=min(contact.confidence, .3))
            history.append(contact)
            slopes = [((b.x - a.x) / (b.observed_at - a.observed_at),
                       (b.y - a.y) / (b.observed_at - a.observed_at))
                      for a, b in zip(history, list(history)[1:])]
            vx = median(v[0] for v in slopes) if slopes else 0
            vy = median(v[1] for v in slopes) if slopes else 0
            # Unknown velocity is stationary for navigation only; never verifies main aim.
            result.append(replace(contact, vx=vx, vy=vy))
        for identity in list(self.histories):
            if identity not in seen or now - self.histories[identity][-1].observed_at > self.max_age:
                del self.histories[identity]
        return tuple(result)
