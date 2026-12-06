"""Exercise the production IVF boundary parser without vendor code or devices."""
import ctypes
import json
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest

HEADER = Path(__file__).resolve().parents[1] / 'examples/bringup/native/cedar-ivf.h'


class Frame(ctypes.Structure):
    _fields_ = [('offset', ctypes.c_size_t), ('size', ctypes.c_size_t), ('pts_us', ctypes.c_int64)]


def fixture(vp9=False):
    packets = ([b'\x82abc', b'\x86def'] if vp9 else
               [b'\x10\0\0\x9d\x01\x2a' + struct.pack('<HH', 320, 256) + b'x', b'\x11\0\0x'])
    header = struct.pack('<4sHH4sHHIIII', b'DKIF', 0, 32, b'VP90' if vp9 else b'VP80',
                         320, 256, 30, 1, len(packets), 0)
    return header + b''.join(struct.pack('<IQ', len(p), i) + p for i, p in enumerate(packets))


class CedarIvfTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.directory = tempfile.TemporaryDirectory(prefix='cedar-ivf-test-')
        cls.addClassCleanup(cls.directory.cleanup)
        root = Path(cls.directory.name)
        source = '#include ' + json.dumps(str(HEADER)) + '\n' + '''
int parse_fixture(const unsigned char *data, size_t size, int vp9, struct cedar_ivf_frame *frames)
{
    return cedar_parse_ivf(data, size, vp9 ? "VP90" : "VP80", 320, 256, 2, frames);
}
'''
        (root / 'parser.c').write_text(source)
        shared = root / 'parser.so'
        flags = ['-dynamiclib'] if sys.platform == 'darwin' else ['-shared', '-fPIC']
        subprocess.run([shutil.which('cc') or 'cc', '-std=c11', '-O2', '-Wall', '-Wextra', '-Werror',
                        *flags, str(root / 'parser.c'), '-o', str(shared)], check=True)
        cls.library = ctypes.CDLL(str(shared))
        cls.library.parse_fixture.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_int,
                                             ctypes.POINTER(Frame)]
        cls.library.parse_fixture.restype = ctypes.c_int

    def parse(self, data, vp9=False):
        frames = (Frame * 2)()
        result = self.library.parse_fixture(data, len(data), vp9, frames)
        return result, frames

    def test_valid_packets_offsets_and_timestamps(self):
        for vp9 in [False, True]:
            data = fixture(vp9)
            result, frames = self.parse(data, vp9)
            self.assertEqual(result, 0)
            self.assertEqual(frames[0].offset, 44)
            self.assertEqual(frames[1].offset, 44 + frames[0].size + 12)
            self.assertEqual(frames[1].offset + frames[1].size, len(data))
            self.assertEqual([f.pts_us for f in frames], [0, 33333])

    def test_every_truncated_prefix(self):
        for vp9 in [False, True]:
            data = fixture(vp9)
            for size in range(len(data)):
                with self.subTest(vp9=vp9, size=size):
                    self.assertEqual(self.parse(data[:size], vp9)[0], -1)

    def test_container_contract(self):
        changes = [(0, b'FAIL'), (4, b'\1\0'), (6, b'\x1f\0'), (8, b'AV01'),
                   (12, struct.pack('<H', 319)), (14, struct.pack('<H', 255)),
                   (16, struct.pack('<I', 0)), (20, struct.pack('<I', 2)),
                   (24, struct.pack('<I', 0)), (24, struct.pack('<I', 3)),
                   (24, struct.pack('<I', 0xffffffff)), (28, struct.pack('<I', 1))]
        for offset, replacement in changes:
            data = bytearray(fixture())
            data[offset:offset + len(replacement)] = replacement
            with self.subTest(offset=offset, replacement=replacement):
                self.assertEqual(self.parse(bytes(data))[0], -1)

    def test_lengths_trailing_data_and_size_bound(self):
        for size in [0, 0xffffffff, len(fixture())]:
            data = bytearray(fixture())
            struct.pack_into('<I', data, 32, size)
            self.assertEqual(self.parse(bytes(data))[0], -1)
        self.assertEqual(self.parse(fixture() + b'x')[0], -1)
        self.assertEqual(self.parse(fixture() + b'\0' * (1024 * 1024))[0], -1)

    def test_timestamps_are_bounded_and_monotonic(self):
        data = fixture()
        result, frames = self.parse(data)
        self.assertEqual(result, 0)
        for offset, timestamp in [(36, 1), (36, 1 << 63), (frames[1].offset - 8, 0),
                                  (frames[1].offset - 8, 2)]:
            bad = bytearray(data)
            struct.pack_into('<Q', bad, offset, timestamp)
            self.assertEqual(self.parse(bytes(bad))[0], -1)

    def test_vp8_keyframe_sync_dimensions_and_visibility(self):
        for offset, value in [(44, 0x11), (44, 0), (47, 0), (50, 1), (52, 1)]:
            data = bytearray(fixture())
            data[offset] = value
            self.assertEqual(self.parse(bytes(data))[0], -1)

    def test_vp9_profile_visibility_and_initial_keyframe(self):
        for value in [0x02, 0xc2, 0xa2, 0x92, 0x8a, 0x80, 0x86]:
            data = bytearray(fixture(True))
            data[44] = value
            self.assertEqual(self.parse(bytes(data), True)[0], -1)
        self.assertEqual(self.parse(fixture(), True)[0], -1)
        self.assertEqual(self.parse(fixture(True), False)[0], -1)


if __name__ == '__main__':
    unittest.main()
