"""Local-only regression checks. No HUD, game process or OS backend."""
from dataclasses import replace
from unittest import TestCase
from tests.test_knife_duty import ANCHOR,FULL,boat,contact,mounts,sea,ledger,KLEBER
from wows_autopilot.knife_policy import _Candidate,Order
from wows_autopilot.knife_geometry import XY
from wows_autopilot.knife_maneuver import transfer_heading
from wows_autopilot.fleet_motion import hull_capsule
class TransferTests(TestCase):
    def sample(self,flip=False,*,jam=False,pending=False,blocked=False,friend=False,wrong=False):
        m,k,s=boat(KLEBER)
        sign=-1 if flip else 1
        own=replace(s,heading_deg=(-5.45*sign)%360.,speed_knots=52.38,
               yaw_rate_deg_s=.239*sign,course_slip_deg=.455*sign)
        q=replace(contact(23,kind='Cruiser',pid=3740186416),pos=ANCHOR+XY(-.961*sign,3.285),
               velocity=XY(.00446*sign,-.09960),heading=180.-2.64*sign,hp=59300.,max_hp=59300.)
        far=replace(contact(24,pid=4281284304),pos=ANCHOR+XY(3.112*sign,7.777),
               velocity=XY(.04154*sign,-.07794),heading=180.-27.97*sign,hp=66300.,max_hp=66300.)
        next_leg=_Candidate(far,-sign if wrong else sign,ANCHOR+XY(4.28*sign,4.95),30.,.90,33.7,0.,35.)
        first=Order('pass',q,-sign,ANCHOR+XY(-.25*sign,2.0),'incoming_launcher_available',following=next_leg)
        w=sea()
        if blocked:w.field.field[160:181,216:235]=-1.
        racks=tuple(replace(r,yaw=(own.heading_deg+r.side*18.)%360.)for r in mounts(k))
        inv=ledger(k).observe(1.,racks)
        if jam:inv=replace(inv,ready=frozenset(r.key for r in racks if r.side==-sign))
        if pending:inv=replace(inv,pending=(racks[0].key,))
        # Match the entire predicted waterline, not just an early line
        # a different release time could legitimately clear.
        traffic=[(15,q.pos,q.velocity,.18,True)] if friend else []
        return transfer_heading(k,m,own,FULL,first,(-6.8*sign)%360.,racks,inv,w,traffic,sum(hull_capsule(k.parameter)),2.,False)
    def test_mirrored_passes(self):
        for mirror in [False,True]:
            a=self.sample(mirror)
            self.assertIsNotNone(a)
            self.assertEqual((a['first'],a['following'],a['expectedSlots']),(23,24,2))
            self.assertGreater(a['estimatedGain_s'],0.)
            self.assertEqual(a['bank'],1 if mirror else -1)
            self.assertEqual(a['course']>180.,mirror)
    def test_missing_or_pending(self):
        self.assertIsNone(self.sample(jam=True))
        self.assertIsNone(self.sample(pending=True))
        self.assertIsNone(self.sample(wrong=True))
    def test_land_and_ally(self):
        self.assertIsNone(self.sample(blocked=True))
        self.assertIsNone(self.sample(friend=True))
