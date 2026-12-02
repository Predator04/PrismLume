import types

import pytest

SR, SS = 390, 980   # sunrise 6:30 AM, sunset 4:20 PM


@pytest.fixture
def sun(app_module, monkeypatch):
    A = app_module
    monkeypatch.setattr(A, "_get_sun_times", lambda lat, lon: (SR, SS))
    A.AUTOMATION.update(enabled=True, on_at_sunset=True, off_at_sunrise=True, off_time="")
    A.SCHEDULES.clear()
    yield A
    A.AUTOMATION.update(enabled=False, off_time="")


def at_clock(A, monkeypatch, hh, mm):
    """Pretend it's hh:mm today (only the no-argument localtime() call is faked)."""
    import time as _time
    real = _time.localtime
    t = A._at_minute(0, hh * 60 + mm)
    monkeypatch.setattr(A.time, "localtime", lambda *a: real(a[0]) if a else real(t))
    return t


# ---- "Turn off at" ----
@pytest.mark.parametrize("off, clock, on", [
    ("", (17, 0), True), ("", (3, 0), True), ("", (12, 0), False),             # sunrise (all night)
    ("23:00", (22, 59), True), ("23:00", (23, 0), False), ("23:00", (3, 0), False),
    ("01:00", (23, 30), True), ("01:00", (0, 59), True), ("01:00", (1, 0), False),
    ("14:00", (3, 0), True),                                                  # daytime off time: ignored → sunrise
])
def test_show_window_follows_the_off_time(sun, monkeypatch, off, clock, on):
    sun.AUTOMATION["off_time"] = off
    at_clock(sun, monkeypatch, *clock)
    assert sun._is_night() is on


def test_countdown_shows_show_ends_at_the_off_time(sun, monkeypatch):
    A = sun
    A.AUTOMATION["off_time"] = "22:00"
    now = A._at_minute(0, 18 * 60)
    off = next(e for e in A._next_events(now=now) if e["kind"] == "off")
    assert off["label"] == "Show ends" and off["at"] == A._at_minute(0, 22 * 60)


def test_off_time_is_validated_and_saved(client, sun):
    assert client.post("/api/automation", json={"off_time": "23:00"}).status_code == 200
    assert sun.AUTOMATION["off_time"] == "23:00" and sun.AUTOMATION["off_at_sunrise"] is True
    client.post("/api/automation", json={"off_time": "11pm"})
    assert sun.AUTOMATION["off_time"] == ""


def test_lights_turn_off_when_the_show_ends(sun, monkeypatch, sent):
    A = sun
    A.AUTOMATION["off_time"] = "23:00"
    monkeypatch.setattr(A, "_auto_on", True)
    monkeypatch.setattr(A, "_ping_works", lambda: True)
    monkeypatch.setattr(A, "_query_status", lambda ips: {})
    monkeypatch.setattr(A, "_last_enforce", 1.0)
    at_clock(A, monkeypatch, 23, 1)
    A._check_automation()
    assert not A._auto_on
    assert {ip for ip, cmd, d in sent if cmd == "turn" and d == {"value": 0}} == set(A.LAN_MAP.values())


# ---- weather ----
RAW = {"current": {"temperature_2m": 60.7, "weather_code": 51, "wind_speed_10m": 7.4, "is_day": 0},
       "hourly": {"time": [], "precipitation_probability": [], "weather_code": []}}


def test_weather_summary_and_rain_heads_up():
    import app as A
    now = 1_000_000
    raw = dict(RAW, hourly={"time": [now, now + 3600, now + 7200],
                            "precipitation_probability": [10, 55, 80], "weather_code": [3, 61, 63]})
    w = A._weather_summary(raw, "F", show_until=now + 4 * 3600, now=now)
    assert w["temp"] == 61 and w["text"] == "Light drizzle" and w["unit"] == "F"
    assert w["alert"] == {"kind": "rain", "at": now + 3600, "prob": 55, "text": "Light rain"}


def test_no_heads_up_for_rain_after_the_show_ends():
    import app as A
    now = 1_000_000
    raw = dict(RAW, hourly={"time": [now, now + 5 * 3600], "precipitation_probability": [5, 90],
                            "weather_code": [0, 63]})
    assert A._weather_summary(raw, "F", show_until=now + 3 * 3600, now=now)["alert"] is None


def test_snow_and_clear_night_icon():
    import app as A
    now = 1_000_000
    raw = {"current": {"temperature_2m": -2, "weather_code": 0, "is_day": 0},
           "hourly": {"time": [now + 3600], "precipitation_probability": [30], "weather_code": [73]}}
    w = A._weather_summary(raw, "C", show_until=now + 6 * 3600, now=now)
    assert w["icon"] == "🌙" and w["alert"]["kind"] == "snow" and w["wind_unit"] == "km/h"


def test_api_weather_uses_the_cache_and_survives_outages(client, sun, monkeypatch):
    A = sun
    calls = []

    def fake_get(url, **k):
        calls.append(k["params"]["temperature_unit"])
        r = types.SimpleNamespace(raise_for_status=lambda: None, json=lambda: RAW)
        return r
    A._weather_cache.update(at=0.0, key=None, data=None)
    monkeypatch.setattr(A.requests, "get", fake_get)
    assert client.get("/api/weather").get_json()["temp"] == 61
    client.get("/api/weather")
    assert calls == ["fahrenheit"]                        # second call came from the cache

    def boom(url, **k):
        raise A.requests.ConnectionError("offline")
    monkeypatch.setattr(A.requests, "get", boom)
    A._weather_cache["at"] = 0.0                           # expired, and now offline
    assert client.get("/api/weather").status_code == 200   # last known weather is still shown
    A._weather_cache.update(at=0.0, key=None, data=None)
    assert client.get("/api/weather").status_code == 503
