import copy,unittest
from types import SimpleNamespace as NS
from wows_autopilot.training_target_handoff import TrainingTargetHandoff


class TrainingTargetHandoffTests(unittest.TestCase):
    def world(self):
        def ship(identity,parameter,position,own=False):
            return NS(entity_id=identity,parameter_id=parameter,metric_xz_km=position,
                      own=own,team_id=0 if own else 1,alive=True,screen_xy=(0,0))
        return NS(source_session='s',battle_serial=1,ships=[ship(1,4074714928,(0,0),True),
            ship(7,4074714928,(-4,10)),ship(8,4074714928,(1,10)),ship(9,4276041424,(2,10))])

    def test_global_geometry_selects_widest_handoff_independently_of_camera(self):
        world=self.world();a=TrainingTargetHandoff();self.assertEqual(a(world,9),7)
        changed=copy.deepcopy(world)
        for ship in changed.ships:ship.screen_xy=(9999,-9999)
        b=TrainingTargetHandoff();self.assertEqual(b(changed,8),7)
        self.assertEqual(a.selection,(7,9))

    def test_only_completed_first_target_outcome_advances(self):
        world=self.world();a=TrainingTargetHandoff();a(world,9)
        with self.assertRaises(ValueError):a.observe_outcome({'target_id':8,'number':1})
        self.assertEqual(a(world,9),7)
        a.observe_outcome({'target_id':7,'number':1})
        self.assertEqual(a(world,7),9)

    def test_lost_selected_target_does_not_substitute_another_ship(self):
        world=self.world();a=TrainingTargetHandoff();a(world,9)
        world.ships=[s for s in world.ships if s.entity_id!=7]
        self.assertIsNone(a(world,9))
