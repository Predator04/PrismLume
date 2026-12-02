"""Make a song show from the command line (the Studio page in PrismLume does the same thing):

    python scripts/sequence_song.py "Wizards in Winter.mp3" <data>/sequences/wizards-in-winter.json "Wizards in Winter"

Needs ffmpeg on PATH to decode the song. Copy the song next to the .json as <name>.mp3 so the
dashboard and phone app can play it.
"""
import json
import os
import subprocess
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import songmap  # noqa: E402


def decode(path):
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", path, "-ac", "1", "-ar", str(songmap.SR), "-f", "f32le", "-"],
                         check=True, capture_output=True).stdout
    return np.frombuffer(raw, dtype=np.float32)


if __name__ == "__main__":
    src, dst = sys.argv[1], sys.argv[2]
    seq = songmap.analyse(decode(src))
    seq["title"] = sys.argv[3] if len(sys.argv) > 3 else os.path.splitext(os.path.basename(src))[0]
    with open(dst, "w", encoding="utf-8") as f:
        json.dump(seq, f, separators=(",", ":"))
    print(f"{seq['title']}: {seq['duration']:.0f}s, {len(seq['notes'])} notes, {len(seq['bangs'])} bangs, "
          f"{len(seq['hits'])} hits, ~{seq['bpm']} BPM, {len(seq['sections'])} sections")
