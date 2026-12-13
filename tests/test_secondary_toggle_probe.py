"""Documented switch field collection only; no live P-key semantic claim."""
from pathlib import Path
import tempfile
from types import SimpleNamespace as NS
import unittest

from tests import test_telemetry_probe as fixtures


class SecondaryToggleProbeTests(unittest.TestCase):
    def test_ship_atba_enabled_collects_actual_false_and_true_values(self):
        class Entity(dict):
            id = 42
        component = NS(enabled=False)
        entity = Entity(shipATBA=component)
        with tempfile.TemporaryDirectory() as tmp:
            scope = fixtures.TelemetryProbeTests().load(tmp, data_hub=NS(
                getEntityCollections=lambda name: [entity] if name == 'shipATBA' else []),
                components=NS(shipATBA='shipATBA'))
            self.assertEqual(scope['GLOBAL_COMPONENTS']['shipATBA'], ['enabled'])
            first = scope['structured_components']([])['global']['shipATBA']
            self.assertEqual(first, [{'entity_id': 42, 'data': {'enabled': False}}])
            component.enabled = True
            scope['FRAME_COLLECTIONS'].clear()
            second = scope['structured_components']([])['global']['shipATBA']
            self.assertEqual(second, [{'entity_id': 42, 'data': {'enabled': True}}])

    def test_unavailable_enabled_field_is_not_invented_as_off(self):
        class Entity(dict):
            id = 42
        entity = Entity(shipATBA=NS())
        with tempfile.TemporaryDirectory() as tmp:
            scope = fixtures.TelemetryProbeTests().load(tmp, data_hub=NS(
                getEntityCollections=lambda name: [entity] if name == 'shipATBA' else []),
                components=NS(shipATBA='shipATBA'))
            value = scope['structured_components']([])['global']['shipATBA'][0]['data']['enabled']
            self.assertIsInstance(value, dict)
            self.assertIn('unavailable', value)


if __name__ == '__main__':
    unittest.main()
