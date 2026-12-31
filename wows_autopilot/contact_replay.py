"""Lossless extra sight readings for the sandbox, independent of the display UI.

The base frame already records every currently observed map centre and heading.
An optional v1 list records only sub-frame sight observations. Native JSON float
roundtrips preserve the calibrated km coordinates and input clock. No fitted
state, variance matrix, forecast bundle, or trajectory is written here.
"""
from .contact_tracks import Contact
from .vessel_motion import HullPrior, KNOT


class SightDeltas:
    def __init__(self):
        self.pending = []

    def append(self, contact, east, north, weight):
        sight = contact.sight
        if not sight or not contact.last_projection or contact.last_rejection:
            return
        t = contact.last_projection[0]
        # Opening samples carry the parameter id. A held heading adds no
        # angular evidence, even if several centres were independently read.
        first = sight.fast.count == 1
        row = [contact.last_source_frame, contact.identity[0], t, east, north,
               contact.projection_marker[-1] if contact.new_heading else None,
               weight]
        if first:
            row.append(contact.identity[2])
        self.pending.append(row)

    def write(self, writer, frame):
        if not self.pending:
            writer.write_frame(frame)
            return
        writer.write_frame(dict(frame, sight_v1=self.pending))
        self.pending = []


class SightReview:
    """Reconstruct the precision channel in memory. Map-only legacy frames work unchanged."""
    def __init__(self, models):
        self.models = models
        self.contacts = {}
        self.generation = 0

    def update(self, frame):
        for row in frame.get('sight_v1', ()):
            source, key, t, x, n, yaw, weight = row[:7]
            if len(row) == 8:
                pid = row[-1]
                model = self.models.get(pid)
                self.contacts.pop(key, None)
                if model is None or yaw is None:
                    continue
                self.generation += 1
                self.contacts[key] = Contact((key, None, pid, None, None), self.generation,
                    HullPrior.from_model(model), model.max_speed_knots*KNOT, t)
            contact = self.contacts.get(key)
            if contact is None:
                continue  # A random seek without a matching opening is not a fix.
            marker = (t, yaw) if yaw is not None else contact.projection_marker
            if not marker:
                continue
            contact.last_source_frame = source
            state = contact.observe_projection(t, x, n, marker[-1], t, marker, weight)
            if state is not None:
                yield key, state
