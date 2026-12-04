"""Tray menu: what's playing, and skip tonight's show."""
import time

import pytest


@pytest.fixture
def auto(app_module, monkeypatch, data_dir):
    A = app_module
    monkeypatch.setattr(A, "BASE_DIR", data_dir)
    monkeypatch.setitem(A.AUTOMATION, "enabled", True)
    monkeypatch.setitem(A.AUTOMATION, "on_at_sunset", True)
    monkeypatch.setitem(A.AUTOMATION, "off_at_sunrise", True)
    monkeypatch.setitem(A.AUTOMATION, "theme", "christmas")
    monkeypatch.setattr(A, "_auto_on", False)
    started = []
    monkeypatch.setattr(A, "_start_party", lambda theme: started.append(theme))
    monkeypatch.setattr(A, "_ensure_online_thread", lambda: None)
    monkeypatch.setattr(A, "_enforce_daytime_off", lambda: None)
    monkeypatch.setattr(A, "_daytime_manual_check", lambda: None)
    A._skip["until"] = 0.0
    yield A, started
    A._skip["until"] = 0.0


def test_skipping_keeps_the_sunset_show_off(auto, monkeypatch):
    A, started = auto
    monkeypatch.setattr(A, "_is_night", lambda: False)
    monkeypatch.setattr(A, "_tonight_end", lambda now=None: time.time() + 3600)
    A._set_skip_tonight(True)
    monkeypatch.setattr(A, "_is_night", lambda: True)          # sunset comes
    A._check_automation()
    assert started == []                                        # no show
    assert A._desired_state() == "off"                          # a replugged bulb is switched off too
    assert "skipped" in A._tray_now()


def test_unskipping_at_night_brings_the_show_back(auto, monkeypatch):
    A, started = auto
    monkeypatch.setattr(A, "_is_night", lambda: True)
    monkeypatch.setattr(A, "_tonight_end", lambda now=None: time.time() + 3600)
    monkeypatch.setattr(A, "_show_running", lambda: False)
    A._set_skip_tonight(True)
    A._check_automation()
    assert started == []
    A._set_skip_tonight(False)
    A._check_automation()
    assert started == ["christmas"]


def test_the_skip_ends_by_itself(auto, monkeypatch):
    A, started = auto
    A._skip["until"] = time.time() - 1                          # tonight is over
    monkeypatch.setattr(A, "_is_night", lambda: True)
    A._check_automation()
    assert started == ["christmas"]


def test_skip_survives_a_restart(auto, monkeypatch, data_dir):
    import json, os
    A, started = auto
    monkeypatch.setattr(A, "_tonight_end", lambda now=None: 4102444800.0)
    monkeypatch.setattr(A, "_is_night", lambda: False)
    A._set_skip_tonight(True)
    with open(os.path.join(data_dir, "skip_tonight.json")) as f:
        assert json.load(f)["until"] == 4102444800.0


def test_skip_api(client, auto, monkeypatch):
    A, started = auto
    monkeypatch.setattr(A, "_is_night", lambda: False)
    monkeypatch.setattr(A, "_tonight_end", lambda now=None: time.time() + 3600)
    assert client.post("/api/skip_tonight", json={"skip": "yes"}).status_code == 400
    assert client.post("/api/skip_tonight", json={"skip": True}).get_json()["skip"] is True
    assert client.get("/api/skip_tonight").get_json()["skip"] is True
    client.post("/api/skip_tonight", json={"skip": False})
    assert client.get("/api/skip_tonight").get_json()["skip"] is False


def test_whats_playing_line(app_module, monkeypatch):
    A = app_module
    monkeypatch.setitem(A.PARTY_NOW, "theme", "christmas")
    monkeypatch.setitem(A.PARTY_NOW, "effect", "stacker")
    assert A._tray_now() == "▶ Christmas · stacker"
    monkeypatch.setitem(A.PARTY_NOW, "theme", None)
    monkeypatch.setattr(A, "_effect_thread", None)
    monkeypatch.setitem(A.AUTOMATION, "enabled", False)
    assert A._tray_now() == "💤 Nothing playing"


def test_next_line(app_module, monkeypatch):
    A = app_module
    at = time.time() + 3600
    monkeypatch.setattr(A, "_next_events", lambda now=None: [{"kind": "off", "at": at, "label": "Sunrise", "detail": ""}])
    assert A._tray_next().startswith("🌙 Off ") and "Sunrise" in A._tray_next()
