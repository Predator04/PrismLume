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
            if s >= 1:                 # the 15 s loop pause ends the run; short retries pass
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


DEAD_PID = 4_000_000                   # no process has this id


def test_a_dead_app_gets_relaunched(wd):
    A, launched, run_once, beat = wd
    beat(age=120, pid=DEAD_PID)        # no heartbeat for 2 minutes and the process is gone
    run_once()
    assert len(launched) == 1


def test_a_running_app_is_never_doubled_up(wd, monkeypatch):
    """Dec 5: the watchdog misread the heartbeat once and started a second PrismLume."""
    A, launched, run_once, beat = wd
    beat(age=120)                      # heartbeat looks stale, but the process is alive...
    run_once()
    assert launched == []              # ...so it's left alone


def test_an_unreadable_heartbeat_and_no_known_app_restarts_it(wd, data_dir):
    import os
    A, launched, run_once, beat = wd
    with open(os.path.join(data_dir, "heartbeat.txt"), "w") as f:
        f.write("{half a heart")       # torn / unreadable
    run_once()                          # no pid known at all, nothing to compare: restart is fair
    assert len(launched) == 1


def test_an_old_watchdog_hands_over_after_an_update(wd, data_dir):
    import json, os
    A, launched, run_once, beat = wd
    with open(os.path.join(data_dir, "heartbeat.txt"), "w") as f:
        json.dump({"pid": os.getpid(), "ts": time.time(), "port": None, "state": "running", "version": "99.0.0"}, f)
    assert run_once() == 0             # exits so the app can start a current watchdog
    assert launched == []


def test_only_one_copy_can_run(app_module, monkeypatch, tmp_path):
    A = app_module
    monkeypatch.setattr(A, "BASE_DIR", str(tmp_path))
    monkeypatch.setattr(A, "_instance_handle", None)
    assert A._claim_single_instance(wait_s=0.2) is True       # first copy gets it
    import subprocess, sys
    code = ("import sys,os; sys.path.insert(0, %r); os.environ['PRISMLUME_DATA_DIR']=%r; import app; "
            "app.BASE_DIR=%r; print(app._claim_single_instance(wait_s=0.3))") % (
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))), str(tmp_path), str(tmp_path))
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60).stdout.strip()
    assert out.splitlines()[-1] == "False"                     # a second copy is refused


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
