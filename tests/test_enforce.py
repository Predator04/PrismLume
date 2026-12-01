"""Lights that get plugged back in (or are left on) during the day are switched off again,
without fighting someone who turned them on by hand."""
import pytest


@pytest.fixture
def daytime(app_module, monkeypatch):
    A = app_module
    A.AUTOMATION.update(enabled=True, off_at_sunrise=True, on_at_sunset=True)
    monkeypatch.setattr(A, "_is_night", lambda: False)
    monkeypatch.setattr(A, "_manual_override", False)
    monkeypatch.setattr(A, "_last_enforce", 0.0)
    monkeypatch.setattr(A, "_auto_on", False)
    monkeypatch.setattr(A, "_ping_works", lambda: True)
    monkeypatch.setattr(A.threading, "Timer", lambda d, f: type("T", (), {"start": lambda s: None})())
    yield A
    A.AUTOMATION.update(enabled=False)


def offs(sent):
    return [ip for ip, cmd, data in sent if cmd == "turn" and data == {"value": 0}]


def test_bulb_plugged_back_in_during_the_day_is_turned_off(daytime, sent):
    daytime._on_bulb_back("192.0.2.3")
    assert "192.0.2.3" in offs(sent)


def test_online_check_notices_the_bulb_coming_back(daytime, sent, monkeypatch):
    A = daytime
    A.ONLINE.clear()
    A.ONLINE.update({ip: True for ip in A.LAN_MAP.values()})
    A.ONLINE["192.0.2.4"] = False                       # it was unplugged
    monkeypatch.setattr(A, "_probe_ip", lambda ip: True)  # ...and now answers again
    monkeypatch.setattr(A.time, "sleep", lambda s: (_ for _ in ()).throw(SystemExit))
    with pytest.raises(SystemExit):
        A._online_loop()
    assert offs(sent) and set(offs(sent)) == {"192.0.2.4"}


def test_lights_left_on_after_a_restart_are_turned_off_once(daytime, sent):
    daytime._check_automation()
    assert set(offs(sent)) == set(daytime.LAN_MAP.values())
    sent.clear()
    daytime._check_automation()                          # not again every 20 s
    assert not offs(sent)


def test_without_ping_off_is_resent_every_5_minutes(daytime, sent, monkeypatch):
    A = daytime
    monkeypatch.setattr(A, "_ping_works", lambda: False)
    A._check_automation()
    sent.clear()
    A._check_automation()
    assert not offs(sent)
    A._last_enforce -= 301
    A._check_automation()
    assert offs(sent)


def test_switching_on_by_hand_is_respected(daytime, client, sent):
    A = daytime
    client.post("/api/lan/control", json={"ip": "192.0.2.1", "cmd": {"name": "turn", "value": 1}})
    assert A._manual_override
    sent.clear()
    A._on_bulb_back("192.0.2.5")
    A._check_automation()
    assert not offs(sent)


def test_turning_off_by_hand_does_not_count_as_override(daytime, client):
    client.post("/api/lan/control", json={"ip": "192.0.2.1", "cmd": {"name": "turn", "value": 0}})
    assert not daytime._manual_override


def test_running_show_is_never_switched_off_and_returning_bulb_rejoins(daytime, client, sent):
    A = daytime
    assert client.post("/api/effect/start", json={"ips": ["192.0.2.1", "192.0.2.2"], "effect": "wave"}).status_code == 200
    sent.clear()
    A._check_automation()
    A._on_bulb_back("192.0.2.2")
    assert not offs(sent)
    assert ("192.0.2.2", "turn", {"value": 1}) in sent


def test_nothing_is_enforced_when_automation_is_off(app_module, sent, monkeypatch):
    A = app_module
    A.AUTOMATION.update(enabled=False)
    monkeypatch.setattr(A, "_is_night", lambda: False)
    A._on_bulb_back("192.0.2.3")
    A._check_automation()
    assert not offs(sent)
