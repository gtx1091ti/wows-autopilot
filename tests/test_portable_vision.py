from pathlib import Path
import tempfile
import unittest

from build_portable import VISION_BUILD_ONLY, vision_dependencies


class PortableVisionTests(unittest.TestCase):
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
