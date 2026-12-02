"""Stop, then ▶ Resume brings back the last show."""
import pytest


@pytest.fixture
def quiet_shows(app_module, monkeypatch):
    """Shows that just wait to be stopped, so nothing is sent to bulbs."""
    A = app_module
    started = []
    monkeypatch.setattr(A, "_party_loop", lambda theme: (started.append(("party", theme)), A._party_stop.wait(5)))
    monkeypatch.setattr(A, "_run_effect",
                        lambda ips, effect, colors, step: (started.append(("effect", effect)), A._effect_stop.wait(5)))
    A.LAST_SHOW.clear()
    yield started
    A._party_stop.set()
    A._effect_stop.set()


def _song_show(data_dir):
    import json
    import os
    d = os.path.join(data_dir, "sequences")
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, "test-song.json"), "w") as f:
        json.dump({"title": "Test Song", "duration": 30.0, "notes": [{"t": 1, "midi": 60, "pos": 0, "v": 1}],
                   "sections": [{"t": 0, "end": 30, "level": 0.8}]}, f)


def _wait_for(cond, secs=4):
    import time
    end = time.time() + secs
    while time.time() < end and not cond():
        time.sleep(0.05)
    return cond()


def test_stopping_a_song_brings_back_the_show_from_before(client, app_module, data_dir, quiet_shows):
    import time
    _song_show(data_dir)
    client.post("/api/party/start", json={"theme": "christmas"})
    assert _wait_for(lambda: app_module._anything_playing())
    client.post("/api/sequence/play", json={"name": "test-song", "start_at": time.time()})
    assert _wait_for(lambda: ("effect", "sequence") in quiet_shows)
    client.post("/api/music/song/stop", json={"resume": True})          # the song player's Stop
    assert _wait_for(lambda: quiet_shows.count(("party", "christmas")) == 2)


def test_the_main_stop_button_stops_everything(client, app_module, data_dir, quiet_shows):
    import time
    _song_show(data_dir)
    client.post("/api/party/start", json={"theme": "christmas"})
    assert _wait_for(lambda: app_module._anything_playing())
    client.post("/api/sequence/play", json={"name": "test-song", "start_at": time.time()})
    assert _wait_for(lambda: ("effect", "sequence") in quiet_shows)
    client.post("/api/music/song/stop", json={})                          # Lights tab ⏹ Stop
    time.sleep(0.8)
    assert quiet_shows.count(("party", "christmas")) == 1
    assert client.get("/api/party/now").get_json()["resume"] == "🎄 Christmas"   # button still offered


def test_nothing_comes_back_if_nothing_was_playing(client, app_module, data_dir, quiet_shows):
    import time
    _song_show(data_dir)
    client.post("/api/party/start", json={"theme": "christmas"})
    client.post("/api/party/stop", json={})
    client.post("/api/sequence/play", json={"name": "test-song", "start_at": time.time()})
    assert _wait_for(lambda: ("effect", "sequence") in quiet_shows)
    client.post("/api/music/song/stop", json={"resume": True})
    time.sleep(0.8)
    assert quiet_shows.count(("party", "christmas")) == 1


def test_nothing_to_resume_before_any_show(client, quiet_shows):
    assert client.get("/api/party/now").get_json()["resume"] is None
    r = client.post("/api/resume", json={})
    assert r.status_code == 400 and "start a show" in r.get_json()["error"]


def test_stop_then_resume_the_christmas_party(client, quiet_shows):
    client.post("/api/party/start", json={"theme": "christmas"})
    assert client.get("/api/party/now").get_json()["resume"] is None     # still playing: no button
    client.post("/api/party/stop", json={})
    assert client.get("/api/party/now").get_json()["resume"] == "🎄 Christmas"
    r = client.post("/api/resume", json={})
    assert r.status_code == 200 and r.get_json()["show"] == "🎄 Christmas"
    assert quiet_shows.count(("party", "christmas")) == 2
    assert client.get("/api/party/now").get_json()["resume"] is None


def test_stop_then_resume_an_effect_with_its_colours(client, app_module, quiet_shows):
    A = app_module
    ips = list(A.LAN_MAP.values())[:3]
    client.post("/api/effect/start", json={"ips": ips, "effect": "twinkle",
                                           "colors": [[0, 255, 0]], "step_ms": 300})
    client.post("/api/effect/stop", json={})
    assert client.get("/api/party/now").get_json()["resume"] == "✨ twinkle"
    assert client.post("/api/resume", json={}).status_code == 200
    assert quiet_shows.count(("effect", "twinkle")) == 2
    assert A.LAST_SHOW["colors"] == [[0, 255, 0]] and A.LAST_SHOW["step_ms"] == 300
