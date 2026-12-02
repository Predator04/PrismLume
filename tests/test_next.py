import time

import pytest


@pytest.fixture
def sun(app_module, monkeypatch):
    """Sunrise 6:30 AM (390 min), sunset 4:20 PM (980 min); automation on."""
    A = app_module
    monkeypatch.setattr(A, "_get_sun_times", lambda lat, lon: (390, 980))
    A.AUTOMATION.update(enabled=True, on_at_sunset=True, off_at_sunrise=True, theme="christmas")
    monkeypatch.setattr(A, "_manual_override", False)
    A.SCHEDULES.clear()
    yield A
    A.AUTOMATION.update(enabled=False)
    A.SCHEDULES.clear()


def test_daytime_shows_sunset_today_and_sunrise_tomorrow(sun):
    A = sun
    noon = A._at_minute(0, 12 * 60)
    ev = A._next_events(now=noon)
    on = next(e for e in ev if e["kind"] == "on")
    off = next(e for e in ev if e["kind"] == "off")
    assert on["label"] == "Sunset" and on["at"] == A._at_minute(0, 980) and on["detail"] == "christmas"
    assert off["label"] == "Sunrise" and off["at"] == A._at_minute(1, 390)
    assert on["at"] - noon == pytest.approx((980 - 720) * 60, abs=3600)   # ~4h20m (DST-safe)


def test_evening_shows_sunrise_next_and_tomorrows_sunset(sun):
    A = sun
    evening = A._at_minute(0, 20 * 60)
    ev = A._next_events(now=evening)
    assert ev[0]["label"] == "Sunrise" and ev[0]["at"] == A._at_minute(1, 390)
    assert next(e for e in ev if e["kind"] == "on")["at"] == A._at_minute(1, 980)


def test_schedules_and_their_days_are_included(sun):
    A = sun
    noon = A._at_minute(0, 12 * 60)
    tomorrow_wd = time.localtime(A._at_minute(1, 12 * 60)).tm_wday
    A.SCHEDULES.append({"id": "a", "time": "13:00", "enabled": True, "effect": "drop", "name": "Lunch show", "days": None})
    A.SCHEDULES.append({"id": "b", "time": "09:00", "enabled": True, "effect": "chase", "name": "Morning", "days": [tomorrow_wd]})
    A.SCHEDULES.append({"id": "c", "time": "12:30", "enabled": False, "effect": "chase", "name": "Off one", "days": None})
    ev = A._next_events(now=noon)
    names = [e["label"] for e in ev]
    assert names[0] == "Lunch show"
    assert "Morning" in names and "Off one" not in names
    morning = next(e for e in ev if e["label"] == "Morning")
    assert morning["at"] == A._at_minute(1, 9 * 60)


def test_hand_on_timer_shows_as_the_next_off(sun, monkeypatch):
    A = sun
    noon = A._at_minute(0, 12 * 60)
    monkeypatch.setattr(A, "_manual_override", True)
    monkeypatch.setattr(A, "_manual_since", noon - 20 * 60)
    A.SETTINGS["manual_minutes"] = 60
    off = next(e for e in A._next_events(now=noon) if e["kind"] == "off")
    assert off["label"] == "Hand-on timer" and off["at"] == noon + 40 * 60


def test_api_next(client, sun):
    d = client.get("/api/next").get_json()
    assert d["next_on"]["label"] in ("Sunset",) and d["next_off"]["label"] == "Sunrise"
    assert d["next_on"]["at"] > d["now"] and d["next_off"]["at"] > d["now"]


def test_nothing_when_automation_off_and_no_schedules(client, app_module):
    app_module.AUTOMATION.update(enabled=False)
    app_module.SCHEDULES.clear()
    d = client.get("/api/next").get_json()
    assert d["next_on"] is None and d["next_off"] is None
