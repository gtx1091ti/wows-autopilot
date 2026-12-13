import unittest
import numpy as np
from wows_autopilot.arena_grid import GridArena


class ArenaGridTests(unittest.TestCase):
    def test_wall_requires_detour_through_gap(self):
        blocked=np.zeros((10,10),dtype=bool);blocked[:8,5]=True
        arena=GridArena(blocked,10,10)
        result=arena.route((.15,.15),(.85,.15))
        self.assertTrue(result['reachable'])
        self.assertTrue(any(row>=8 for row,col in result['cells']))
        self.assertGreater(result['distance_km'],7)
        self.assertTrue(all(not blocked[cell] for cell in result['cells']))

    def test_diagonal_cannot_squeeze_between_touching_obstacles(self):
        blocked=np.array([[False,True],[True,False]])
        self.assertFalse(GridArena(blocked,2,2).route((.1,.1),(.9,.9))['reachable'])

    def test_rectangular_metric_distance(self):
        arena=GridArena(np.zeros((10,10),dtype=bool),20,10)
        horizontal=arena.route((.15,.15),(.85,.15))['distance_km']
        vertical=arena.route((.15,.15),(.15,.85))['distance_km']
        self.assertAlmostEqual(horizontal,2*vertical)

    def test_unsafe_endpoints_rejected(self):
        blocked=np.zeros((10,10),dtype=bool);blocked[1,1]=True
        arena=GridArena(blocked,10,10)
        self.assertFalse(arena.route((.15,.15),(.85,.15))['reachable'])
        with self.assertRaises(ValueError):arena.route((-1,.2),(.2,.2))
