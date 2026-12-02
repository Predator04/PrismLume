"""PrismLume shows, second generation.

Unlike the classic effects (which only know the order of the bulbs), these shows know
WHERE each bulb sits on your layout, so ripples spread out across the yard, a beam
sweeps edge to edge, etc. They are pure frame generators — no network code — so they
can be rendered and tested offline:

    show = SHOWS["ripple"](pts, colors)   # pts: [(x, y)] per bulb in show order, 0..1
    show.frame(t)                          # -> [[r, g, b], ...] one colour per bulb

`t` is show time in seconds (the runner speeds it up/slows it down with the speed slider).
"""
import math
import random
import colorsys

BLACK = [0, 0, 0]
WHITE = [255, 255, 255]

# new colour palettes (also offered as presets in the UI)
PALETTES = {
    "Neon":        [[255, 0, 140], [140, 0, 255], [0, 220, 255], [0, 255, 120]],
    "Synthwave":   [[255, 0, 128], [150, 0, 255], [0, 200, 255], [255, 90, 0]],
    "Lava Lamp":   [[255, 30, 0], [255, 110, 0], [220, 0, 90], [120, 0, 180]],
    "Galaxy":      [[10, 0, 70], [70, 0, 150], [150, 0, 130], [0, 70, 140]],
    "Toxic":       [[120, 255, 0], [0, 255, 90], [200, 255, 0], [0, 180, 60]],
    "Cotton Candy": [[255, 120, 200], [120, 200, 255], [200, 140, 255]],
    "Ember":       [[255, 60, 0], [255, 140, 10], [180, 20, 0]],
    "Ice & Fire":  [[0, 150, 255], [200, 240, 255], [255, 80, 0], [255, 0, 0]],
    "Tropical":    [[255, 90, 60], [255, 200, 0], [0, 220, 170], [0, 140, 255]],
    "Cyberpunk":   [[255, 230, 0], [0, 255, 255], [255, 0, 180]],
}


# ---------- colour helpers ----------
def clamp(c):
    return [max(0, min(255, int(round(v)))) for v in c]


def mix(a, b, t):
    t = max(0.0, min(1.0, t))
    return [a[i] + (b[i] - a[i]) * t for i in range(3)]


def scale(c, k):
    return [v * k for v in c]


def add(a, b):
    return [a[i] + b[i] for i in range(3)]


def pal_at(pal, x):
    """Smoothly blended colour at position x (wraps) along a palette."""
    m = len(pal)
    p = (x % 1.0) * m
    i = int(p)
    return mix(pal[i % m], pal[(i + 1) % m], p - i)


def hsv(h, s=1.0, v=1.0):
    r, g, b = colorsys.hsv_to_rgb(h % 1.0, s, v)
    return [r * 255, g * 255, b * 255]


def _pal(colors, default):
    """Use the user's colours when there are at least two; one colour makes a dull show."""
    cs = [list(c) for c in (colors or []) if isinstance(c, (list, tuple)) and len(c) == 3]
    return cs if len(cs) >= 2 else [list(c) for c in default]


def normalize(pts):
    """Stretch positions to fill 0..1 over the area the bulbs actually cover (keeps aspect
    for distances via `span`). Missing/degenerate layouts fall back to a straight line."""
    n = len(pts)
    if n == 0:
        return [], 1.0
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    w, h = max(xs) - min(xs), max(ys) - min(ys)
    if w < 1e-6 and h < 1e-6:
        return [(i / max(n - 1, 1), 0.5) for i in range(n)], 1.0
    span = max(w, h)
    out = [((x - min(xs)) / w if w > 1e-6 else 0.5,
            (y - min(ys)) / h if h > 1e-6 else 0.5) for x, y in pts]
    return out, span


class _Show:
    # how much show time one full "part" takes, so a party lets it finish instead of cutting it off
    LENGTH = 15.0

    @classmethod
    def length(cls, n):
        return cls.LENGTH

    def __init__(self, pts, colors, default_pal, seed=None):
        self.n = len(pts)
        self.raw = list(pts)
        self.pts, span = normalize(pts)
        # true-aspect coordinates (for round ripples on a wide layout)
        xs = [p[0] for p in pts] or [0]
        ys = [p[1] for p in pts] or [0]
        s = span or 1.0
        self.true = [((x - min(xs)) / s, (y - min(ys)) / s) for x, y in pts]
        self.u = [i / max(self.n - 1, 1) for i in range(self.n)]  # position along the chain
        self.pal = _pal(colors, default_pal)
        self.rnd = random.Random(seed)


# 1. RIPPLE — rings of colour spread out from a random bulb across the real layout, overlapping
class Ripple(_Show):
    LENGTH = 8 * 1.1 + 1.7 / 0.6        # eight ripples, the last one rolls all the way out

    def __init__(self, pts, colors, seed=None):
        super().__init__(pts, colors, PALETTES["Neon"], seed)
        self.rings, self.next_t, self.k = [], 0.0, 0

    def frame(self, t):
        if t >= self.next_t:
            o = self.true[self.rnd.randrange(self.n)] if self.n else (0, 0)
            self.rings.append((o, t, self.pal[self.k % len(self.pal)]))
            self.k += 1
            self.next_t = t + 1.1
        self.rings = [r for r in self.rings if (t - r[1]) * 0.6 < 1.7]
        bg = scale(self.pal[(self.k - 1) % len(self.pal)], 0.05)
        out = []
        for (x, y) in self.true:
            c = list(bg)
            for (ox, oy), born, col in self.rings:
                r = (t - born) * 0.6
                d = math.hypot(x - ox, y - oy)
                amp = math.exp(-((d - r) / 0.09) ** 2) * max(0.0, 1 - r / 1.7)
                c = add(c, scale(col, amp))
            out.append(c)
        return out


# 2. SEARCHLIGHT — a beam sweeps edge to edge across the yard, changing colour at each end
class Searchlight(_Show):
    LENGTH = 4 / 0.32                    # four there-and-back sweeps

    def __init__(self, pts, colors, seed=None):
        super().__init__(pts, colors, PALETTES["Ice & Fire"], seed)

    def frame(self, t):
        ph = t * 0.32
        tri = (ph % 1.0) * 2
        tri = tri if tri <= 1 else 2 - tri
        p = -0.15 + 1.3 * tri
        k = int(ph * 2)
        col = self.pal[k % len(self.pal)]
        nxt = self.pal[(k + 1) % len(self.pal)]
        out = []
        for (x, y) in self.pts:
            amp = math.exp(-((x - p) / 0.11) ** 2)
            out.append(add(scale(nxt, 0.06), scale(col, amp)))
        return out


# 3. LAVA LAMP — slow molten blobs drifting through the layout, smooth blends
class LavaLamp(_Show):
    LENGTH = 30.0                        # slow and ambient: give it time to drift

    def __init__(self, pts, colors, seed=None):
        super().__init__(pts, colors, PALETTES["Lava Lamp"], seed)

    def frame(self, t):
        out = []
        for (x, y) in self.pts:
            v = (math.sin(x * 5 + t * 0.9) + math.sin(y * 6 - t * 0.7)
                 + math.sin((x + y) * 4 + t * 0.5) + math.sin(math.hypot(x - .5, y - .5) * 9 - t)) / 4
            c = pal_at(self.pal, v * 0.9 + t * 0.03)
            out.append(scale(c, 0.6 + 0.4 * (v + 1) / 2))
        return out


# 4. DNA — two colour strands travel in opposite directions and flash white where they cross
class DNA(_Show):
    LENGTH = 8 / 0.55                    # eight crossings

    def __init__(self, pts, colors, seed=None):
        super().__init__(pts, colors, [[0, 200, 255], [255, 0, 160]], seed)

    def frame(self, t):
        a_col, b_col = self.pal[0], self.pal[1]
        out = []
        for u in self.u:
            a = (0.5 + 0.5 * math.cos(2 * math.pi * (2.5 * u - t * 0.55))) ** 3
            b = (0.5 + 0.5 * math.cos(2 * math.pi * (2.5 * u + t * 0.55))) ** 3
            c = add(scale(a_col, a), scale(b_col, b))
            out.append(add(c, scale(WHITE, (a * b) ** 2 * 0.8)))
        return out


# 5. BOUNCE — a ball of light drops down the chain with real gravity and bounces until it settles
class Bounce(_Show):
    BALLS = 3

    @classmethod
    def length(cls, n):
        """Three balls, each dropped and bounced until it settles (same physics as frame())."""
        y = v = 0.0
        t, dt, settled = 0.0, 0.01, 0
        while settled < cls.BALLS and t < 120:
            v += 2.4 * dt
            y += v * dt
            if y >= 1.0:
                y, v = 1.0, -v * 0.74
                if abs(v) < 0.35:
                    y = v = 0.0
                    settled += 1
            t += dt
        return t + 0.3

    def __init__(self, pts, colors, seed=None):
        super().__init__(pts, colors, PALETTES["Tropical"], seed)
        self.y, self.v, self.k, self.last, self.hit = 0.0, 0.0, 0, None, -9.0
        self.glow = [BLACK] * self.n

    def frame(self, t):
        dt = 0.0 if self.last is None else min(0.1, t - self.last)
        self.last = t
        self.v += 2.4 * dt
        self.y += self.v * dt
        if self.y >= 1.0:
            self.y, self.v, self.hit = 1.0, -self.v * 0.74, t
            if abs(self.v) < 0.35:          # settled: next ball, next colour
                self.y, self.v = 0.0, 0.0
                self.k += 1
        col = self.pal[self.k % len(self.pal)]
        width = max(1.2, self.n / 10)
        out = []
        for i, u in enumerate(self.u):
            amp = math.exp(-(((u - self.y) * (self.n - 1)) / width) ** 2)
            g = add(scale(self.glow[i], 0.72), scale(col, amp))   # fading trail
            self.glow[i] = [min(255, v) for v in g]
            c = list(self.glow[i])
            if i == self.n - 1:                                 # the floor flashes on impact
                c = add(c, scale(WHITE, math.exp(-(t - self.hit) / 0.12)))
            out.append(c)
        return out


# 6. SYNTHWAVE — scrolling neon gradient that pumps on a 118 BPM beat, with a laser every bar
class Synthwave(_Show):
    LENGTH = 32 * 60 / 118               # eight bars of four beats

    def __init__(self, pts, colors, seed=None):
        super().__init__(pts, colors, PALETTES["Synthwave"], seed)

    def frame(self, t):
        beats = t * 118 / 60
        pump = 0.3 + 0.7 * math.exp(-(beats % 1.0) * 4)
        lx = (beats / 4 % 1.0) * 1.5 - 0.25
        out = []
        for i, (x, y) in enumerate(self.pts):
            c = scale(pal_at(self.pal, self.u[i] * 0.8 + t * 0.07), pump)
            out.append(add(c, scale(WHITE, math.exp(-((x - lx) / 0.05) ** 2) * 0.9)))
        return out


# 7. GALAXY — a slow nebula drifts behind twinkling stars and the odd shooting star
class Galaxy(_Show):
    LENGTH = 30.0

    def __init__(self, pts, colors, seed=None):
        super().__init__(pts, colors, PALETTES["Galaxy"], seed)
        self.stars, self.last, self.shoot = {}, None, None

    def frame(self, t):
        dt = 0.0 if self.last is None else min(0.2, t - self.last)
        self.last = t
        if self.n and self.rnd.random() < 1.2 * dt * max(1, self.n / 6):
            self.stars[self.rnd.randrange(self.n)] = t
        if self.shoot is None and self.rnd.random() < dt / 6:
            self.shoot = t
        out = []
        for i, (x, y) in enumerate(self.pts):
            c = scale(pal_at(self.pal, x * 0.7 + y * 0.5 + t * 0.05 + 0.15 * math.sin(t * 0.3 + x * 4)), 0.5)
            if i in self.stars:
                age = t - self.stars[i]
                c = add(c, scale(WHITE, min(1.0, age / 0.08) * math.exp(-age / 0.35)))
                if age > 2:
                    del self.stars[i]
            if self.shoot is not None:
                head = (t - self.shoot) * 1.8
                d = head - self.u[i]
                if 0 <= d < 0.3:
                    c = add(c, scale(mix(WHITE, [80, 200, 255], d / 0.3), 1 - d / 0.3))
            out.append(c)
        if self.shoot is not None and (t - self.shoot) * 1.8 > 1.4:
            self.shoot = None
        return out


# 8. STACKER — colour blocks drop down the chain and pile up; when full it flashes and clears
class Stacker(_Show):
    @classmethod
    def length(cls, n):
        """Every block falls to its slot, the full stack celebrates and clears."""
        speed = max(8.0, n * 0.9)
        return sum((n - 1 - k) / speed for k in range(n)) + 1.6 + 0.3

    def __init__(self, pts, colors, seed=None):
        super().__init__(pts, colors, PALETTES["Cotton Candy"] + PALETTES["Cyberpunk"], seed)
        self.stack, self.drop_t, self.clear_t, self.land_t = [], 0.0, None, -9.0

    def frame(self, t):
        n = self.n
        out = [list(BLACK) for _ in range(n)]
        if self.clear_t is not None:                     # celebrate a full stack, then empty it
            e = t - self.clear_t
            if e < 0.9:
                on = int(e / 0.15) % 2 == 0
                return [WHITE[:] if on else list(BLACK) for _ in range(n)]
            if e < 1.6:
                k = 1 - (e - 0.9) / 0.7
                return [scale(c, k) for c in self.stack[::-1]] + [BLACK[:]] * (n - len(self.stack))
            self.stack, self.clear_t, self.drop_t = [], None, t
            return out
        top = n - 1 - len(self.stack)                  # first free slot from the far end
        col = self.pal[len(self.stack) % len(self.pal)]
        pos = (t - self.drop_t) * max(8.0, n * 0.9)
        if pos >= top:
            self.stack.append(col)
            self.drop_t, self.land_t = t, t
            if len(self.stack) >= n:
                self.clear_t = t
            pos = None
        for j, c in enumerate(self.stack):
            out[n - 1 - j] = list(c)
        if self.stack and t - self.land_t < 0.15:      # landing flash
            out[n - len(self.stack)] = WHITE[:]
        if pos is not None and 0 <= int(pos) < n:
            out[int(pos)] = list(col)
        return out


# 9. GLITCH — a cool gradient that keeps getting hit by RGB-split glitches, dropouts and shifts
class Glitch(_Show):
    LENGTH = 15.0

    def __init__(self, pts, colors, seed=None):
        super().__init__(pts, colors, [[0, 220, 255], [180, 0, 255], [255, 0, 120]], seed)
        self.ev, self.next_t = None, 0.8

    def frame(self, t):
        if self.ev is None and t >= self.next_t:
            kind = self.rnd.choice(["rgb", "rgb", "shift", "dropout"])
            s = self.rnd.randrange(max(self.n, 1))
            self.ev = (kind, t, self.rnd.uniform(0.15, 0.5), s, self.rnd.randint(2, 4), self.rnd.random())
        out = [scale(pal_at(self.pal, u * 0.6 + t * 0.05), 0.75) for u in self.u]
        if self.ev:
            kind, t0, dur, s, ln, seed = self.ev
            if t - t0 > dur:
                self.ev, self.next_t = None, t + self.rnd.uniform(0.5, 2.0)
            else:
                f = int(t * 25)
                if kind == "rgb":
                    for i in range(s, min(self.n, s + ln)):
                        out[i] = [[255, 0, 0], [0, 255, 0], [0, 0, 255], WHITE][(f + i) % 4][:]
                elif kind == "shift":
                    out = [scale(pal_at(self.pal, u * 0.6 + t * 0.05 + 0.5), 1.0) for u in self.u]
                    out[(f * 7 + s) % self.n] = WHITE[:]
                else:
                    out = [BLACK[:] if (i * 31 + f + int(seed * 97)) % 3 == 0 else c for i, c in enumerate(out)]
        return out


# 10. THE DROP — builds up faster and faster, a beat of silence, then the drop hits on 128 BPM
class Drop(_Show):
    CYCLE = 14.0
    LENGTH = CYCLE                       # one build-up, silence and drop

    def __init__(self, pts, colors, seed=None):
        super().__init__(pts, colors, PALETTES["Neon"], seed)

    def frame(self, t):
        n, pal = self.n, self.pal
        tc = t % self.CYCLE
        cyc = int(t // self.CYCLE)
        if tc < 5.4:                                   # build-up: a riser chase that keeps speeding up
            p = tc / 6.0
            head = (2 * tc + 22 * tc ** 3 / 108) % max(n, 1)
            col = mix(pal[cyc % len(pal)], WHITE, p)
            return [add(scale(col, 0.05 + 0.25 * p),
                        scale(col, max(0.0, 1 - min(abs(i - head), n - abs(i - head)) * 0.5)))
                    for i in range(n)]
        if tc < 6.0:                                   # snare roll: white strobe
            on = int(tc * 25) % 2 == 0
            return [WHITE[:] if on else BLACK[:] for _ in range(n)]
        if tc < 6.5:                                   # the silence before the drop
            return [BLACK[:] for _ in range(n)]
        d = tc - 6.5                                   # DROP
        beats = d * 128 / 60
        b = int(beats)
        pump = math.exp(-(beats % 1.0) * 3.5)
        flash = math.exp(-d / 0.25)
        out = []
        for i in range(n):
            c = pal[(b + (i % 2) + cyc) % len(pal)]
            out.append(add(scale(c, 0.25 + 0.75 * pump), scale(WHITE, flash)))
        return out


# ===================== premium Christmas shows =====================
XMAS = [[255, 0, 0], [0, 220, 40], [255, 190, 0], [255, 255, 255], [0, 60, 255], [255, 0, 200], [255, 120, 0], [140, 0, 255]]
GOLD = [255, 180, 30]
WARM_WHITE = [255, 225, 170]
NIGHT = [0, 0, 22]


def _hash01(*k):
    h = math.sin(sum(v * (12.9898 + 7.233 * i) for i, v in enumerate(k))) * 43758.5453
    return h - math.floor(h)


# 11. SLEIGH RIDE — a bright sleigh arcs across the yard trailing glittering magic dust
class SleighRide(_Show):
    PASS = 4.2
    LENGTH = 3 * PASS + 1.0

    def __init__(self, pts, colors, seed=None):
        super().__init__(pts, colors, XMAS, seed)

    def frame(self, t):
        k = int(t // self.PASS)
        p = (t % self.PASS) / self.PASS * 1.4 - 0.2       # head x, from off-screen to off-screen
        d_ = 1 if k % 2 == 0 else -1                      # alternate direction each pass
        hx = p if d_ == 1 else 1 - p
        hy = 0.75 - 0.6 * math.sin(math.pi * max(0.0, min(1.0, p)))  # arc up and over
        out = []
        for i, (x, y) in enumerate(self.pts):
            c = list(NIGHT)
            d = math.hypot(x - hx, (y - hy) * 0.8)
            c = add(c, scale(mix(GOLD, WARM_WHITE, 0.5), math.exp(-(d / 0.11) ** 2) * 1.3))
            lag = (hx - x) * d_                            # how far behind the sleigh this bulb is
            if 0 < lag < 0.55 and abs(y - hy) < 0.45:
                fade = 1 - lag / 0.55
                tw = _hash01(i, int(t * 14)) ** 2
                c = add(c, scale(self.pal[(i + k) % len(self.pal)], fade * (0.35 + 0.9 * tw)))
            out.append(c)
        return out


# 12. CANDY SWIRL — red, white and green stripes spiral around the middle of the yard
class CandySwirl(_Show):
    LENGTH = 16.0

    def __init__(self, pts, colors, seed=None):
        super().__init__(pts, colors, [[255, 0, 0], [255, 255, 255], [0, 210, 40], [255, 255, 255]], seed)
        xs = [p[0] for p in self.true] or [0]
        ys = [p[1] for p in self.true] or [0]
        self.c = (sum(xs) / len(xs), sum(ys) / len(ys))

    def frame(self, t):
        cx, cy = self.c
        m = len(self.pal)
        out = []
        for (x, y) in self.true:
            a = math.atan2(y - cy, x - cx) / (2 * math.pi)
            r = math.hypot(x - cx, y - cy)
            ph = (a * 2 + r * 2.2 - t * 0.35) * m
            i = int(math.floor(ph))
            f = ph - i
            edge = max(0.0, min(1.0, (f - 0.82) / 0.18))  # crisp stripes with a soft edge
            out.append(mix(self.pal[i % m], self.pal[(i + 1) % m], edge))
        return out


# 13. SNOW GLOBE — shake it: a white blizzard, then the snow settles bottom-up into a warm scene
class SnowGlobe(_Show):
    CYCLE = 11.0
    LENGTH = 2 * CYCLE

    def __init__(self, pts, colors, seed=None):
        super().__init__(pts, colors, [[255, 0, 0], [0, 200, 40], [255, 170, 40], [255, 225, 170], [0, 80, 255]], seed)

    def frame(self, t):
        tc = t % self.CYCLE
        cyc = int(t // self.CYCLE)
        out = []
        for i, (x, y) in enumerate(self.pts):
            scene = scale(self.pal[(i + cyc) % len(self.pal)], 0.9)
            if tc < 2.2:                                   # the shake: blizzard of white and ice blue
                fl = _hash01(i, int(t * 20))
                c = scale(mix([120, 200, 255], WHITE, fl), 0.25 + 0.75 * (fl > 0.45))
            else:
                s = (tc - 2.2) / (self.CYCLE - 2.6)        # 0..1 as the snow settles
                level = 1 - s * 1.15                       # rises from the bottom (y=1) up
                settled = max(0.0, min(1.0, (y - level) / 0.15))
                c = mix(scale([150, 200, 255], 0.12), scene, settled)
                rate = 0.12 * (1 - s) + 0.015              # fewer flakes as it calms down
                if _hash01(i * 3.1, int(t * 6)) < rate:
                    c = add(c, scale(WHITE, 0.9))
            out.append(c)
        return out


# 14. FAIRY LIGHTS — every bulb breathes on its own slow rhythm and drifts between Christmas colours
class FairyLights(_Show):
    LENGTH = 24.0

    def __init__(self, pts, colors, seed=None):
        super().__init__(pts, colors, XMAS, seed)
        self.per = [self.rnd.uniform(2.2, 5.0) for _ in range(self.n)]
        self.ph = [self.rnd.uniform(0, 6.3) for _ in range(self.n)]
        self.col = [self.rnd.uniform(0, 1) for _ in range(self.n)]

    def frame(self, t):
        out = []
        for i in range(self.n):
            b = 0.5 + 0.5 * math.sin(2 * math.pi * t / self.per[i] + self.ph[i])
            c = pal_at(self.pal, self.col[i] + t * 0.012)
            out.append(scale(c, 0.12 + 0.88 * b ** 1.6))
        return out


# 15. STAR OF BETHLEHEM — the highest bulb becomes a blazing star; golden rays pulse down the yard
class StarOfBethlehem(_Show):
    LENGTH = 6 * 2.0 + 2.0

    def __init__(self, pts, colors, seed=None):
        super().__init__(pts, colors, [[255, 0, 0], [0, 200, 40], [140, 0, 255], [0, 60, 255]], seed)
        self.star = min(range(self.n), key=lambda i: self.raw[i][1]) if self.n else 0

    def frame(self, t):
        sx, sy = self.true[self.star] if self.n else (0, 0)
        out = []
        for i, (x, y) in enumerate(self.true):
            if i == self.star:
                tw = 0.8 + 0.2 * math.sin(t * 9) * math.sin(t * 3.7)
                out.append(scale(mix(GOLD, WHITE, 0.55), tw))
                continue
            d = math.hypot(x - sx, y - sy)
            c = scale(self.pal[i % len(self.pal)], 0.18)
            for k in range(3):                             # three rays in flight at once
                r = ((t - k * 0.66) % 2.0) * 0.85
                c = add(c, scale(GOLD, math.exp(-((d - r) / 0.07) ** 2) * max(0.0, 1 - r / 1.7)))
            out.append(c)
        return out


# 16. JINGLE BELLS — the chorus rhythm rings out across the yard, band by band, bells shimmering
class JingleBells(_Show):
    # "Jin-gle bells, jin-gle bells, jin-gle all the way, oh what fun it is to ride in a one-horse o-pen sleigh, hey!"
    RHYTHM = [1, 1, 2, 1, 1, 2, 1, 1, 1.5, 0.5, 4,
              1, 1, 1.5, 0.5, 1, 1, 1, 0.5, 0.5, 1, 1, 1, 1, 2, 2]
    BPM = 150

    @classmethod
    def length(cls, n):
        return sum(cls.RHYTHM) * 60 / cls.BPM + 1.0

    def __init__(self, pts, colors, seed=None):
        super().__init__(pts, colors, XMAS, seed)
        self.onsets, acc = [], 0.0
        for d in self.RHYTHM:
            self.onsets.append(acc)
            acc += d
        self.total = acc

    def frame(self, t):
        beats = t * self.BPM / 60
        if beats >= self.total:
            return [scale(WARM_WHITE, 0.15)] * self.n
        k = max(i for i, o in enumerate(self.onsets) if o <= beats)
        since = beats - self.onsets[k]
        hold = self.RHYTHM[k]
        bands = 4
        out = []
        for i, (x, y) in enumerate(self.pts):
            band = min(bands - 1, int(x * bands))
            c = scale(WARM_WHITE, 0.06)
            if hold >= 4 or k == len(self.RHYTHM) - 1:   # long notes and the final "hey!": everything rings
                ring = math.exp(-since * 0.9)
                c = add(c, scale(self.pal[(i + k) % len(self.pal)], 0.3 + 0.7 * ring))
                c = add(c, scale(WHITE, ring * 0.5 * _hash01(i, int(t * 16))))
            elif band == k % bands:                          # each note rings one band of the yard
                ring = math.exp(-since * 2.2)
                shimmer = 0.75 + 0.25 * math.sin(t * 60 + i)
                c = add(c, scale(self.pal[k % len(self.pal)], ring * shimmer))
                c = add(c, scale(GOLD, ring * 0.35))
            out.append(c)
        return out


# ===================== music =====================
# 17. MUSIC SYNC — reacts live to whatever the PC is playing (see music.py):
#   every beat fires a colour ripple across the yard, the bass drives the glow, treble sparkles,
#   and when the music goes big (a drop or chorus) the whole yard pumps in alternating colours.
class MusicSync(_Show):
    MUSIC = True          # the runner passes live audio to frame()
    LENGTH = 30.0

    def __init__(self, pts, colors, seed=None):
        super().__init__(pts, colors, XMAS, seed)
        self.seen_beats, self.k, self.ripples = 0, 0, []
        self.bass_s, self.last_t = 0.0, None

    def frame(self, t, audio=None):
        a = audio or {}
        dt = 0.0 if self.last_t is None else max(0.0, t - self.last_t)
        self.last_t = t
        bass = float(a.get("bass", 0.0))
        # fast attack, slower release so the glow "thumps"
        self.bass_s = bass if bass > self.bass_s else self.bass_s * (0.86 ** max(1.0, dt / 0.04))
        beats = int(a.get("beats", 0))
        if beats > self.seen_beats:
            self.seen_beats = beats
            self.k += 1
            o = self.true[self.rnd.randrange(self.n)] if self.n else (0, 0)
            self.ripples.append((o, t, self.pal[self.k % len(self.pal)]))
        self.ripples = [r for r in self.ripples if t - r[1] < 1.6]
        m = len(self.pal)
        if a.get("silent", True) and not self.ripples:
            # music paused: a calm warm breath instead of going dark
            b = 0.12 + 0.08 * math.sin(t * 1.6)
            return [scale(WARM_WHITE, b) for _ in range(self.n)]
        intense = bool(a.get("intense"))
        treble = float(a.get("treble", 0.0))
        since_beat = (t - self.ripples[-1][1]) if self.ripples else 9.0
        flash = math.exp(-since_beat / 0.12)
        out = []
        for i, (x, y) in enumerate(self.true):
            px, py = self.pts[i]
            if intense:                                       # the drop: alternate colours swap every beat
                col = self.pal[(self.k + (i % 2)) % m]
                c = scale(col, 0.35 + 0.65 * max(self.bass_s, flash))
                c = add(c, scale(WHITE, flash * 0.35))
            else:
                base = pal_at(self.pal, px * 0.5 + py * 0.3 + self.k * 0.11)
                c = scale(base, 0.08 + 0.45 * self.bass_s)
                for (ox, oy), born, col in self.ripples:
                    r = (t - born) * 1.3
                    d = math.hypot(x - ox, y - oy)
                    c = add(c, scale(col, math.exp(-((d - r) / 0.12) ** 2) * max(0.0, 1 - r / 2.0)))
            if treble > 0.25 and _hash01(i, int(t * 18)) < treble * 0.18:
                c = add(c, scale(WHITE, 0.6))
            out.append(c)
        return out


# 18. SEQUENCE — a song choreographed note by note (made by scripts/sequence_song.py):
#   every note lights ONE bulb at its pitch (low notes left, high notes right), so fast runs race
#   across the house; drum hits flash the whole house; each section of the song has its own colours.
SECTION_PALETTES = [
    [[255, 0, 0], [0, 255, 40], [255, 255, 255]],                     # candy cane + holly
    [[0, 90, 255], [0, 230, 255], [220, 240, 255]],                   # ice
    [[255, 0, 0], [255, 160, 0], [255, 230, 120]],                    # fire
    [[140, 0, 255], [255, 0, 200], [255, 200, 0]],                    # royal purple + gold
    [[0, 255, 40], [255, 255, 255], [255, 0, 0]],                     # holly first
]
FINALE = [[255, 0, 0], [255, 140, 0], [255, 255, 0], [0, 255, 40], [0, 200, 255], [0, 60, 255], [180, 0, 255]]


# what a Studio effect block can do over a stretch of the song
BLOCK_KINDS = ("notes", "chase", "chase_back", "bounce", "solid", "rainbow", "pulse", "sparkle", "blackout")


class SequenceShow:
    def __init__(self, pts, seq):
        self.n = len(pts)
        # bulbs from left to right on the layout: a note's pitch picks one of them
        self.by_x = sorted(range(self.n), key=lambda i: (pts[i][0], pts[i][1])) if self.n else []
        self._rank = [0] * self.n
        for r, i in enumerate(self.by_x):
            self._rank[i] = r
        self.sections = seq.get("sections") or [{"t": 0, "end": seq.get("duration", 0), "level": 0.6}]
        self.duration = float(seq.get("duration", 0))
        loud = [s["level"] for s in self.sections]
        self.loudest = max(loud) if loud else 1.0
        # notes: each bulb stays fully on until the next note starts (a crisp chase), then cuts
        notes = sorted(seq.get("notes", []), key=lambda e: e["t"])
        self.notes = []
        for j, e in enumerate(notes):
            nxt = notes[j + 1]["t"] if j + 1 < len(notes) else e["t"] + 0.5
            hold = 0.5 if self._section(e["t"])[1]["level"] < 0.45 else 0.25
            bulb = self.by_x[min(self.n - 1, int(round(e["pos"] * (self.n - 1))))] if self.n else 0
            self.notes.append({"t": e["t"], "end": min(nxt, e["t"] + hold), "bulb": bulb, "k": j})
        # BANGS: the whole band slamming at once -> the whole house, full white, full brightness
        bangs = seq.get("bangs")
        if bangs is None:   # sequences made before bangs existed: use the very strongest hits
            bangs = [h for h in seq.get("hits", []) if h.get("v", 0) >= 1.0]
        self.bangs = sorted(bangs, key=lambda e: e["t"])
        # effect blocks from the Studio: a stretch of the song does something other than notes
        self.blocks = sorted([b for b in seq.get("blocks", []) if b.get("kind") in BLOCK_KINDS],
                             key=lambda b: b["t"])
        self.beat = 60.0 / seq["bpm"] if seq.get("bpm") else 0.5
        self.pulses = [h["t"] for h in sorted(seq.get("hits", []), key=lambda e: e["t"]) if h.get("v", 0) >= 0.6]
        self.ni = self.bi = 0          # first event that can still be visible

    BANG_WHITE = 0.10   # seconds of full white, every bulb
    BANG_FADE = 0.11    # then it sinks into the section colour, quickly, so the chase shows again

    def _section(self, t):
        k = 0
        for i, s in enumerate(self.sections):
            if s["t"] <= t:
                k = i
        return k, self.sections[k]

    def _block(self, t):
        hit = None
        for b in self.blocks:
            if b["t"] > t:
                break
            if t < b["end"]:
                hit = b
        return hit

    def _block_frame(self, b, t, pal):
        """What an effect block draws (instead of the notes)."""
        n, kind, age = self.n, b["kind"], t - b["t"]
        out = [[0.0, 0.0, 0.0] for _ in range(n)]
        if kind == "solid":
            return [list(pal[0]) for _ in range(n)]
        if kind == "rainbow":
            return [hsv(r / max(1, n) + t * 0.3) for r in self._rank]
        if kind in ("chase", "chase_back", "bounce"):
            step = int(age / (self.beat / 2))                    # one bulb every half beat
            if kind == "bounce" and n > 1:
                p = step % (2 * n - 2)
                pos = p if p < n else 2 * n - 2 - p
            else:
                pos = step % n
                if kind == "chase_back":
                    pos = n - 1 - pos
            frac = (age / (self.beat / 2)) - step
            col = pal[(step // max(1, n)) % len(pal)]
            out[self.by_x[pos]] = list(col)
            prev = self.by_x[(pos - 1) % n] if kind == "chase" else self.by_x[(pos + 1) % n]
            if prev != self.by_x[pos]:
                out[prev] = scale(col, max(0.0, 0.5 - frac))      # short tail
            return out
        if kind == "pulse":                                       # the whole house on every drum hit
            last = [p for p in self.pulses if p <= t and t - p < 0.6]
            if last:
                a = math.exp(-(t - last[-1]) / 0.15)
                col = pal[len(last) % len(pal)]
                return [scale(col, a) for _ in range(n)]
            return out
        if kind == "sparkle":                                     # each note lights a random bulb
            for e in self.notes:
                if e["t"] > t:
                    break
                if t - e["t"] < 0.35:
                    a = 1.0 if t < e["end"] else math.exp(-(t - e["end"]) / 0.05)
                    bulb = int(_hash01(e["k"], 7) * n) % n
                    col = pal[e["k"] % len(pal)]
                    out[bulb] = [max(out[bulb][c], col[c] * a) for c in range(3)]
            return out
        return out                                                # blackout

    def frame(self, t):
        out = [[0.0, 0.0, 0.0] for _ in range(self.n)]
        if self.n == 0 or t < 0 or t > self.duration:
            return [BLACK[:] for _ in range(self.n)]
        k, sec = self._section(t)
        level = sec["level"]
        finale = level >= 0.95 * self.loudest and k >= len(self.sections) // 2
        quiet = level < 0.45
        if sec.get("palette"):                                    # colours picked in the Studio
            pal = sec["palette"]
        else:
            pal = FINALE if finale else SECTION_PALETTES[k % len(SECTION_PALETTES)]
        block = self._block(t)
        if block is not None and block["kind"] != "notes":
            out = self._block_frame(block, t, pal)
            if block["kind"] == "blackout":
                return out
            return self._bangs(out, t, pal)
        # quiet parts: a soft glow so the house never goes fully dark between notes
        if quiet:
            glow = scale(pal[0], 0.10 + 0.04 * math.sin(t * 2.0))
            out = [glow[:] for _ in range(self.n)]
        # notes: the bulb at the note's pitch, FULL colour until the next note, then a hard cut
        while self.ni < len(self.notes) and self.notes[self.ni]["end"] < t - 0.3:
            self.ni += 1
        if self.ni and self.notes[self.ni - 1]["t"] > t:         # jumped back (restart): rescan
            self.ni = 0
        j = self.ni
        while j < len(self.notes) and self.notes[j]["t"] <= t:
            e = self.notes[j]
            a = 1.0 if t < e["end"] else math.exp(-(t - e["end"]) / 0.04)
            if a > 0.02:
                col = pal[e["k"] % len(pal)]
                b = e["bulb"]
                out[b] = [max(out[b][c], col[c] * a) for c in range(3)]
            j += 1
        return self._bangs(out, t, pal)

    def _bangs(self, out, t, pal):
        # bangs: EVERY bulb full white at full brightness, then sink into the section colour
        while self.bi < len(self.bangs) and self.bangs[self.bi]["t"] < t - 1.0:
            self.bi += 1
        if self.bi and self.bangs[self.bi - 1]["t"] > t:
            self.bi = 0
        j = self.bi
        while j < len(self.bangs) and self.bangs[j]["t"] <= t:
            age = t - self.bangs[j]["t"]
            if age < self.BANG_WHITE:
                c = WHITE
            else:
                fade = math.exp(-(age - self.BANG_WHITE) / self.BANG_FADE)
                c = scale(mix(pal[j % len(pal)], WHITE, fade * 0.5), fade)
            for i in range(self.n):
                out[i] = [max(out[i][ch], c[ch]) for ch in range(3)]
            j += 1
        return out


SHOWS = {
    "musicsync": MusicSync,
    "sleighride": SleighRide,
    "candyswirl": CandySwirl,
    "snowglobe": SnowGlobe,
    "fairylights": FairyLights,
    "starofbethlehem": StarOfBethlehem,
    "jinglebells": JingleBells,
    "ripple": Ripple,
    "searchlight": Searchlight,
    "lavalamp": LavaLamp,
    "dna": DNA,
    "bounce": Bounce,
    "synthwave": Synthwave,
    "galaxy": Galaxy,
    "stacker": Stacker,
    "glitch": Glitch,
    "drop": Drop,
}
