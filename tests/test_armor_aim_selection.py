import json,unittest
from pathlib import Path
from wows_autopilot.armor_aim_selection import ArmorAimSelector
from wows_autopilot.coarse_aim_points import ShipDimensions
ROOT=Path(__file__).resolve().parents[1]


class ArmorAimSelectionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.asset=json.loads((ROOT/'assets/armor/13699633/yamato-hull-armor.json').read_text())
        ship=json.loads((ROOT/'assets/parameters/13699633/PGSB210_Schlieffen.json').read_text())
        cls.ammo=next(v for v in ship['ammunition'].values() if v['id']==4171219760)
        cls.dims=ShipDimensions(263.,8.,parameter_id=4276041424)
        cls.selector=ArmorAimSelector(cls.asset,cls.dims,cls.ammo)

    def test_frontal_hull_angle_prefers_superstructure_without_damage_claim(self):
        result=self.selector.select((0.,-1.))
        self.assertEqual(result['selected_part'],'superstructure')
        self.assertFalse(result['probability_or_damage_estimate'])
        self.assertFalse(result['weapon_release_authorized'])

    def test_wrong_target_mesh_and_missing_direction_are_rejected(self):
        with self.assertRaisesRegex(ValueError,'target-bound'):
            ArmorAimSelector(self.asset,ShipDimensions(282.,5.6,parameter_id=4074714928),self.ammo)
        with self.assertRaisesRegex(ValueError,'nonzero'):self.selector.select((0.,0.))


if __name__=='__main__':unittest.main()
