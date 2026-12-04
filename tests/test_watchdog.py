"""The watchdog: restarts PrismLume if it dies or hangs, but not when you quit it or it's updating."""
import json
import os
import time

import pytest


@pytest.fixture
def wd(app_module, monkeypatch, data_dir):
    """Run the watchdog loop once per call, with launches recorded instead of done."""
    A = app_module
    monkeypatch.setattr(A, "BASE_DIR", data_dir)
    launched = []
    monkeypatch.setattr(A, "_launch_main_app", lambda: launched.append(time.time()))
    monkeypatch.setattr(A, "_terminate_pid", lambda pid: None)
    for f in ("watchdog.lock", "heartbeat.txt"):
        try:
            os.remove(os.path.join(data_dir, f))
        except OSError:
            pass

    def run_once():
        calls = {"n": 0}

        def fake_sleep(s):
            calls["n"] += 1
            raise SystemExit
        monkeypatch.setattr(A.time, "sleep", fake_sleep)
        try:
            return A._watchdog_main()
        except SystemExit:
            return None
        finally:
            try:
                os.remove(os.path.join(data_dir, "watchdog.lock"))
            except OSError:
                pass

    def beat(state="running", age=0.0, pid=None):
        with open(os.path.join(data_dir, "heartbeat.txt"), "w") as f:
            json.dump({"pid": pid or os.getpid(), "ts": time.time() - age, "port": None, "state": state}, f)
    return A, launched, run_once, beat


def test_a_dead_app_gets_relaunched(wd):
    A, launched, run_once, beat = wd
    beat(age=120)                      # no heartbeat for 2 minutes
    run_once()
    assert len(launched) == 1


def test_a_healthy_app_is_left_alone(wd):
    A, launched, run_once, beat = wd
    beat(age=2)
    run_once()
    assert launched == []


def test_quitting_from_the_tray_stops_the_watchdog_too(wd):
    A, launched, run_once, beat = wd
    beat(state="quit", age=120)
    assert run_once() == 0             # the watchdog exits instead of relaunching
    assert launched == []


def test_the_watchdog_waits_while_an_update_installs(wd):
    A, launched, run_once, beat = wd
    beat(state="updating", age=60)
    run_once()
    assert launched == []


def test_heartbeat_state_sticks(app_module, monkeypatch, data_dir):
    A = app_module
    monkeypatch.setattr(A, "BASE_DIR", data_dir)
    monkeypatch.setattr(A, "_hb_state", "running")
    A._write_heartbeat("updating")
    A._write_heartbeat()               # the 5-second loop
    with open(os.path.join(data_dir, "heartbeat.txt")) as f:
        assert json.load(f)["state"] == "updating"


def test_only_one_watchdog_runs(wd, data_dir):
    A, launched, run_once, beat = wd
    with open(os.path.join(data_dir, "watchdog.lock"), "w") as f:
        f.write(str(os.getpid()))     # a live watchdog holds the lock
    assert A._watchdog_main() == 0


def test_autostart_setting_is_saved_and_applied(client, app_module):
    from conftest import AUTOSTART
    AUTOSTART.clear()
    assert client.post("/api/settings", json={"autostart": "yes"}).status_code == 400
    r = client.post("/api/settings", json={"autostart": True})
    assert r.status_code == 200 and AUTOSTART[-1] is True
    assert client.get("/api/settings").get_json()["autostart"] is True
    client.post("/api/settings", json={"autostart": False})
    assert AUTOSTART[-1] is False


def test_no_offline_alerts_in_the_daytime(app_module, monkeypatch):
    A = app_module
    monkeypatch.setattr(A, "_show_running", lambda: False)
    monkeypatch.setattr(A, "_is_night", lambda *a, **k: False)
    assert A._offline_alerts_on() is False
    monkeypatch.setattr(A, "_is_night", lambda *a, **k: True)
    assert A._offline_alerts_on() is True
