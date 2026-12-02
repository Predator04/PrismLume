"""Turn a song into a PrismLume light sequence: every note, its pitch, the big hits and the sections.

    python scripts/sequence_song.py "Wizards in Winter.mp3" sequences/wizards-in-winter.json

The sequence lights one bulb per note at the note's pitch (low notes on the left, high on the
right), so fast runs race across the house; drum hits flash everything; colours change with each
section. Needs ffmpeg on PATH (only for making sequences; playing them doesn't).
The song itself is never copied into the sequence file: only timings and pitches.
"""
import json
import subprocess
import sys

import numpy as np

SR = 22050
N_FFT = 2048
HOP = 256                      # ~11.6 ms per frame: tight enough for fast violin runs


def decode(path):
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", path, "-ac", "1", "-ar", str(SR), "-f", "f32le", "-"],
                         check=True, capture_output=True).stdout
    return np.frombuffer(raw, dtype=np.float32)


def stft_mag(x):
    win = np.hanning(N_FFT).astype(np.float32)
    n = 1 + (len(x) - N_FFT) // HOP
    frames = np.lib.stride_tricks.as_strided(x, shape=(n, N_FFT), strides=(x.strides[0] * HOP, x.strides[0]))
    return np.abs(np.fft.rfft(frames * win, axis=1)).astype(np.float32)


def band(freqs, lo, hi):
    return (freqs >= lo) & (freqs < hi)


def peaks(env, times, min_gap, k, window_s=1.0):
    """Peaks of env that stand out from the local median by k * local spread."""
    w = max(3, int(window_s / (HOP / SR)))
    pad = np.pad(env, (w, w), mode="edge")
    view = np.lib.stride_tricks.sliding_window_view(pad, 2 * w + 1)[: len(env)]
    med = np.median(view, axis=1)
    mad = np.median(np.abs(view - med[:, None]), axis=1) + 1e-9
    out, last = [], -9.0
    for i in range(1, len(env) - 1):
        if env[i] >= env[i - 1] and env[i] > env[i + 1] and env[i] > med[i] + k * mad[i] and times[i] - last >= min_gap:
            out.append(i)
            last = times[i]
    return out


def analyse(path):
    x = decode(path)
    duration = len(x) / SR
    S = stft_mag(x)
    freqs = np.fft.rfftfreq(N_FFT, 1 / SR)
    times = (np.arange(len(S)) * HOP + N_FFT / 2) / SR
    L = np.log1p(100 * S)
    flux = np.maximum(0, np.diff(L, axis=0, prepend=L[:1]))

    mid = band(freqs, 180, 5000)
    low = band(freqs, 35, 160)
    note_env = flux[:, mid].sum(axis=1)
    hit_env = flux[:, low].sum(axis=1) + 0.35 * flux.sum(axis=1)
    rms = np.sqrt((S ** 2).mean(axis=1))

    # ---- notes: onset + pitch of the strongest partial between 260 Hz and 3 kHz (the melody:
    # violins, lead guitar, synth), not the rhythm guitar / bass droning underneath
    pf = band(freqs, 260, 3000)
    pfreqs = freqs[pf]
    notes = []
    for i in peaks(note_env, times, min_gap=0.085, k=2.2):
        j = min(len(S) - 1, i + 2)                      # a moment after the attack
        spec = S[j, pf] * (pfreqs ** 0.15)              # lean slightly to the top line
        f = float(pfreqs[int(np.argmax(spec))])
        notes.append({"t": round(float(times[i]), 3), "midi": round(69 + 12 * np.log2(f / 440), 2),
                      "v": float(note_env[i])})

    # ---- BANGS: the whole band hitting at once (lows, mids and highs all jump together).
    # Scored against the whole song, so only the real slams count, not the steady drum beat.
    lo_f = flux[:, band(freqs, 35, 200)].mean(axis=1)
    mi_f = flux[:, band(freqs, 200, 2000)].mean(axis=1)
    hi_f = flux[:, band(freqs, 2000, 9000)].mean(axis=1)
    full = np.convolve(np.cbrt(lo_f * mi_f * hi_f), np.ones(3) / 3, mode="same")
    ref = np.percentile(full, 99)
    bangs = []
    for i in np.argsort(-full):
        if full[i] < 0.75 * ref:
            break
        if all(abs(times[i] - b["t"]) > 0.25 for b in bangs):
            bangs.append({"t": round(float(times[i]), 3), "v": round(float(min(1.0, full[i] / ref)), 3)})
    bangs.sort(key=lambda b: b["t"])

    # ---- big hits: drums / bass stabs / full-band slams
    hits = [{"t": round(float(times[i]), 3), "v": float(hit_env[i])}
            for i in peaks(hit_env, times, min_gap=0.18, k=5.0, window_s=2.0)]

    # ---- loudness every 0.25 s (0..1) and sections where it changes a lot
    step = 0.25
    per = int(step * SR / HOP)
    loud = np.array([rms[k:k + per].mean() for k in range(0, len(rms), per)])
    loud = loud / (np.percentile(loud, 98) + 1e-9)
    smooth = np.convolve(loud, np.ones(16) / 16, mode="same")            # ~4 s
    change = np.abs(np.convolve(np.diff(smooth, prepend=smooth[0]), np.ones(4) / 4, mode="same"))
    bounds, last = [0.0], 0.0
    for k in np.argsort(-change):
        t = k * step
        if change[k] < 0.012:
            break
        if all(abs(t - b) >= 9 for b in bounds) and 4 < t < duration - 4:
            bounds.append(t)
    bounds = sorted(bounds)
    sections = []
    for a, b in zip(bounds, bounds[1:] + [duration]):
        seg = loud[int(a / step):max(int(a / step) + 1, int(b / step))]
        sections.append({"t": round(a, 2), "end": round(b, 2), "level": round(float(seg.mean()), 3)})

    # pitch -> position 0 (left, low) .. 1 (right, high) by rank, so the notes spread over every bulb
    # while a rising run still moves right; velocity normalised over the song
    if notes:
        mids = np.array([n["midi"] for n in notes])
        ranks = (np.argsort(np.argsort(mids, kind="stable"), kind="stable") + 0.5) / len(mids)
        vmax = np.percentile([n["v"] for n in notes], 95)
        for n, r in zip(notes, ranks):
            n["pos"] = round(float(r), 3)
            n["v"] = round(float(min(1.0, n["v"] / vmax)), 3)
    # hit strength against the hits around it (±6 s): in a loud, distorted part every drum hit
    # is buried in the wall of sound, so compare it with its neighbours, not with the whole song
    if hits:
        ts = np.array([h["t"] for h in hits])
        vs = np.array([h["v"] for h in hits])
        for h in hits:
            near = vs[np.abs(ts - h["t"]) <= 6.0]
            h["v"] = round(float(min(1.0, h["v"] / (np.percentile(near, 85) + 1e-9))), 3)

    gaps = np.diff([h["t"] for h in hits])
    gaps = gaps[(gaps > 0.25) & (gaps < 1.2)]
    bpm = 60 / np.median(gaps) if len(gaps) else 0
    while bpm and bpm < 90:
        bpm *= 2
    return {"version": 1, "duration": round(duration, 3), "bpm": round(float(bpm), 1),
            "notes": notes, "hits": hits, "bangs": bangs, "sections": sections,
            "loudness": [round(float(v), 3) for v in loud], "loudness_step": step}


if __name__ == "__main__":
    src, dst = sys.argv[1], sys.argv[2]
    seq = analyse(src)
    seq["title"] = sys.argv[3] if len(sys.argv) > 3 else src.rsplit("/", 1)[-1].rsplit("\\", 1)[-1].rsplit(".", 1)[0]
    with open(dst, "w", encoding="utf-8") as f:
        json.dump(seq, f, separators=(",", ":"))
    print(f"{seq['title']}: {seq['duration']:.0f}s, {len(seq['notes'])} notes, {len(seq['bangs'])} bangs, {len(seq['hits'])} hits, "
          f"~{seq['bpm']} BPM, {len(seq['sections'])} sections")
    for s in seq["sections"]:
        print(f"  {int(s['t'] // 60)}:{s['t'] % 60:05.2f} - {int(s['end'] // 60)}:{s['end'] % 60:05.2f}  loudness {s['level']:.2f}")
