"""Adapter for the single-target instrumented training replays."""
from .profiles import profile
from .training_input import point
from .helm_response import HelmResponse
from .motion import centre
from wows_autopilot.knife_geometry import rack_heading
from wows_autopilot.knife_tracker import HullTracker, Frame, Phase, Forecast, derivative


class Tracker(HullTracker):
    def read(self, sample):
        row = sample.row
        scope = row['session'], row['self'], sample.ship.parameter
        if self.scope != scope:
            self.reset()
            self.scope = scope
        if self.model is None or self.model.base is not sample.model:
            self.model = HelmResponse(sample.model)
        bases = tuple(point(m['pos']) for m in row['modules'])
        pos = centre(sample.self_state)
        nominal = profile(sample.ship.parameter).tubes
        if not nominal or sample.ship.tubes.ammo_id != nominal.ammo_id:
            self.reset()
            return None
        angle = rack_heading(nominal.mounts, bases, pos, sample.self_state.heading_deg)
        if angle is None:
            self.reset()
            return None
        return self.push(Frame(row['time'], pos, angle, sample.control,
                               sample.self_state.rudder_fraction), self.model)
