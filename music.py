"""Music sync: listen to whatever the PC is playing (Spotify, YouTube, anything) through the
sound card's loopback — no microphone — and turn it into beats, bass, loudness and "big moment"
detection that the Music Sync show reacts to.

The analysis (Analyzer) is pure numpy so it can be tested with synthetic audio; the capture
(Listener) needs the `soundcard` package and a Windows WASAPI / PulseAudio output device.
"""
import collections
import threading
import time
import warnings

try:
    import numpy as np
except Exception:  # pragma: no cover - numpy is a hard requirement for music sync
    np = None

RATE = 48000
BLOCK = 1024  # ~21 ms per analysis step


class Analyzer:
    """Feed it blocks of mono samples; it keeps a live picture of the music."""

    def __init__(self, rate=RATE):
        self.rate = rate
        self.bass_hist = collections.deque(maxlen=int(1.0 * rate / BLOCK))      # ~1 s
        self.level_short = collections.deque(maxlen=int(1.5 * rate / BLOCK))    # ~1.5 s
        self.level_long = collections.deque(maxlen=int(12 * rate / BLOCK))      # ~12 s
        self.peak = 1e-4
        self.bass_peak = 1e-4
        self.last_beat = -9.0
        self.beat_times = collections.deque(maxlen=12)
        self.state = {"level": 0.0, "bass": 0.0, "treble": 0.0, "beats": 0, "beat_at": 0.0,
                      "bpm": 0.0, "intense": False, "silent": True}

    def feed(self, mono, now=None):
        now = time.monotonic() if now is None else now
        x = np.asarray(mono, dtype=np.float32)
        if x.size == 0:
            return self.state
        rms = float(np.sqrt(np.mean(x * x)))
        spec = np.abs(np.fft.rfft(x * np.hanning(x.size)))
        freqs = np.fft.rfftfreq(x.size, 1.0 / self.rate)
        bass = float(spec[(freqs >= 35) & (freqs <= 160)].sum())
        treble = float(spec[(freqs >= 4000) & (freqs <= 12000)].sum())

        # automatic gain: works the same for quiet and loud playback
        self.peak = max(rms, self.peak * 0.9995)
        self.bass_peak = max(bass, self.bass_peak * 0.9995)
        level = min(1.0, rms / self.peak) if self.peak > 1e-4 else 0.0
        bass_n = min(1.0, bass / self.bass_peak) if self.bass_peak > 1e-6 else 0.0
        silent = rms < 0.003

        # beat = bass jumps well above its recent average (and not too soon after the last one)
        avg = (sum(self.bass_hist) / len(self.bass_hist)) if self.bass_hist else bass
        self.bass_hist.append(bass)
        is_beat = (not silent and bass > avg * 1.45 and bass_n > 0.35 and now - self.last_beat > 0.27)
        if is_beat:
            if 0.27 < now - self.last_beat < 2.0:
                self.beat_times.append(now - self.last_beat)
            self.last_beat = now
            self.state["beats"] += 1
            self.state["beat_at"] = now

        # "big moment": the last second and a half is much louder than the last twelve
        self.level_short.append(rms)
        self.level_long.append(rms)
        s = sum(self.level_short) / len(self.level_short)
        l_ = sum(self.level_long) / len(self.level_long)
        intense = (not silent) and len(self.level_long) > 100 and s > l_ * 1.25

        bpm = 0.0
        if len(self.beat_times) >= 4:
            med = sorted(self.beat_times)[len(self.beat_times) // 2]
            bpm = 60.0 / med
            while bpm < 80:
                bpm *= 2
            while bpm > 180:
                bpm /= 2
        self.state.update(level=level, bass=bass_n, treble=min(1.0, treble / (self.bass_peak + 1e-6) * 3),
                          bpm=round(bpm, 1), intense=intense, silent=silent)
        return self.state


class Listener:
    """Background thread capturing the PC's audio output. One shared instance."""

    def __init__(self):
        self.analyzer = None
        self.thread = None
        self.stop_ev = threading.Event()
        self.users = 0
        self.lock = threading.Lock()
        self.error = None
        self.device = None

    @staticmethod
    def available():
        if np is None:
            return False, "numpy is not installed"
        try:
            import soundcard  # noqa: F401
            return True, None
        except Exception as e:
            return False, f"audio capture unavailable: {e}"

    def acquire(self):
        """Start listening (reference-counted, so several shows can share it)."""
        with self.lock:
            self.users += 1
            if self.thread and self.thread.is_alive():
                return
            self.stop_ev.clear()
            self.analyzer = Analyzer()
            self.error = None
            self.thread = threading.Thread(target=self._run, daemon=True)
            self.thread.start()

    def release(self):
        with self.lock:
            self.users = max(0, self.users - 1)
            if self.users == 0:
                self.stop_ev.set()

    def snapshot(self):
        a = self.analyzer
        s = dict(a.state) if a else {}
        s.update(running=bool(self.thread and self.thread.is_alive()), error=self.error, device=self.device)
        return s

    def _run(self):
        ok, err = self.available()
        if not ok:
            self.error = err
            return
        try:
            import soundcard as sc
            warnings.filterwarnings("ignore", module="soundcard")
            try:  # Windows: COM must be initialised on this thread
                import ctypes
                ctypes.windll.ole32.CoInitializeEx(None, 0)
            except Exception:
                pass
            spk = sc.default_speaker()
            self.device = spk.name
            mic = sc.get_microphone(id=str(spk.name), include_loopback=True)
            with mic.recorder(samplerate=RATE, blocksize=BLOCK) as rec:
                while not self.stop_ev.is_set():
                    data = rec.record(numframes=BLOCK)
                    mono = data.mean(axis=1) if data.ndim == 2 else data
                    self.analyzer.feed(mono)
        except Exception as e:
            self.error = f"audio capture failed: {e}"


LISTENER = Listener()
