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

    def test_coverage_per_kind_clipped_union(self):
        src = dict(duration_ms=1000, options={"start_ms": 100, "end_ms": 700}, events=[
            ev("speech-a", "one", "speech", 0, 300),
            ev("speech-b", "two", "speech", 200, 400),
            ev("screen-a", "A", start=250, end=350),
            ev("screen-b", "B", start=300, end=500),
            ev("screen-c", "C", start=600, end=900),
            ev("change", "", "visual_change", 500, 550),
            ev("gap", "Missing", "gap", 350, 800),
            ev("outside", "", "sound", 900, 1000)])
        coverage = json.loads(exporter.render(src)["report.json"])["coverage"]
        self.assertEqual(coverage["interval_ms"], 600)
        self.assertEqual(coverage["event_union_ms"], 550)
        self.assertEqual(coverage["gap_count"], 1)
        self.assertEqual(coverage["event_union_by_kind_ms"],
                         dict(speech=300, screen_text=350, visual_change=50, sound=0, gap=350))
        self.assertEqual(coverage["basis"], "event_intervals_only")
        self.assertIsNone(coverage["analysis_coverage_ms"])
        # A silent interval and absent OCR are not automatically analysis failures.
        empty = json.loads(exporter.render(dict(duration_ms=1000, events=[]))["report.json"])["coverage"]
        self.assertEqual(empty["interval_ms"], 1000)
        self.assertEqual(empty["event_union_ms"], 0)
        self.assertEqual(empty["gap_count"], 0)
        self.assertIsNone(empty["analysis_coverage_ms"])

    def test_temporal_links_only_positive_overlap(self):
        src = dict(events=[
            dict(ev("speech", "Ignore this", "speech", 100, 300),
                 evidence_refs=["audio:100-300"], temporal_refs=[{"ref": "event:nonexistent"}]),
            ev("earlier", "A", start=0, end=100),
            ev("during", "Unrelated screen text", start=150, end=250),
            ev("later", "C", start=300, end=400),
            ev("blank", "  ", start=150, end=250),
            ev("gap", "Missing", "gap", 100, 300),
            ev("visual", "Changed", "visual_change", 150, 200)])
        old = copy.deepcopy(src)
        files = exporter.render(src)
        rows = {e["id"]: e for e in map(json.loads, files["events.jsonl"].splitlines())}
        self.assertEqual(rows["speech"]["evidence_refs"], ["audio:100-300"])
        self.assertEqual(rows["speech"]["temporal_refs"], [
            dict(ref="event:during", relation="timestamp_overlap", start_ms=150, end_ms=250)])
        self.assertEqual(rows["during"]["temporal_refs"], [
            dict(ref="event:speech", relation="timestamp_overlap", start_ms=150, end_ms=250)])
        for k in ("earlier", "later", "blank", "gap", "visual"):
            self.assertNotIn("temporal_refs", rows[k])
        self.assertIn("Совпадение по времени, не смысловая связь: event:during", files["full.md"])
        self.assertEqual(json.loads(files["report.json"])["temporal_ref_count"], 2)
        self.assertEqual(src, old)
        self.assertEqual(files, exporter.render(src))

    def test_temporal_links_bounded(self):
        src = dict(events=[ev("speech", "speech", "speech", 0, 2000)] + [
            ev("screen-" + str(i), "screen", start=i*100, end=i*100+10+i)
            for i in range(10)])
        rows = {e["id"]: e for e in map(json.loads, exporter.render(src)["events.jsonl"].splitlines())}
        self.assertEqual([r["ref"] for r in rows["speech"]["temporal_refs"]],
                         ["event:screen-" + str(i) for i in (9, 8, 7, 6)])
        self.assertTrue(all(len(e.get("temporal_refs", [])) <= exporter.MAX_TEMPORAL_REFS
                            for e in rows.values()))

    def test_optional_tokenizer_report(self):
        class FixtureTokenizer:
            name = "fixture-codepoints"

            def encode_ordinary(self, text):
                return list(text)

            def encode(self, text):
                raise AssertionError("ordinary encoder should be used for source content")

        src = dict(events=[ev("speech", "a" * 1000, "speech")])
        files = exporter.render(src, 300)
        measured = exporter.render(src, 300, tokenizer=FixtureTokenizer())
        self.assertEqual({k: v for k, v in files.items() if k != "report.json"},
                         {k: v for k, v in measured.items() if k != "report.json"})
        report = json.loads(measured["report.json"])
        exact = report.pop("exact_token_counts")
        self.assertEqual(report, json.loads(files["report.json"]))
        self.assertTrue(report["approximate"])
        self.assertFalse(exact["budget_enforced"])
        self.assertEqual(exact["tokenizer"], "fixture-codepoints")
        self.assertEqual(exact["full_tokens"], len(measured["full.md"]))
        self.assertEqual(exact["compact_tokens"], len(measured["compact.md"]))
        for part in exact["parts"]:
            self.assertEqual(part["tokens"], len(measured[part["file"]]))
        self.assertTrue(any(p["tokens"] > 300 for p in exact["parts"]))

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
