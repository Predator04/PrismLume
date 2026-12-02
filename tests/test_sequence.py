"""Song shows choreographed note by note: one bulb per note, house flashes on hits."""
import json
import os
import time

import shows

SEQ = {"version": 1, "title": "Test Song", "duration": 10.0, "bpm": 120.0,
       "notes": [{"t": 1.0, "midi": 60, "pos": 0.0, "v": 1.0},
                 {"t": 1.5, "midi": 72, "pos": 1.0, "v": 1.0}],
       "hits": [{"t": 3.0, "v": 1.0}],
       "sections": [{"t": 0.0, "end": 10.0, "level": 0.8}]}
PTS = [(i / 9, 0.5) for i in range(10)]


def lit(frame):
    return [i for i, c in enumerate(frame) if max(c) > 60]


def test_a_note_lights_one_bulb_at_its_pitch():
    s = shows.SequenceShow(PTS, SEQ)
    assert lit(s.frame(1.02)) == [0]            # low note: left-most bulb
    assert lit(s.frame(1.52)) == [9]            # high note: right-most (the low one has faded)


def test_a_hit_flashes_the_whole_house_then_fades():
    s = shows.SequenceShow(PTS, SEQ)
    assert len(lit(s.frame(3.01))) == 10
    assert lit(s.frame(3.6)) == []


def test_nothing_before_or_after_the_song():
    s = shows.SequenceShow(PTS, SEQ)
    assert lit(s.frame(-1)) == [] and lit(s.frame(11)) == []


def _write(data_dir, name="test-song", audio=False):
    d = os.path.join(data_dir, "sequences")
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, name + ".json"), "w") as f:
        json.dump(SEQ, f)
    mp3 = os.path.join(d, name + ".mp3")
    if audio:
        with open(mp3, "wb") as f:
            f.write(b"ID3fake")
    elif os.path.exists(mp3):
        os.remove(mp3)


def test_song_shows_are_listed(client, data_dir):
    _write(data_dir, audio=True)
    shows_list = client.get("/api/sequences").get_json()
    s = next(x for x in shows_list if x["name"] == "test-song")
    assert s["title"] == "Test Song" and s["notes"] == 2 and s["audio"] is True
    assert client.get("/api/sequence/test-song/audio").status_code == 200


def test_bad_names_are_refused(client, data_dir):
    _write(data_dir)
    assert client.post("/api/sequence/play", json={"name": "../settings"}).status_code == 404
    assert client.get("/api/sequence/..%2Fsettings/audio").status_code == 404
    assert client.post("/api/sequence/play", json={"name": "test-song", "start_at": time.time() + 600}).status_code == 400


def test_playing_a_song_show_starts_the_lights(client, app_module, data_dir, sent):
    _write(data_dir)
    r = client.post("/api/sequence/play", json={"name": "test-song", "start_at": time.time() - 1.0})
    assert r.status_code == 200 and r.get_json()["title"] == "Test Song"
    deadline = time.time() + 3
    while time.time() < deadline and not any(cmd == "colorwc" for _, cmd, _ in sent):
        time.sleep(0.05)
    assert app_module._effect_name == "sequence"
    assert any(cmd == "colorwc" for _, cmd, _ in sent)
    client.post("/api/music/song/stop", json={})
