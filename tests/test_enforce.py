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
    monkeypatch.setattr(A, "_manual_since", 0.0)
    monkeypatch.setattr(A, "_last_status_check", 0.0)
    monkeypatch.setattr(A, "_query_status", lambda ips: {})   # no real UDP in tests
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
    A._offline_count.clear()
    A._offline_count["192.0.2.4"] = 3                    # it was unplugged for three checks (~90 s)
    monkeypatch.setattr(A, "_probe_ip", lambda ip: True)  # ...and now answers again
    monkeypatch.setattr(A.time, "sleep", lambda s: (_ for _ in ()).throw(SystemExit))
    with pytest.raises(SystemExit):
        A._online_loop()
    assert offs(sent) and set(offs(sent)) == {"192.0.2.4"}


def test_a_wifi_blip_is_not_mistaken_for_a_replug(daytime, sent, monkeypatch):
    """One missed ping (the bulb was there all along) must not switch a hand-on light off."""
    A = daytime
    A._offline_count.clear()
    A._offline_count["192.0.2.4"] = 2                    # two missed checks: still just a blip
    monkeypatch.setattr(A, "_probe_ip", lambda ip: True)
    monkeypatch.setattr(A.time, "sleep", lambda s: (_ for _ in ()).throw(SystemExit))
    with pytest.raises(SystemExit):
        A._online_loop()
    assert not offs(sent)
    assert A.ONLINE["192.0.2.4"] is True


def test_one_missed_ping_does_not_show_offline(daytime, monkeypatch):
    A = daytime
    A._offline_count.clear()
    monkeypatch.setattr(A, "_probe_ip", lambda ip: ip != "192.0.2.5")
    monkeypatch.setattr(A.time, "sleep", lambda s: (_ for _ in ()).throw(SystemExit))
    with pytest.raises(SystemExit):
        A._online_loop()
    assert A.ONLINE["192.0.2.5"] is True       # first miss: still shown online
    with pytest.raises(SystemExit):
        A._online_loop()
    assert A.ONLINE["192.0.2.5"] is True       # second miss: still online (slow Wi-Fi happens)
    with pytest.raises(SystemExit):
        A._online_loop()
    assert A.ONLINE["192.0.2.5"] is False      # third miss (~90 s): offline


def test_a_bulb_that_ignores_ping_but_answers_status_is_online(app_module, monkeypatch):
    A = app_module
    monkeypatch.setattr(A, "_ping_works", lambda: True)
    monkeypatch.setattr(A.subprocess if hasattr(A, "subprocess") else __import__("subprocess"), "run",
                        lambda *a, **k: type("R", (), {"returncode": 1})())
    monkeypatch.setattr(A, "_query_status", lambda ips, timeout=1.5: {ips[0]: {"on": True}})
    assert A._probe_ip("192.0.2.9") is True
    monkeypatch.setattr(A, "_query_status", lambda ips, timeout=1.5: {})
    assert A._probe_ip("192.0.2.9") is False


def test_hand_on_lights_go_off_after_the_set_time(daytime, client, sent, monkeypatch):
    A = daytime
    A.SETTINGS["manual_minutes"] = 30
    monkeypatch.setattr(A, "_last_enforce", 1.0)
    monkeypatch.setattr(A, "_query_status", lambda ips: {ip: {"on": True} for ip in ips})
    client.post("/api/lan/control", json={"ip": "192.0.2.1", "cmd": {"name": "turn", "value": 1}})
    assert A._manual_override
    sent.clear()
    A._check_automation()
    assert not offs(sent)                                  # still inside the 30 minutes
    A._manual_since -= 31 * 60
    A._check_automation()
    assert set(offs(sent)) == set(A.LAN_MAP.values())     # time's up: all off
    assert not A._manual_override


def test_until_sunset_setting_leaves_them_on(daytime, client, sent, monkeypatch):
    A = daytime
    A.SETTINGS["manual_minutes"] = 0
    monkeypatch.setattr(A, "_last_enforce", 1.0)
    monkeypatch.setattr(A, "_query_status", lambda ips: {ip: {"on": True} for ip in ips})
    client.post("/api/lan/all", json={"on": True})
    A._manual_since -= 10 * 3600
    sent.clear()
    A._check_automation()
    assert not offs(sent)


def test_light_switched_on_in_the_govee_app_is_noticed_and_timed(daytime, sent, monkeypatch):
    A = daytime
    A.SETTINGS["manual_minutes"] = 60
    monkeypatch.setattr(A, "_last_enforce", 1.0)
    monkeypatch.setattr(A, "_last_status_check", 0.0)
    monkeypatch.setattr(A, "_query_status",
                        lambda ips: {ip: {"on": ip == "192.0.2.6"} for ip in ips})
    A._check_automation()
    assert A._manual_override and not offs(sent)            # noticed, left on for now
    A._manual_since -= 61 * 60
    A._check_automation()
    assert "192.0.2.6" in offs(sent)


def test_switching_everything_off_by_hand_clears_the_timer(daytime, client, monkeypatch):
    A = daytime
    monkeypatch.setattr(A, "_last_enforce", 1.0)
    client.post("/api/lan/all", json={"on": True})
    assert A._manual_override
    monkeypatch.setattr(A, "_last_status_check", 0.0)
    monkeypatch.setattr(A, "_query_status", lambda ips: {ip: {"on": False} for ip in ips})
    A._check_automation()
    assert not A._manual_override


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
