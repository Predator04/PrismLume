import math

import pytest

import shows

LAYOUTS = {
    "line": [(i / 12, 0.5) for i in range(13)],
    "cluster+far": [(0.03, 0.16), (0.06, 0.22), (0.1, 0.18), (0.13, 0.12), (0.17, 0.2), (0.2, 0.1),
                    (0.24, 0.15), (0.27, 0.19), (0.3, 0.24), (0.35, 0.3), (0.9, 0.62), (0.96, 0.62)],
    "one": [(0.5, 0.5)],
    "two": [(0.1, 0.1), (0.9, 0.9)],
    "same spot": [(0.3, 0.3)] * 5,
}
FRAME_SHOWS = [n for n, c in shows.SHOWS.items() if not getattr(c, "MUSIC", False)]


@pytest.mark.parametrize("name", FRAME_SHOWS)
@pytest.mark.parametrize("layout", list(LAYOUTS))
@pytest.mark.parametrize("colors", [None, [[255, 0, 0]], [[0, 200, 0], [200, 0, 0], [255, 255, 255]]])
def test_show_renders_valid_frames(name, layout, colors):
    pts = LAYOUTS[layout]
    s = shows.SHOWS[name](pts, colors, seed=1)
    t = 0.0
    while t < min(shows.SHOWS[name].length(len(pts)), 30):
        f = s.frame(t)
        assert len(f) == len(pts)
        for c in f:
            c = shows.clamp(c)
            assert len(c) == 3 and all(0 <= v <= 255 for v in c)
        t += 0.07


@pytest.mark.parametrize("name", FRAME_SHOWS)
def test_show_moves_and_lights_up(name):
    pts = LAYOUTS["cluster+far"]
    s = shows.SHOWS[name](pts, None, seed=2)
    frames = [[tuple(shows.clamp(c)) for c in s.frame(k * 0.07)] for k in range(int(12 / 0.07))]
    assert sum(1 for a, b in zip(frames, frames[1:]) if a != b) > len(frames) * 0.5, "show barely moves"
    assert any(max(max(c) for c in f) > 60 for f in frames), "show never lights up"


@pytest.mark.parametrize("name", list(shows.SHOWS))
def test_show_length_is_sensible(name):
    L = shows.SHOWS[name].length(14)
    assert 5 <= L <= 60 and not math.isnan(L)


def test_stacker_finishes_its_story_within_its_length():
    pts = [(i / 13, 0.5) for i in range(14)]
    s = shows.Stacker(pts, None)
    t = 0.0
    while t < shows.Stacker.length(14):
        s.frame(t)
        t += 0.02
    assert s.stack == [], "stack should have filled and cleared"


def test_star_is_the_highest_bulb():
    pts = LAYOUTS["cluster+far"]
    star = shows.StarOfBethlehem(pts, None)
    assert star.star == min(range(len(pts)), key=lambda i: pts[i][1])


def test_music_sync_glows_when_music_pauses():
    s = shows.MusicSync(LAYOUTS["line"], None)
    assert max(max(c) for c in s.frame(0.0, {"silent": True})) > 0
    beat = s.frame(0.1, {"silent": False, "beats": 1, "bass": 0.9, "level": 0.8})
    assert len(beat) == len(LAYOUTS["line"])
