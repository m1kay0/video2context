"""Generate an original 25-second fixture locally. Keep the hidden seed private."""
import argparse
import hashlib
import json
from pathlib import Path
import struct
import wave


def generate(directory, hidden_seed=None):
    identifier = "REF-25S-H1" if hidden_seed is not None else "REF-25S-V1"
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / (identifier + ".wav")
    seed = hashlib.sha256((hidden_seed or identifier).encode()).digest()
    with target.open("xb") as file, wave.open(file, "wb") as audio:
        audio.setparams((1, 2, 8000, 0, "NONE", "not compressed"))
        for second in range(25):
            amplitude = seed[second] * 30
            audio.writeframes(b"".join(struct.pack("<h", amplitude if i % 31 < 15 else -amplitude)
                                       if i < 800 and second % 5 == 0 else b"\0\0" for i in range(8000)))
    manifest = {"id": identifier, "sha256": hashlib.sha256(target.read_bytes()).hexdigest(),
                "duration_s": 25, "file": target.name}
    with (directory / (identifier + ".json")).open("x", encoding="utf-8") as file:
        json.dump(manifest, file, indent=2)
    return manifest


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--private-seed-file", type=Path)
    args = parser.parse_args()
    generate(args.directory, args.private_seed_file.read_text() if args.private_seed_file else None)
