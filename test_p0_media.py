import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import wave

import exporter
import media
from engine import failure
from test_social import REEL


class OfflineMediaContracts(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def analyze(self, path, **options):
        return media.analyze(str(path), self.root, options, lambda *args: None, lambda: False)

    def test_silence_stays_silent_without_loading_model(self):
        path = self.root/"silence.wav"
        with wave.open(str(path), "wb") as file:
            file.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
            file.writeframes(b"\0" * 64000)
        with patch("faster_whisper.WhisperModel") as model:
            result = self.analyze(path, allow_download=False)
            model.assert_not_called()
        self.assertFalse(any(event["kind"] == "speech" for event in result["events"]))
        self.assertLessEqual(result["metrics"].get("asr_calls", 0), 0)

    def test_transcript_retains_provenance_without_claiming_visible_evidence(self):
        path = self.root/"transcript.txt"
        path.write_text("0:00 Caption claim\n0:02 Python Example", encoding="utf-8")
        with patch.object(media, "_tesseract") as ocr, patch.object(media, "_recognize") as speech:
            result = self.analyze(path)
            ocr.assert_not_called()
            speech.assert_not_called()
        self.assertTrue(all(event["source"] == "transcript" for event in result["events"]))
        self.assertEqual(result["video_path"], "")
        report = json.loads(exporter.render(result)["report.json"])
        self.assertEqual(report["counts"].get("screen_text", 0), 0)
        self.assertTrue(report["metrics"]["estimated_end"])

    def test_missing_model_never_downloads_in_offline_mode(self):
        path = self.root/"signal.wav"
        with wave.open(str(path), "wb") as file:
            file.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
            file.writeframes(b"\x10\x07\xf0\xf8" * 8000)
        with patch("faster_whisper.utils.download_model", side_effect=FileNotFoundError) as lookup:
            with self.assertRaises(RuntimeError) as ctx:
                self.analyze(path, allow_download=False, mode="speech", device="cpu")
        self.assertEqual(failure(ctx.exception, "asr")["code"], "model_missing")
        lookup.assert_called_once_with("base", local_files_only=True)

    def test_classifies_source_rejections_without_faking_subtitles(self):
        import yt_dlp
        for message, code in (
            ("HTTP Error 403", "source_forbidden"),
            ("Content unavailable", "source_unavailable"),
            ("Private video", "source_restricted"),
            ("HTTP Error 429", "source_rate_limited"),
        ):
            with self.subTest(code=code):
                with patch.object(yt_dlp.YoutubeDL, "extract_info", side_effect=RuntimeError(message)):
                    with patch.object(media, "_public_vtt") as fallback:
                        with self.assertRaises(RuntimeError) as ctx:
                            media._download(REEL, self.root, {}, lambda *args: None)
                        fallback.assert_not_called()
                self.assertEqual(failure(ctx.exception, "download")["code"], code)
