import copy
import json
import unittest
from unittest.mock import patch

from exporter import render


def ev(i, text, kind="speech", start=0, end=1000, source="whisper"):
    return dict(id=str(i), text=text, start_ms=start, end_ms=end, kind=kind, source=source)


class StudyExportsTests(unittest.TestCase):
    def test_explicit_links_only_canonicalized_with_evidence(self):
        events = [ev(1, "Open [the repository](https://github.com/Foo/Bar.git?token=SECRET). "
                        "See https://example.com/docs?secret=SECRET#fragment."),
                  ev(2, "github.com/foo/bar/blob/main/README.md; https://github.com/FOO/BAR/issues/1",
                     "screen_text", 3000, 4000, "ocr"),
                  ev(3, "Foo/Other is not a URL; https://github.com/topics/python. "
                        "https://evil.com/github.com/foo/other https://guest:password@github.com/foo/other "
                        "ftp://github.com/foo/other https://localhost/private https://127.0.0.1/path", start=4000, end=5000),
                  ev(4, "https://github.com/ignore/this", "visual_change", 4000, 5000)]
        result = dict(source="https://www.youtube.com/watch?v=abc123def45&tracking=x", events=events)
        before = copy.deepcopy(result)
        # Exporting never fetches a network resource.
        with patch("urllib.request.urlopen", side_effect=AssertionError("network")):
            files = render(result)
        self.assertEqual(result, before)
        data = json.loads(files["resources.json"])
        self.assertEqual(data["source"], "https://youtu.be/abc123def45")
        entries = {item["url"]: item for item in data["resources"]}
        repo = entries["https://github.com/foo/bar"]
        self.assertEqual(repo["kind"], "github_repository")
        self.assertFalse(repo["verified"])
        self.assertEqual([(x["event_id"], x["kind"], x["source"], x["start_ms"]) for x in repo["mentions"]],
                         [("1", "speech", "whisper", 0), ("2", "screen_text", "ocr", 3000)])
        self.assertEqual(set(entries), {"https://github.com/foo/bar", "https://example.com/docs",
                                      "https://github.com/topics/python", "https://evil.com/github.com/foo/other"})
        self.assertNotIn("SECRET", files["resources.json"])
        self.assertNotIn("password", files["resources.md"])
        self.assertIn("00:00:03.000–00:00:04.000", files["resources.md"])

    def test_notes_are_literal_and_transcript_is_complete(self):
        a = "Use 10 units.\n\n![danger](https://example.com/image.png)"
        b = "Do not use 10 units; use 20 instead."
        result = dict(events=[ev(1, a), ev(2, b, start=1000, end=2000),
                              ev(3, "Screen screenshot", "screen_text", 2000, 3000),
                              ev(4, "Missed frame", "gap", 3000, 4000)],
                      state="partial", warnings=["Test warning\r# heading"])
        files = render(result)
        self.assertIn("Это не ИИ-пересказ", files["notes.md"])
        self.assertIn("Обработка завершена частично", files["notes.md"])
        self.assertIn("    Test warning\n    # heading", files["notes.md"])
        self.assertIn("    ![danger]", files["notes.md"])
        self.assertIn("    " + b, files["notes.md"])
        self.assertIn("00:00:01.000–00:00:02.000", files["notes.md"])
        self.assertIn("пропусков обработки — 1", files["notes.md"])
        self.assertIn(a, files["transcript.txt"])
        self.assertIn(b, files["transcript.txt"])
        self.assertNotIn("Screen screenshot", files["transcript.txt"])

    def test_long_video_study_notes_are_bounded_and_chronological(self):
        events = [ev(i, f"Important step {i}: save the settings for {i + 20} seconds.",
                     start=(i-1)*1000, end=i*1000) for i in range(1, 150)]
        files = render(dict(events=events))
        notes = files["notes.md"]
        chosen = [event for event in events if "    " + event["text"] + "\n" in notes]
        self.assertLessEqual(len(chosen), 12)
        self.assertGreaterEqual(len(chosen), 10)
        self.assertGreater(chosen[-1]["start_ms"], 125000)
        self.assertEqual([notes.index(event["text"]) for event in chosen],
                         sorted(notes.index(event["text"]) for event in chosen))
        self.assertEqual(files["transcript.txt"].count("Important step"), len(events))
        self.assertEqual(files, render(dict(events=events)))

    def test_empty_and_sources(self):
        files = render(dict(events=[], source=r"C:\private\test.mp4"))
        self.assertEqual(json.loads(files["resources.json"])["resources"], [])
        self.assertNotIn("private", files["notes.md"])
        self.assertIn("Речь не обнаружена", files["transcript.txt"])
        for source, expected in (
                ("https://www.tiktok.com/@demo/video/7540000000000000001?secret=yes", "https://www.tiktok.com/@demo/video/7540000000000000001"),
                ("https://vm.tiktok.com/AbC123/?secret=yes", "https://vm.tiktok.com/AbC123/"),
                ("https://www.instagram.com/reel/AbC123/?secret=yes", "https://www.instagram.com/reel/AbC123/"),
                ("https://guest:password@www.tiktok.com/@demo/video/7540000000000000001", "www.tiktok.com")):
            files = render(dict(events=[], source=source, title=source))
            self.assertEqual(json.loads(files["resources.json"])["source"], expected)
            self.assertNotIn("secret=yes", files["notes.md"])
            self.assertNotIn("password", files["notes.md"])


if __name__ == "__main__":
    unittest.main()
