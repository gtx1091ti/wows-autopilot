"""Port/daily-panel coordinator. Produces intents; never emits OS inputs.

Freshness uses capture time (not OCR completion time), and receipts are invalidated
on every observed battle phase. No server-day identifier is guessed from PC time.
"""
from dataclasses import dataclass
from math import isfinite


@dataclass(frozen=True)
class CaptureStamp:
    run_id: str
    frame_id: str
    captured_at: float
    account_scope: str  # selected login/window session, supplied by capture adapter


@dataclass(frozen=True)
class DailyReceipt:
    xp: int
    thresholds: tuple[int, ...]
    captured_at: float
    frame_ids: tuple[str, str]
    source: str='visual'
    period_token: str | None=None


@dataclass(frozen=True)
class CycleIntent:
    operation: str
    reason: str
    remaining_xp: int | None = None


class DailyCycle:
    def __init__(self, frame_max_age=3.0, receipt_max_age=10.0):
        self.frame_max_age = frame_max_age
        self.receipt_max_age = receipt_max_age
        self.scope = None
        self.last_capture = float('-inf')
        self.seen_frames = set()
        self.candidate = None
        self.receipt = None

    def invalidate_progress(self):
        self.candidate = self.receipt = None

    def decide(self, parsed: dict, stamp: CaptureStamp, now: float,
               combat_ready=False) -> CycleIntent:
        if not stamp.run_id or not stamp.frame_id or not stamp.account_scope:
            self.invalidate_progress()
            return CycleIntent('hold', 'capture identity missing')
        structured=parsed.get('progress_source')=='structured_lootbox_ui'
        period_token=parsed.get('daily_period_token') if structured else None
        scope = (stamp.run_id, stamp.account_scope, 'structured' if structured else 'visual',period_token)
        if scope != self.scope:
            self.scope = scope
            self.last_capture = float('-inf')
            self.seen_frames.clear()
            self.invalidate_progress()
        if not all(isfinite(t) for t in (now, stamp.captured_at)) or not 0 <= now - stamp.captured_at <= self.frame_max_age:
            self.invalidate_progress()
            return CycleIntent('hold', 'capture expired or invalid timestamp')
        if stamp.frame_id in self.seen_frames or stamp.captured_at <= self.last_capture:
            return CycleIntent('hold', 'duplicate or out-of-order capture')
        self.seen_frames.add(stamp.frame_id)
        self.last_capture = stamp.captured_at
        # The timestamp watermark still rejects older captures after bounding the ID set.
        if len(self.seen_frames) > 1024:
            self.seen_frames = {stamp.frame_id}
        phase = parsed.get('phase')
        if phase in ('queue', 'loading', 'battle', 'dead', 'results', 'disconnected'):
            self.invalidate_progress()
            operation = 'return_port' if phase == 'results' else 'wait'
            if phase == 'disconnected':
                operation = 'hold'
            return CycleIntent(operation, 'daily progress must be read again after this battle')
        if structured and phase=='port':
            if not isinstance(period_token,str) or not period_token:
                self.invalidate_progress()
                return CycleIntent('observe_again','structured reset-boundary token missing')
            if parsed.get('ship')!='Schlieffen' or parsed.get('mode')!='asymmetric':
                self.invalidate_progress()
                return CycleIntent('hold','ship or mode mismatch')
        if phase == 'daily_panel' or (structured and phase=='port'):
            xp = parsed.get('daily_xp')
            thresholds = parsed.get('daily_thresholds')
            if (type(xp) is not int or xp < 0 or not isinstance(thresholds, (list, tuple)) or
                len(thresholds) != 3 or any(type(t) is not int for t in thresholds) or
                not 0 < thresholds[0] < thresholds[1] < thresholds[2] or
                parsed.get('daily_goal') != thresholds[-1]):
                self.invalidate_progress()
                return CycleIntent('observe_again', 'daily panel incomplete or inconsistent')
            value = (xp, tuple(thresholds))
            if self.candidate:
                old_value, old_stamp = self.candidate
                if (old_value == value and 0 < stamp.captured_at - old_stamp.captured_at <= self.frame_max_age):
                    self.receipt = DailyReceipt(xp, tuple(thresholds), stamp.captured_at,
                                                (old_stamp.frame_id, stamp.frame_id),
                                                'structured_lootbox_ui' if structured else 'visual',period_token)
                    if structured:
                        return self._port_intent(parsed,now,combat_ready)
                    return CycleIntent('return_port', 'daily total agreed across two fresh captures', max(0, thresholds[-1] - xp))
            self.receipt = None
            self.candidate = (value, stamp)
            return CycleIntent('observe_again', 'need second independent capture of daily total')
        if phase != 'port':
            self.invalidate_progress()
            return CycleIntent('hold', 'unsupported or uncertain scene')
        return self._port_intent(parsed,now,combat_ready)

    def _port_intent(self,parsed,now,combat_ready):
        if parsed.get('ship') != 'Schlieffen' or parsed.get('mode') != 'asymmetric':
            self.invalidate_progress()
            return CycleIntent('hold', 'ship or mode mismatch')
        receipt = self.receipt
        if receipt is None or not 0 <= now - receipt.captured_at <= self.receipt_max_age:
            self.invalidate_progress()
            return CycleIntent('read_daily_progress', 'fresh daily receipt required before queueing')
        next_remaining = parsed.get('next_box_remaining')
        if receipt.xp >= receipt.thresholds[-1]:
            if next_remaining not in (None, 0):
                self.invalidate_progress()
                return CycleIntent('read_daily_progress', 'sidebar contradicts completed daily receipt')
            return CycleIntent('stop', 'third-box experience confirmed; no additional queue', 0)
        expected_remaining = next(t for t in receipt.thresholds if t > receipt.xp) - receipt.xp
        if type(next_remaining) is not int or next_remaining != expected_remaining:
            self.invalidate_progress()
            return CycleIntent('read_daily_progress', 'sidebar and cumulative daily progress do not agree')
        if not combat_ready:
            return CycleIntent('combat_not_ready', 'live combat calibration and execution still required', receipt.thresholds[-1] - receipt.xp)
        reason='two fresh structured daily observations agree' if receipt.source=='structured_lootbox_ui' else 'fresh cumulative progress and sidebar agree'
        return CycleIntent('queue', reason, receipt.thresholds[-1] - receipt.xp)

    def queue_submitted(self):
        # Called even if queue-click outcome is unknown; a retry must re-read progress.
        self.invalidate_progress()
