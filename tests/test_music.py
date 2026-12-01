import numpy as np

import music

R, B = music.RATE, music.BLOCK


def song(bpm=120, secs=20, loud_from=12.0, silent_from=17.0):
    t = np.arange(int(secs * R)) / R
    beat = 60.0 / bpm
    ph = t % beat
    kick = np.sin(2 * np.pi * (60 + 80 * np.exp(-ph * 30)) * ph) * np.exp(-ph * 14)
    hat = np.random.default_rng(1).normal(0, 1, t.size) * 0.05 * (((t + beat / 2) % beat) < 0.03)
    pad = 0.08 * np.sin(2 * np.pi * 220 * t) * np.sin(2 * np.pi * 0.1 * t) ** 2
    x = 0.45 * kick + hat + pad
    x[t >= loud_from] *= 2.2
    x[t >= silent_from] = 0.0
    return x


def run(x):
    a = music.Analyzer()
    log = []
    for k in range(0, x.size - B, B):
        s = dict(a.feed(x[k:k + B], now=k / R))
        s["t"] = k / R
        log.append(s)
    return log


def at(log, sec):
    return min(log, key=lambda s: abs(s["t"] - sec))


def test_counts_beats_and_bpm():
    log = run(song())
    beats = at(log, 11.5)["beats"] - at(log, 1.5)["beats"]
    assert 18 <= beats <= 22, beats
    assert 110 <= at(log, 11)["bpm"] <= 130


def test_detects_the_big_moment_and_silence():
    log = run(song())
    assert any(s["intense"] for s in log if 12.5 < s["t"] < 16.5)
    assert not any(s["intense"] for s in log if 4 < s["t"] < 11.5)
    assert at(log, 18.5)["silent"]


def test_listener_reports_unavailable_cleanly(monkeypatch):
    # in CI there's no sound card: snapshot must still be a plain dict, never raise
    snap = music.LISTENER.snapshot()
    assert isinstance(snap, dict) and "running" in snap
