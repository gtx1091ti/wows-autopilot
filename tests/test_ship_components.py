import unittest
from wows_autopilot.ship_components import unique_component


class ShipComponentTests(unittest.TestCase):
    def test_upgrade_links_support_nonstandard_component_names(self):
        block={'speed':39}
        raw={'EngineDefault':block,'ShipUpgradeInfo':{'engineUpgrade':{'components':{'engine':['EngineDefault']}}}}
        self.assertIs(unique_component(raw,'engine'),block)

    def test_multiple_hulls_are_not_silently_treated_as_stock(self):
        with self.assertRaisesRegex(ValueError,'ambiguous'):
            unique_component({'A':{},'B':{},'ShipUpgradeInfo':{'u':{'components':{'hull':['A','B']}}}},'hull')
