import struct
import unittest
from tools.replay_own_motion_loadout import equipment_prefix


class OwnLoadoutTests(unittest.TestCase):
    def setUp(self):
        self.index={101:'PCM001_upgrade',102:'PCM002_alternative',201:'PCEF001_signal'}
        self.body=[1,555,0,1,300,0,1,101,2,101,102,1,201]

    def payload(self,body,duplicates=1):
        words=body.copy()
        words[2]=len(words)-3
        blob=struct.pack('<'+'I'*len(words),*words)
        properties=bytes([duplicates])+(bytes([47,len(blob)])+blob)*duplicates
        return struct.pack('<I',123)+bytes(34)+struct.pack('<I',len(properties))+properties

    def test_only_installed_upgrade_is_used(self):
        packet=self.payload(self.body)
        self.assertEqual(equipment_prefix(packet,123,555,self.index),dict(units=[300],modernizations=[101],exteriors=[201]))
        self.assertIsNone(equipment_prefix(packet,124,555,self.index))
        self.assertIsNone(equipment_prefix(packet,123,556,self.index))
        self.assertIsNone(equipment_prefix(packet[:-1],123,555,self.index))

    def test_missing_or_ambiguous_selection_is_rejected(self):
        invalid=self.body.copy()
        invalid[7]=103
        self.assertIsNone(equipment_prefix(self.payload(invalid),123,555,self.index))
        with self.assertRaisesRegex(ValueError,'ambiguous'):
            equipment_prefix(self.payload(self.body,duplicates=2),123,555,self.index)
