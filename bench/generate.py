#!/usr/bin/env python3
"""Generate synthetic, silent, frame-aligned screencasts and exact annotations."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import tempfile

FPS = 30
FONT_CANDIDATES = (
    "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
    "/usr/local/share/fonts/DejaVuSansMono.ttf",
    "C:/Windows/Fonts/consola.ttf",
    "/System/Library/Fonts/Menlo.ttc",
)


def state(start, end, lines, commands=(), urls=(), layout="terminal"):
    return {"start_ms": start, "end_ms": end, "kind": "screen_text",
            "text": "\n".join(lines), "commands": list(commands), "urls": list(urls),
            "layout": layout}


def scenarios():
    terminal = [
        state(0, 12000, ["Подготовка проекта", "$ python --version", "Python 3.11.9"], ["python --version"]),
        state(12000, 30000, ["Установка пакета", "$ pip install pytest==8.3.5", "Successfully installed pytest"], ["pip install pytest==8.3.5"]),
        state(30000, 48000, ["Проверка", "$ python -m pytest -q", "12 passed in 0.80s"], ["python -m pytest -q"]),
        state(48000, 66000, ["Документация", "https://docs.python.org/3/library/pathlib.html"], urls=["https://docs.python.org/3/library/pathlib.html"]),
        state(66000, 90000, ["Готово", "$ git status --short", "?? notes.md"], ["git status --short"]),
    ]
    table = [
        state(0, 18000, ["Параметр         | Значение", "-----------------|----------", "OCR interval     | 2.0 sec", "Queue length     | 4"], layout="table"),
        state(18000, 36000, ["Параметр         | Значение", "-----------------|----------", "OCR interval     | 0.5 sec", "Queue length     | 8"], layout="table"),
        state(36000, 54000, ["Library  | Reference", "---------|--------------------------------------------", "pytest   | https://github.com/pytest-dev/pytest", "Pillow   | https://pillow.readthedocs.io/en/stable/"], urls=["https://github.com/pytest-dev/pytest", "https://pillow.readthedocs.io/en/stable/"], layout="table"),
        state(54000, 72000, ["Версия           | Тесты", "-----------------|----------", "v1.0             | 12", "v1.1             | 24"], layout="table"),
        state(72000, 90000, ["Версия           | Тесты", "-----------------|----------", "v1.0             | 12", "v1.1             | 25"], layout="table"),
    ]
    overlays = [
        state(0, 30000, ["Стабильный экран", "Build 100"]),
        state(30000, 30600, ["Стабильный экран", "Build 100", "WARNING: cache miss"], layout="overlay"),
        state(30600, 60000, ["Стабильный экран", "Build 100"]),
        state(60000, 60300, ["Стабильный экран", "Build 100", "$ npm run lint"], ["npm run lint"], layout="overlay"),
        state(60300, 90000, ["Стабильный экран", "Build 100"]),
    ]
    hi = [
        state(0, 3000, ["Снимок высокого разрешения", "$ python --version", "Python 3.11.9"], ["python --version"]),
        state(3000, 3600, ["Снимок высокого разрешения", "$ python --version", "Python 3.11.9", "NOTE: 42"], ["python --version"], layout="overlay"),
        state(3600, 10000, ["Reference", "https://github.com/pytest-dev/pytest"], urls=["https://github.com/pytest-dev/pytest"]),
    ]
    return {"terminal": (1920, 1080, terminal), "table": (1920, 1080, table),
            "overlay": (1920, 1080, overlays), "4k": (3840, 2160, hi)}


def select_font(path=None):
    for name in ([str(path)] if path else FONT_CANDIDATES):
        if Path(name).is_file():
            return Path(name)
    raise SystemExit("No monospace font with Cyrillic support found; pass --font PATH (DejaVu Sans Mono preferred).")


def render_png(filename, width, height, event, font_path):
    from PIL import Image, ImageDraw, ImageFont
    image = Image.new("RGB", (width, height), "#15181f")
    draw = ImageDraw.Draw(image)
    lines = event["text"].splitlines()
    layout = event["layout"]
    # 42 px at both resolutions intentionally stresses small relative OCR text in 4K.
    font_size = 42
    font = ImageFont.truetype(str(font_path), font_size)
    margins = 100
    top = 160
    while max(draw.textlength(line, font=font) for line in lines) > width - 2 * margins:
        font_size -= 1
        font = ImageFont.truetype(str(font_path), font_size)
    if layout == "table":
        draw.rectangle((margins - 25, top - 25, width - margins + 25, top + (len(lines) - 1) * 70 + 75), fill="#242c36")
    for i, line in enumerate(lines):
        y = top + i * 70
        color = "#e5e9f0" if not line.startswith("$") else "#89d185"
        if layout == "overlay" and i == len(lines) - 1:
            # Keep unchanged background text identical to the previous frame.
            y = height - 220
            draw.rectangle((margins - 25, y - 25, width - margins + 25, y + 80), fill="#344b65")
            color = "#ffffff"
        draw.text((margins, y), line, font=font, fill=color)
    image.save(filename)


def generate(out, clips, font_path, ffmpeg, quick=False):
    out.mkdir(parents=True, exist_ok=True)
    annotations = {"schema_version": 1, "synthetic": True, "silent": True, "fps": FPS,
                   "font_sha256": hashlib.sha256(font_path.read_bytes()).hexdigest(),
                   "font_name": font_path.name, "quick": quick, "clips": {}}
    for name in clips:
        width, height, events = scenarios()[name]
        if quick:
            # Retain short overlay durations and compress only long intervals.
            elapsed = 0
            shortened = []
            for event in events:
                dur = min(900, event["end_ms"] - event["start_ms"])
                shortened.append({**event, "start_ms": elapsed, "end_ms": elapsed + dur})
                elapsed += dur
            events = shortened
        duration_ms = events[-1]["end_ms"]
        movie = (out / f"{name}.mp4").resolve()
        with tempfile.TemporaryDirectory() as d:
            temp = Path(d)
            concat = ["ffconcat version 1.0"]
            for i, event in enumerate(events):
                fname = f"frame{i:03d}.png"
                render_png(temp / fname, width, height, event, font_path)
                concat += [f"file {fname}", "option framerate 30", f"duration {(event['end_ms'] - event['start_ms']) / 1000:.3f}"]
            concat += [f"file {fname}", "option framerate 30"]
            manifest = temp / "frames.ffconcat"
            manifest.write_text("\n".join(concat) + "\n", encoding="ascii")
            subprocess.run([ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-f", "concat", "-safe", "0", "-i", str(manifest),
                            "-t", f"{duration_ms / 1000:.3f}", "-vf", f"fps={FPS}", "-c:v", "libx264", "-preset", "ultrafast", "-threads", "2", "-pix_fmt", "yuv420p", "-an", str(movie)], check=True)
        annotations["clips"][name] = {"file": movie.name, "width": width, "height": height,
                                       "duration_ms": duration_ms,
                                       "events": [{k: v for k, v in e.items() if k != "layout"} for e in events]}
    target = out / "ground_truth.json"
    target.write_text(json.dumps(annotations, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return target


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--clip", action="append", choices=list(scenarios()), help="repeat to select multiple; defaults to all")
    parser.add_argument("--font", type=Path)
    parser.add_argument("--ffmpeg", default="ffmpeg")
    parser.add_argument("--quick", action="store_true", help="small smoke-test variant, not comparable to the full benchmark")
    args = parser.parse_args()
    ffmpeg = shutil.which(args.ffmpeg)
    if not ffmpeg:
        raise SystemExit("ffmpeg with libx264 is required")
    print(generate(args.out, args.clip or list(scenarios()), select_font(args.font), ffmpeg, args.quick))


if __name__ == "__main__":
    main()
