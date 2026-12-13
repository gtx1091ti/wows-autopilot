import json
import tempfile
import unittest
from pathlib import Path
from wows_autopilot.ship_catalog import ShipCatalog


class CatalogTests(unittest.TestCase):
    def test_join_requires_same_build_and_explicit_reference(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory=Path(temporary)/'13699633';directory.mkdir()
            (directory/'ship-index.json').write_text(json.dumps({'42':{'parameter_name':'TEST_SHIP','kind':'Battleship'}}))
            catalog=ShipCatalog(directory)
            ship={'uiId':7,'subtype':'Battleship','parameter_binding':{'source':'avatar.ship.ref.ship.id','ui_id':7,'parameter_id':42}}
            frame={'game_version':'15,11,0,13699633','visible_ships':[ship]}
            self.assertEqual(catalog.attach(frame)[0]['parameter_id'],42)
            ship['parameter_binding']['ui_id']=8
            self.assertIsNone(catalog.attach(frame)[0]['parameter_id'])
            frame['game_version']='15,10,0,13533378'
            with self.assertRaises(ValueError):catalog.attach(frame)

    def test_same_health_is_not_identity(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory=Path(temporary)/'13699633';directory.mkdir()
            (directory/'ship-index.json').write_text('{}')
            frame={'game_version':'15,11,0,13699633','visible_ships':[{'uiId':7,'health':{'health':76100},'name':'Schlieffen'}]}
            self.assertIsNone(ShipCatalog(directory).attach(frame)[0]['parameter_id'])
