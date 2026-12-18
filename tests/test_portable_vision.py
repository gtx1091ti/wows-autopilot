from pathlib import Path
import tempfile
import unittest

from build_portable import VISION_BUILD_ONLY, omit_build_launchers, vision_dependencies


class PortableVisionTests(unittest.TestCase):
    def test_cli_stubs_and_only_their_record_entries_are_omitted(self):
        with tempfile.TemporaryDirectory() as tmp:
            packages=Path(tmp)
            cli=packages/'bin'
            cli.mkdir()
            record=packages/'numpy.dist-info/RECORD'
            record.parent.mkdir()
            kept=b'numpy/core.py,hash,1\r\n../../bin/unrelated.exe,hash,2\r\n'
            (cli/'unrelated.exe').write_bytes(b'ok')
            names=('f2py.exe','numba','numpy-config.exe','rapidocr_onnxruntime.exe')
            for name in names:
                (cli/name).write_bytes(b'generated console stub')
            record.write_bytes(kept+b''.join(f'../../bin/{n},hash,3\r\n'.encode() for n in names))
            omit_build_launchers(packages)
            omit_build_launchers(packages)
            self.assertEqual(record.read_bytes(),kept)
            self.assertEqual(list(cli.iterdir()),[cli/'unrelated.exe'])

    def test_every_pin_is_explicitly_assigned_once(self):
        lock=Path(__file__).resolve().parents[1]/'requirements-vision-lock.txt'
        runtime,build_only=vision_dependencies(lock)
        pins=[line for line in lock.read_text(encoding='utf8').splitlines()
              if line and not line.startswith('#')]
        self.assertCountEqual(runtime+build_only,pins)
        self.assertEqual({p.partition('==')[0] for p in build_only},VISION_BUILD_ONLY)
        self.assertIn('rapidocr-onnxruntime==1.2.3',runtime)
        self.assertFalse(any(p.startswith('onnxruntime==') for p in runtime))

    def test_unpinned_or_incomplete_builds_are_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'vision.txt'
            for line in ('onnxruntime==1.32.0','onnxruntime>=1.32.0','-r file.txt'):
                path.write_text(line,encoding='utf8')
                with self.assertRaises(ValueError):vision_dependencies(path)
