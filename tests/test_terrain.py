import struct
import unittest
from wows_autopilot.terrain import decode_terrain


class TerrainTests(unittest.TestCase):
    def test_literal_grid_and_preamble(self):
        blob=b'trb\0'+struct.pack('<III',2,2,0)+struct.pack('<5f',-99,1,2,3,4)
        grid=decode_terrain(blob)
        self.assertEqual(list(grid.heights),[1,2,3,4])
        self.assertEqual(grid.preamble_values,1)

    def test_double_write_run(self):
        blob=b'trb\0'+struct.pack('<III',2,2,0)+struct.pack('<ffI',-20,-20,4)
        self.assertEqual(list(decode_terrain(blob).heights),[-20]*4)

    def test_corrupt_or_oversized_data_rejected(self):
        for blob in (b'',b'bad\0'+b'\0'*12,b'trb\0'+struct.pack('<III',100000,100000,0),
                     b'trb\0'+struct.pack('<III',2,2,0)+struct.pack('<f',1)):
            with self.assertRaises(ValueError):decode_terrain(blob)

    def test_run_cannot_expand_without_bound(self):
        blob=b'trb\0'+struct.pack('<III',2,2,0)+struct.pack('<ffI',-20,-20,1000)
        with self.assertRaises(ValueError):decode_terrain(blob,max_preamble=10)
