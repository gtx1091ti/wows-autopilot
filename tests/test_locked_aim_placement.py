import unittest
from wows_autopilot.locked_aim_placement import LockedAimPlacement

class LockedAimPlacementTests(unittest.TestCase):
    def test_single_endpoint_is_not_revised_then_hold_emits_zero_packets(self):
        controller=LockedAimPlacement(3)
        controller.observe(('ship','bow'),1,(252.56,52.3),0,0)
        sent=[0,0];hold_seen=False
        for n in range(1,601):
            now=n/120
            if n%30==0:
                # Simulate radically changing world projection. These readings
                # must never turn a hold experiment into tracking corrections.
                controller.observe(('ship','bow'),n,(10000-n,5000),now,now)
            delta=controller.step(now)
            if delta:
                self.assertFalse(hold_seen)
                controller.committed(delta,now)
                for axis in (0,1):sent[axis]+=delta[axis]
            if controller.state=='holding':hold_seen=True
            if controller.completed(now):break
        self.assertTrue(hold_seen)
        self.assertEqual(sent,[200,100])
        self.assertEqual(controller.state,'complete')
        self.assertEqual(controller.packets,controller.hold_packets)
        self.assertEqual(controller.trajectory.corrections,0)

    def test_target_change_or_direct_input_during_hold_is_rejected(self):
        controller=LockedAimPlacement(3)
        controller.observe('ship-a',1,(0,0),0,0);controller.step(.2)
        self.assertEqual(controller.state,'holding')
        with self.assertRaises(ValueError):controller.observe('ship-b',2,(1,1),.3,.3)
        with self.assertRaises(ValueError):controller.committed((1,1),.3)
        self.assertIsNone(controller.step(2))
        self.assertTrue(controller.completed(3.3))
        controller.observe('ship-b',3,(1,1),3.4,3.4)
        self.assertEqual(controller.state,'moving')

    def test_stale_observations_stop_a_long_placement(self):
        controller=LockedAimPlacement(3)
        controller.observe('ship',1,(3000,0),0,0)
        with self.assertRaisesRegex(ValueError,'expired'):controller.step(1)
