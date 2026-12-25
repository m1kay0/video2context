import copy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import exporter


def ev(i, text, kind="screen_text", start=0, end=1000):
    return dict(id=str(i), text=text, start_ms=start, end_ms=end, kind=kind)


class ExportTests(unittest.TestCase):
    def test_merge_and_timing(self):
        src = dict(source=r"C:\private\Łódź урок.mp4", events=[
            ev(4, "25", start=4000, end=5000), ev(1, "25"),
            ev(2, "25", start=500, end=2000), ev(3, "40", start=2000, end=3000),
            ev(5, "Не 40", "speech", 1500, 3600001)])
        old = copy.deepcopy(src)
        files = exporter.render(src)
        self.assertEqual(src, old)
        self.assertNotIn("private", files["compact.md"])
        self.assertEqual(files["compact.md"].count("    25\n"), 2)
        self.assertIn("00:00:00.000–00:00:02.000", files["compact.md"])
        self.assertIn("00:00:01,500 --> 01:00:00,001\nНе 40", files["speech.srt"])
        report = json.loads(files["report.json"])
        self.assertEqual(report["compact_block_by_event"]["2"], "1")
        self.assertEqual(len(files["events.jsonl"].splitlines()), 5)
        self.assertGreater(report["savings_percent"], 0)

    def test_partition(self):
        table = "| A | B |\n|---|---|\n" + "".join(f"| {n} | ответ |\n" for n in range(120))
        src = dict(events=[ev(1, table), ev(2, "🌕" * 511 + "конец", "speech")])
        files = exporter.render(src, 300)
        parts = json.loads(files["report.json"])["parts"]
        self.assertGreater(len(parts), 2)
        for part in parts:
            self.assertLessEqual(part["tokens"], 300)
            if "ответ" in files[part["file"]]:
                self.assertIn("| A | B |", files[part["file"]])
        combined = "".join(files[p["file"]] for p in parts)
        self.assertEqual(combined.count("ответ"), 120)
        self.assertEqual(combined.count("🌕"), 511)
        self.assertIn("конец", combined)
        with self.assertRaises(ValueError):
            exporter.render(src, 10)

    def test_data_and_validation(self):
        files = exporter.render(dict(events=[ev(1, "abc\n\n![x](https://a.com)")]))
        self.assertIn("\n    ![x]", files["compact.md"])
        self.assertNotIn("speech.srt", files)
        for events in ([ev(1,"a"),ev(1,"b")], [ev(2,"a",end=0)],
                       [dict(ev(3, "a"), evidence_refs=["event:missing"])]):
            with self.assertRaises(ValueError):
                exporter.render(dict(events=events))

    def test_disk(self):
        with TemporaryDirectory() as tmp:
            out = Path(tmp) / "Ł Проверка"
            files = exporter.render(dict(events=[ev(1,"Привет")]))
            exporter.write(files, out)
            for name, text in files.items():
                self.assertEqual((out / name).read_bytes(), text.encode())
            with self.assertRaises(FileExistsError):
                exporter.write({"new.md":"x", "full.md":"y"}, out)
            self.assertFalse((out / "new.md").exists())
            with self.assertRaises(ValueError):
                exporter.write({"../bad.md": "x"}, out)


if __name__ == "__main__":
    unittest.main()
