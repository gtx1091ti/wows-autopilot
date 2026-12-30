"""Offline acknowledgement ledger. No keyboard, mouse, file or client effects."""
from dataclasses import dataclass
from .window import Decision, review


@dataclass(frozen=True)
class Pending:
    sequence: int
    expected: tuple[str, ...]
    weapon: str
    ammo: int


class ReplayLedger:
    """One simulated discharge in flight, not a global queue for helm/camera.

    A lost lock invalidates the old aim. It does not mean the shot was cancelled
    or authorize another one. If the state remains indeterminate, leave it
    unresolved for analysis instead of inventing an acknowledgement.
    """
    def __init__(self):
        self.last = -1
        self.pending = None
        self.confirmed = []
        self.attribution_lost = False

    def observe(self, sequence, frame):
        if type(sequence) is not int or sequence <= self.last:
            return 'stale_frame'
        self.last = sequence
        if self.pending is None:
            return 'idle'
        p = self.pending
        if self.attribution_lost or not frame.selection.matches(p.weapon, p.ammo) or frame.in_control is not True:
            self.attribution_lost = True
            return 'unattributed'
        changed = tuple(key for key in p.expected if (s := frame.status.get(key))
                        and s.intact is True and s.ready_in > 0)
        if not changed:
            return 'unconfirmed'
        if p.weapon == 'torpedo' and len(changed) != 1:
            self.attribution_lost = True
            return 'ambiguous'
        self.confirmed.append((p.sequence, sequence, changed))
        self.pending = None
        return 'confirmed'

    def try_simulated_release(self, sequence, ship, course, frame, scene, timing, prior):
        outcome = self.observe(sequence, frame)
        if outcome == 'stale_frame':
            return Decision(None, outcome, {})
        if self.pending is not None:
            return Decision(None, 'pending_receipt', {})
        # A receipt can change the launcher set. Re-plan from new information.
        if outcome == 'confirmed':
            return Decision(None, 'recompute', {})
        checked = review(ship, course, frame, scene, timing, prior)
        if checked.plan:
            self.pending = Pending(sequence, checked.plan.keys, checked.plan.weapon, checked.plan.ammo)
        return checked
