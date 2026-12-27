"""Render a 25-second speech and screen reference from authorized PCM recordings."""
import argparse
import hashlib
import json
from pathlib import Path
import wave

import av
import numpy as np
from PIL import Image, ImageDraw, ImageFont

SAMPLE_RATE = 16000
FPS = 10
DURATION = 25
PUBLIC = {
    "screen": "ЛИПА-73",
    "rows": [["Узел", "Остаток"], ["Альфа", "12"], ["Бета", "37"]],
}


def speech_samples(path):
    if path is None:
        return np.zeros(3 * SAMPLE_RATE, dtype=np.int16)
    with wave.open(str(path), "rb") as audio:
        if (audio.getnchannels(), audio.getsampwidth(), audio.getframerate()) != (1, 2, SAMPLE_RATE):
            raise ValueError("Speech must be a mono 16 kHz PCM16 WAV.")
        if not 0 < audio.getnframes() <= 3 * SAMPLE_RATE:
            raise ValueError("Each spoken passage must fit within three seconds.")
        return np.frombuffer(audio.readframes(audio.getnframes()), dtype="<i2")


def render(directory, font_path, first=None, last=None, private_spec=None, *, blank_screen=False):
    if (first is None) != (last is None):
        raise ValueError("Provide both spoken passages or neither.")
    variant = "REF-25S-H1" if private_spec is not None else "REF-25S-V1"
    spec = PUBLIC if private_spec is None else private_spec
    if not isinstance(spec["screen"], str) or not spec["rows"] or any(
        len(row) != 2 or not all(isinstance(cell, str) for cell in row) for row in spec["rows"]
    ):
        raise ValueError("Expected screen text and a table with two columns.")
    pcm = np.zeros(DURATION * SAMPLE_RATE, dtype=np.int16)
    for start, source in ((3, first), (21, last)):
        samples = speech_samples(source)
        pcm[start*SAMPLE_RATE:start*SAMPLE_RATE + len(samples)] = samples

    font = ImageFont.truetype(str(font_path), 45)
    frames = {}
    for kind in ("blank", "screen", "table"):
        image = Image.new("RGB", (800, 450), "white")
        draw = ImageDraw.Draw(image)
        if kind == "screen":
            draw.text((64, 170), spec["screen"], font=font, fill="black")
        if kind == "table":
            for index, row in enumerate(spec["rows"]):
                y = 55 + index * 75
                for x, cell in zip((50, 400), row):
                    draw.rectangle((x, y, x + 350, y + 75), outline="black", width=2)
                    draw.text((x + 12, y + 10), cell, font=font, fill="black")
        frames[kind] = image

    directory.mkdir(parents=True, exist_ok=True)
    label = variant if first is not None else variant + "-visual-only"
    if blank_screen:
        label += "-blank"
    target = directory / (label + ".mkv")
    manifest = directory / (label + ".json")
    if target.exists() or manifest.exists():
        raise FileExistsError(label)
    with target.open("xb") as file, av.open(file, "w", format="matroska") as output:
        output.flags |= av.container.Flags.bitexact.value
        video = output.add_stream("ffv1", rate=FPS)
        video.width, video.height, video.pix_fmt = 800, 450, "bgr0"
        audio = output.add_stream("pcm_s16le", rate=SAMPLE_RATE)
        audio.layout = "mono"
        for stream in (audio, video):
            stream.codec_context.flags |= av.codec.context.Flags.bitexact.value
            stream.codec_context.thread_count = 1
        for index in range(DURATION * FPS):
            kind = "screen" if 80 <= index < 110 else "table" if 160 <= index < 200 else "blank"
            for packet in video.encode(av.VideoFrame.from_image(frames["blank" if blank_screen else kind])):
                output.mux(packet)
            begin, end = index * (SAMPLE_RATE // FPS), (index + 1) * (SAMPLE_RATE // FPS)
            frame = av.AudioFrame.from_ndarray(pcm[begin:end][None, :], format="s16", layout="mono")
            frame.sample_rate = SAMPLE_RATE
            for packet in audio.encode(frame):
                output.mux(packet)
        for stream in (audio, video):
            for packet in stream.encode(None):
                output.mux(packet)

    record = {
        "clip_id": variant,
        "duration_ms": DURATION * 1000,
        "sha256": hashlib.sha256(target.read_bytes()).hexdigest(),
        "font_sha256": hashlib.sha256(Path(font_path).read_bytes()).hexdigest(),
        "speech_supplied": first is not None,
        "file": target.name,
        "visual_intervals_ms": [] if blank_screen else [[8000, 11000], [16000, 20000]],
        "speech_windows_ms": [[3000, 6000], [21000, 24000]] if first else [],
    }
    with manifest.open("x", encoding="utf-8") as file:
        json.dump(record, file, indent=2)
    return target, record


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--font", type=Path, required=True)
    parser.add_argument("--first", type=Path)
    parser.add_argument("--last", type=Path)
    parser.add_argument("--private-spec", type=Path)
    parser.add_argument("--blank-screen", action="store_true")
    args = parser.parse_args()
    render(args.directory, args.font, args.first, args.last,
           json.loads(args.private_spec.read_text(encoding="utf-8")) if args.private_spec else None,
           blank_screen=args.blank_screen)
