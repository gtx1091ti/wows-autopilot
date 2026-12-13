import pickle
import unittest
from wows_autopilot.gameparams import decode_parameters,plain,ParameterRecord

class ParameterTests(unittest.TestCase):
    def test_plain_container_and_modern_root(self):
        self.assertEqual(decode_parameters(pickle.dumps({'':{'ship':{'id':42}}})),{'ship':{'id':42}})

    def test_arbitrary_global_is_rejected(self):
        with self.assertRaises(pickle.UnpicklingError):
            decode_parameters(b'cos\nsystem\n.')

    def test_record_becomes_data(self):
        record=ParameterRecord();record.id=42;record.ammo=['shell']
        self.assertEqual(plain(record),{'id':42,'ammo':['shell']})

    def test_unrecognized_root_rejected(self):
        with self.assertRaises(ValueError):decode_parameters(pickle.dumps('not a tree'))
