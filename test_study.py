import copy
import json
from pathlib import Path
import re
import unittest
from unittest.mock import patch

from exporter import render
from study import _candidates, _highlights, _template_key, MAX_HIGHLIGHT_CHARS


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
                         [("1", "speech", "whisper", 0), ("2", "screen_text", "ocr", 3000),
                          ("2", "screen_text", "ocr", 3000)])
        self.assertEqual(repo["deep_links"], ["https://github.com/foo/bar/blob/main/README.md",
                                              "https://github.com/foo/bar/issues/1"])
        self.assertNotEqual(repo["mentions"][1]["text_offset"], repo["mentions"][2]["text_offset"])
        self.assertEqual(set(entries), {"https://github.com/foo/bar", "https://example.com/docs",
                                      "https://github.com/topics/python", "https://evil.com/github.com/foo/other"})
        self.assertNotIn("SECRET", files["resources.json"])
        self.assertNotIn("password", files["resources.md"])
        self.assertIn("00:00:03.000–00:00:04.000", files["resources.md"])

    def test_resource_topics_use_url_hints_and_single_link_context(self):
        events = [
            ev(1, "https://github.com/Foo/framer-motion"),
            ev(2, "https://github.com/Foo/framer-motion/issues/10", "screen_text", 1000, 2000, "ocr"),
            ev(3, "Документация: https://api.example.com/v1", start=2000, end=3000),
            ev(4, "Для интерфейса используем https://example.com/tool", start=3000, end=4000),
            ev(5, "https://github.com/Foo/pytest", start=4000, end=5000),
            ev(6, "https://github.com/Foo/whisper-tools", start=5000, end=6000),
            ev(7, "https://github.com/Foo/postgres-client", start=6000, end=7000),
            ev(8, "https://example.com/course", start=7000, end=8000),
        ]
        result = dict(events=events)
        with patch("urllib.request.urlopen", side_effect=AssertionError("network")):
            files = render(result)
        idx = {item["url"]: item for item in json.loads(files["resources.json"])["resources"]}
        expected = {
            "https://github.com/foo/framer-motion": "animation",
            "https://api.example.com/v1": "api",
            "https://example.com/tool": "ui",
            "https://github.com/foo/pytest": "devtools",
            "https://github.com/foo/whisper-tools": "ai",
            "https://github.com/foo/postgres-client": "data",
            "https://example.com/course": "learning",
        }
        self.assertEqual({url: item["category"] for url, item in idx.items()}, expected)
        self.assertEqual(len(idx["https://github.com/foo/framer-motion"]["mentions"]), 2)
        context = idx["https://example.com/tool"]["classification"]
        self.assertEqual(context["method"], "keyword_heuristic_v1")
        self.assertFalse(context["verified"])
        self.assertEqual(context["signals"], [
            {"category": "ui", "rule": "интерфейс / інтерфейс", "source": "single_link_context", "event_id": "4"}])
        self.assertEqual(set(idx["https://api.example.com/v1"]["classification"]["candidates"]), {"api", "learning"})
        self.assertIn("### Анимация и графика", files["resources.md"])
        self.assertIn("### Интерфейсы и фронтенд", files["resources.md"])
        self.assertIn("неподтверждённая эвристика", files["resources.md"])
        self.assertEqual(files, render(result))

    def test_resource_topics_do_not_guess_conflicts_or_leak_query_tokens(self):
        events = [
            ev(1, "https://github.com/ui/neutral?token=animation"),
            ev(2, "https://plain.ai/chain", start=1000, end=2000),
            ev(3, "https://github.com/Foo/ui-animation", start=2000, end=3000),
            ev(4, "Для анимации https://example.com/x и API https://example.com/y", start=3000, end=4000),
            ev(5, "Анимация: https://example.com/z", start=4000, end=5000),
            ev(6, "API: https://example.com/z", start=5000, end=6000),
        ]
        files = render(dict(events=events))
        idx = {item["url"]: item for item in json.loads(files["resources.json"])["resources"]}
        for url in ("https://github.com/ui/neutral", "https://plain.ai/chain",
                    "https://example.com/x", "https://example.com/y"):
            self.assertEqual(idx[url]["category"], "uncategorized")
            self.assertEqual(idx[url]["classification"]["signals"], [])
        self.assertEqual(idx["https://github.com/foo/ui-animation"]["category"], "ambiguous")
        self.assertEqual(idx["https://example.com/z"]["category"], "ambiguous")
        self.assertEqual(set(idx["https://example.com/z"]["classification"]["candidates"]), {"animation", "api"})
        self.assertNotIn("token=animation", files["resources.json"])
        self.assertIn("### Неоднозначная тема", files["resources.md"])
        self.assertIn("### Без категории", files["resources.md"])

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
        self.assertEqual(len(chosen), 2)  # all 149 candidates share the same numeric template
        self.assertGreater(chosen[-1]["start_ms"], 125000)
        self.assertEqual([notes.index(event["text"]) for event in chosen],
                         sorted(notes.index(event["text"]) for event in chosen))
        self.assertEqual(files["transcript.txt"].count("Important step"), len(events))
        self.assertEqual(files, render(dict(events=events)))

    def test_synthetic_13min_highlights_select_distinct_templates(self):
        fixture = (Path(__file__).parent / "tests/synthetic_13min.srt").read_text(encoding="utf-8")
        events = [ev(i, "\n".join(block.splitlines()[2:]), start=i * 10000, end=(i+1) * 10000)
                  for i, block in enumerate(re.split(r"\n\s*\n", fixture.strip()))]
        candidates = _candidates(events)
        self.assertEqual(len(candidates), 78)
        selected = _highlights(events)
        templates = [_template_key(excerpt) for _, excerpt in selected]
        self.assertEqual(len(selected), 8)
        self.assertGreaterEqual(len(set(templates)), 5)
        self.assertTrue(all(templates.count(template) <= 2 for template in set(templates)))
        for prefix in ("Задача", "Изначальное значение", "Результат проверки", "Сохраните"):
            self.assertTrue(any(excerpt.startswith(prefix) for _, excerpt in selected), prefix)
        self.assertEqual([event["start_ms"] for event, _ in selected],
                         sorted(event["start_ms"] for event, _ in selected))

    def test_long_ocr_is_chunked_and_raw_duplicates_remain(self):
        long_text = "\n".join(["Наладьте интерфейс таблицы.", "Результаты проверки: " + "содержимое " * 100,
                               "Изначальное значение: подтвердилось."])
        duplicate = "Do not close the window before confirmation."
        events = [ev(1, long_text, "screen_text", 0, 1000, "ocr"),
                  ev(2, duplicate, start=1000, end=2000),
                  ev(3, duplicate, start=2000, end=3000)]
        candidates = _candidates(events)
        self.assertTrue(all(len(text) <= MAX_HIGHLIGHT_CHARS for _, text, _ in candidates))
        self.assertGreater(len([text for event, text, _ in candidates if event["id"] == "1"]), 1)
        self.assertEqual([text for _, text, _ in candidates].count(duplicate), 2)
        files = render(dict(events=events))
        self.assertEqual(files["transcript.txt"].count(duplicate), 2)
        self.assertLessEqual(files["notes.md"].count(duplicate), 1)
        self.assertIn("Наладьте интерфейс таблицы.", files["full.md"])
        self.assertIn("Изначальное значение: подтвердилось.", files["full.md"])
        self.assertIn("Экран (OCR)", files["notes.md"])

    def test_scheme_less_resources_and_sensitive_context(self):
        events = [ev(1, "Руководство: example.com/docs?token=SECRET1#SECRET2. "
                        "See www.example.org. Email: person@example.net/file. "
                        "Don't match foo/bar, report.pdf, www.example.com:8080/path?token=SECRET8, "
                        "https://guest:SECRET3@private.example.com or "
                        "ftp://other.example.com?key=SECRET4; example.net?secret=SECRET9"),
                  ev(2, "API: github.com/Foo/Bar/blob/main/SomeFile.md?key=SECRET5#SECRET6",
                     start=1000, end=2000),
                  ev(3, "API: github.com/Foo/Bar/blob/main/SomeFile.md?key=SECRET7",
                     start=2000, end=3000)]
        files = render(dict(events=events))
        idx = {item["url"]: item for item in json.loads(files["resources.json"])["resources"]}
        self.assertEqual(set(idx), {"https://example.com/docs", "https://www.example.org/",
                                   "https://github.com/foo/bar"})
        repo = idx["https://github.com/foo/bar"]
        self.assertEqual(repo["deep_links"], ["https://github.com/foo/bar/blob/main/SomeFile.md"])
        self.assertEqual(len(repo["mentions"]), 2)
        self.assertEqual(repo["category"], "api")
        self.assertIn("API:", repo["mentions"][0]["context"])
        self.assertIn("Руководство:", idx["https://example.com/docs"]["mentions"][0]["context"])
        self.assertIn("Контекст:", files["resources.md"])
        for name in ("resources.json", "resources.md"):
            self.assertNotIn("SECRET", files[name])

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
