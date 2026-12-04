"""The server side of the Android companion app: events for notifications, song shows, clock."""
import time

import pytest


# ---- events ----
def test_events_feed_returns_only_new_ones(client, app_module):
    A = app_module
    first = A._event("info", "one")
    A._event("info", "two")
    d = client.get(f"/api/events?since={first['id']}").get_json()
    assert [e["title"] for e in d["events"]] == ["two"] and d["last_id"] == first["id"] + 1
    assert client.get(f"/api/events?since={d['last_id']}").get_json()["events"] == []


def test_same_alert_is_not_repeated(app_module):
    A = app_module
    assert A._event("offline", "Bulb offline", key="offline:x") is not None
    assert A._event("offline", "Bulb offline", key="offline:x") is None


def _sweep(A):
    with pytest.raises(SystemExit):
        A._online_loop()


def _bulb_events(A, before):
    return [e["kind"] for e in A.EVENTS if e["id"] > before and e["kind"] in ("offline", "online")]


@pytest.fixture
def one_sweep(app_module, monkeypatch):
    A = app_module
    A._event_last.clear()
    A._offline_count.clear()
    A._first_miss.clear()
    A._offline_alerted.clear()
    monkeypatch.setattr(A, "_on_bulb_back", lambda ip: None)
    monkeypatch.setattr(A.time, "sleep", lambda s: (_ for _ in ()).throw(SystemExit))
    # these tests are about the 5-minute rule; alerts are on (a show is running), whatever the time
    monkeypatch.setattr(A, "_offline_alerts_on", lambda: True)
    return A


def test_a_real_outage_alerts_once_then_says_back_online(one_sweep, monkeypatch):
    A = one_sweep
    ip = next(iter(A.LAN_MAP.values()))
    monkeypatch.setattr(A, "_probe_ip", lambda x: x != ip)
    before = A._event_seq[0]
    _sweep(A)
    assert _bulb_events(A, before) == []                     # just went quiet: no alert yet
    A._first_miss[ip] = time.time() - A._ALERT_AFTER_S - 1   # silent for 5 minutes
    _sweep(A)
    _sweep(A)
    assert _bulb_events(A, before) == ["offline"]
    monkeypatch.setattr(A, "_probe_ip", lambda x: True)
    _sweep(A)
    assert _bulb_events(A, before) == ["offline", "online"]


def test_a_short_wifi_blip_sends_no_alerts(one_sweep, monkeypatch):
    A = one_sweep
    ip = next(iter(A.LAN_MAP.values()))
    monkeypatch.setattr(A, "_probe_ip", lambda x: x != ip)
    before = A._event_seq[0]
    for _ in range(A._OFFLINE_AFTER + 1):                    # shown offline on the PC for a moment
        _sweep(A)
    A._first_miss[ip] = time.time() - 120                    # ... but only 2 minutes
    _sweep(A)
    monkeypatch.setattr(A, "_probe_ip", lambda x: True)
    _sweep(A)
    assert _bulb_events(A, before) == []


def test_sunset_and_show_end_make_events(app_module, monkeypatch):
    A = app_module
    A.AUTOMATION.update(enabled=True, on_at_sunset=True, off_at_sunrise=True, theme="christmas", off_time="23:00")
    monkeypatch.setattr(A, "_start_party", lambda theme: None)
    monkeypatch.setattr(A, "_ping_works", lambda: True)
    monkeypatch.setattr(A, "_query_status", lambda ips, timeout=1.5: {})
    monkeypatch.setattr(A, "_auto_on", False)
    before = A._event_seq[0]
    monkeypatch.setattr(A, "_is_night", lambda: True)
    A._check_automation()
    monkeypatch.setattr(A, "_is_night", lambda: False)
    A._check_automation()
    kinds = [(e["kind"], e["title"]) for e in A.EVENTS if e["id"] > before]
    assert ("show_start", "🎄 Christmas show started") in kinds
    assert any(k == "show_end" for k, _ in kinds)
    start = next(e for e in A.EVENTS if e["id"] > before and e["kind"] == "show_start")
    assert "11:00 PM" in start["text"]
    A.AUTOMATION.update(enabled=False, off_time="")


def test_rain_and_update_checks(app_module, monkeypatch):
    A = app_module
    A.AUTOMATION.update(enabled=True)
    A._bg.update(weather_at=0.0, update_at=0.0, rain_day=None, update_ver=None)
    A._event_last.clear()
    monkeypatch.setattr(A, "api_weather", lambda: A.jsonify(
        {"alert": {"kind": "rain", "at": time.time() + 3600, "prob": 70}}))
    monkeypatch.setattr(A, "_latest_release", lambda timeout=8: {"tag_name": "v99.0.0"})
    before = A._event_seq[0]
    A._background_checks()
    kinds = {e["kind"] for e in A.EVENTS if e["id"] > before}
    assert {"rain", "update"} <= kinds
    A._background_checks()                       # not again straight away
    assert len([e for e in A.EVENTS if e["id"] > before]) == 2
    A.AUTOMATION.update(enabled=False)


# ---- song shows ----
def test_ping_gives_the_server_clock(client):
    t = client.get("/ping").get_json()["time"]
    assert abs(t - time.time()) < 2


def test_song_show_follows_the_beat_map(client, app_module, monkeypatch):
    A = app_module
    started = []
    monkeypatch.setattr(A, "start_effect", lambda ips, eff, cols, step: started.append(eff))
    now = time.time()
    body = {"title": "Jingle", "duration": 10, "start_at": now + 1, "step": 0.5,
            "beats": [0.5, 1.0, 1.5, 2.0], "energy": [0.2] * 6 + [0.9] * 14}
    r = client.post("/api/music/song", json=body)
    assert r.status_code == 200 and started == ["songsync"] and r.get_json()["beats"] == 4
    assert A._song_snapshot(now + 0.5)["silent"]                    # not started yet
    s = A._song_snapshot(now + 1 + 1.6)                             # 1.6 s in: three beats passed
    assert s["beats"] == 3 and not s["intense"] and s["bass"] > 0
    assert A._song_snapshot(now + 1 + 5)["intense"]                 # the loud part
    assert A._song_snapshot(now + 1 + 11)["ended"]


def test_song_show_rejects_bad_input(client):
    assert client.post("/api/music/song", json={"beats": [], "duration": 5}).status_code == 400
    assert client.post("/api/music/song", json={"beats": ["x"], "duration": 5}).status_code == 400
    far = {"beats": [1.0], "duration": 5, "start_at": time.time() + 3600}
    assert client.post("/api/music/song", json=far).status_code == 400


def test_song_show_actually_runs_and_ends(client, app_module, sent):
    A = app_module
    now = time.time()
    client.post("/api/music/song", json={"duration": 1.2, "start_at": now + 0.1,
                                          "beats": [0.2, 0.5, 0.8], "energy": [0.5, 0.8, 0.6]})
    time.sleep(0.8)
    assert A._effect_name == "songsync" and any(cmd == "colorwc" for _, cmd, _ in sent)
    time.sleep(1.2)
    assert not (A._effect_thread and A._effect_thread.is_alive())   # stopped by itself at the end
