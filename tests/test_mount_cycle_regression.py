"""Real 13699633 HUD shapes. READY and RELOAD expose different timer units."""
import unittest

from wows_autopilot.foundation_replay_bridge import mount_reload


def timer(state, index, high, value):
    return {'state':state,'reload_progress':{'binding':'same_main_gun_ui_entity',
        'state':'candidate_observation','gun_id':index<<8,
        'progress':{'min':0,'max':high,'value':value}}}


class TestMountCycle(unittest.TestCase):
    def test_ready_full_bar_is_not_one_second_reload(self):
        # Libertad, sequence 385. A loaded turret can fire right now.
        for seconds in (33,27,28,21):
            with self.subTest(seconds=seconds):
                gun=mount_reload(timer(1,0,1,1),0,42,seconds)
                self.assertEqual(gun['ready'],42)
                self.assertEqual(gun['duration'],seconds)

    def test_per_mount_duration_survives_a_ready_bar_for_one_observed_cycle(self):
        for duration in (31.592901589912284,24.84):
            g=mount_reload(timer(3,1,duration,duration-0.5),1,100,33)
            self.assertAlmostEqual(g['ready'],100.5)
            ready=mount_reload(timer(1,1,1,1),1,101,33,g)
            self.assertEqual((ready['ready'],ready['duration']),(101,duration))
            stale=mount_reload(timer(1,1,1,1),1,100+duration+0.1,33,ready)
            self.assertEqual(stale['duration'],33)
            changed=mount_reload(timer(3,1,27.5,0),1,102,33,ready)
            self.assertEqual((changed['duration'],changed['ready']),(27.5,129.5))

    def test_no_guess_from_other_mount_disabled_or_invalid_countdown(self):
        old=mount_reload(timer(3,1,30,29),1,10,33)
        stopped=mount_reload(timer(0,1,30,29),1,10.1,33,old)
        self.assertIsNone(stopped['measured_at'])
        self.assertEqual(mount_reload(timer(1,1,1,1),1,10.2,33,stopped)['duration'],33)
        for invalid in (timer(3,2,30,2),timer(3,1,1,1),timer(3,1,30,31),timer(3,1,28,float('nan'))):
            g=mount_reload(invalid,1,42,33)
            self.assertEqual((g['duration'],g['ready']),(33,75))
        held=mount_reload({'state':3},1,11.1,33,old)
        self.assertGreater(held['ready'],11.1)
        self.assertEqual(held['duration'],30)
        self.assertEqual(mount_reload(timer(1,1,1,1),1,8,33,old)['duration'],33)
