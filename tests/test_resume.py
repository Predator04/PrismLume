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
