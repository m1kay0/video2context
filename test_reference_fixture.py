from pathlib import Path
import tempfile
import unittest
import wave

from deploy.reference_fixture import generate


class ReferenceFixtureTest(unittest.TestCase):
    def test_public_and_hidden_fixtures(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            public = generate(root / "first")
            self.assertEqual(public, generate(root / "repeat"))
            hidden = generate(root / "private", "synthetic seed used only for this test")
            self.assertNotEqual(public["sha256"], hidden["sha256"])
            with wave.open(str(root / "private" / hidden["file"]), "rb") as audio:
                self.assertEqual(audio.getnframes(), 25 * audio.getframerate())
