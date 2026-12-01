import json
import os


def test_write_json_is_atomic_and_keeps_a_backup(app_module, data_dir):
    A = app_module
    p = os.path.join(data_dir, "unit.json")
    A._write_json(p, {"v": 1})
    A._write_json(p, {"v": 2})
    assert json.load(open(p)) == {"v": 2}
    assert json.load(open(p + ".bak")) == {"v": 1}
    assert not [f for f in os.listdir(data_dir) if f.endswith(".tmp")]


def test_corrupt_file_falls_back_to_backup(app_module, data_dir):
    A = app_module
    p = os.path.join(data_dir, "schedules_t.json")
    A._write_json(p, [{"time": "18:30", "effect": "chase"}])
    A._write_json(p, [{"time": "19:00", "effect": "chase"}])
    with open(p, "w") as f:
        f.write('[{"time": "20:0')          # cut off mid-write
    got = A._load_json("schedules_t.json", [], A._v_schedules)
    assert got and got[0]["time"] == "18:30"   # the last good copy
    assert any(f.startswith("schedules_t.json.corrupt-") for f in os.listdir(data_dir))


def test_bad_layout_entries_are_dropped_not_fatal(client, app_module):
    r = client.post("/api/layout", json={"DEV01": {"x": 0.2, "y": 0.3}, "DEV02": {"dev": "x"},
                                         "DEV03": "nope", "DEV04": {"x": 5, "y": -1, "order": "a"}})
    assert r.status_code == 200
    assert set(app_module.LAYOUT) == {"DEV01", "DEV04"}
    assert app_module.LAYOUT["DEV04"] == {"x": 1.0, "y": 0.0, "order": None}
    assert client.get("/api/layout").status_code == 200
    assert client.get("/api/show").status_code == 200


def test_restoring_a_garbage_backup_cannot_break_the_app(client, app_module):
    r = client.post("/api/backup", json={
        "layout": {"DEV01": {"dev": "x"}},
        "schedules": [{"time": "25:99"}, "junk", {"time": "07:15", "effect": "nope", "step_ms": 0, "colors": []}],
        "party_themes": {"t": {"effects": ["chase", "bogus"], "palettes": [[[1, 2, 3]], "x"]}, "bad": "x"},
        "automation": {"enabled": "yes", "lat": "abc", "effect": "bogus", "step_ms": -5},
        "lan_devices": {"DEV01": "192.0.2.1", "DEV02": "not-an-ip", "DEV03": "-f"},
        "scenes": {"s": {"192.0.2.1": [300, -1, 7], "nope": [1, 2, 3]}},
    })
    assert r.status_code == 200
    A = app_module
    assert A.SCHEDULES == [{"id": A.SCHEDULES[0]["id"], "time": "07:15", "days": None, "effect": "chase",
                            "colors": [[255, 0, 0]], "step_ms": 50, "name": "", "enabled": True}]
    assert A.PARTY_THEMES == {"t": {"effects": ["chase"], "palettes": [[[1, 2, 3]]], "order": []}}
    assert A.AUTOMATION["step_ms"] == 50 and A.AUTOMATION["effect"] == "solid"
    assert A.LAN_MAP == {"DEV01": "192.0.2.1"}
    assert A.SCENES == {"s": {"192.0.2.1": [255, 0, 7]}}
    for path in ("/api/layout", "/api/show", "/api/schedules", "/api/automation", "/api/scenes"):
        assert client.get(path).status_code == 200, path


def test_schedule_time_is_validated(client):
    assert client.post("/api/schedules", json={"time": "7pm"}).status_code == 400
    assert client.post("/api/schedules", json={"time": "19:05", "effect": "drop"}).status_code == 200
