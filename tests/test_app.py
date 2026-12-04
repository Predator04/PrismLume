import threading
import time

import shows


def test_every_effect_has_a_natural_length(app_module):
    A = app_module
    for e in A.EFFECTS:
        L = A._effect_length(e, 14, 3, 400)
        assert (4 <= L <= 150), (e, L)


def test_effect_inputs_are_clamped(app_module):
    A = app_module
    assert A._clean_step(0) == 50 and A._clean_step("x") == 400 and A._clean_step(10 ** 9) == 60000
    assert A._clean_colors([]) == [[255, 0, 0]]
    assert A._clean_colors([[300, -1, "7"], [1, 2], "bad"]) == [[255, 0, 7]]


def test_effect_status_reflects_what_is_running(client):
    assert client.get("/api/effect/status").get_json()["running"] is False
    assert client.post("/api/effect/start", json={"ips": ["192.0.2.1", "192.0.2.2"], "effect": "wave"}).status_code == 200
    time.sleep(0.2)
    s = client.get("/api/effect/status").get_json()
    assert s["running"] and s["effect"] == "wave"
    client.post("/api/effect/stop", json={})
    time.sleep(0.2)
    assert client.get("/api/effect/status").get_json()["running"] is False


def test_party_play_now_jumps_the_queue(client, app_module):
    A = app_module
    plays = []
    real = A.start_effect
    A.start_effect = lambda ips, eff, cols, step: plays.append(eff)
    try:
        A.PARTY_THEMES["tst"] = {"effects": ["drop", "ripple"], "palettes": []}
        orig_len, orig_tr = A._effect_length, A._play_transition
        A._effect_length = lambda *a: 30
        A._play_transition = lambda *a, **k: True
        A._party_stop.clear()
        th = threading.Thread(target=A._party_loop, args=("tst",))
        th.start()
        time.sleep(0.4)
        assert client.post("/api/party/play", json={"effect": "jinglebells"}).status_code == 200
        time.sleep(0.6)
        assert plays[-1] == "jinglebells"
        A._party_stop.set()
        th.join(2)
        assert not th.is_alive()
    finally:
        A.start_effect = real
        A._effect_length, A._play_transition = orig_len, orig_tr


def test_preview_frames_come_from_the_real_show(client):
    pts = [[i / 7, 0.5] for i in range(8)]
    d = client.post("/api/preview_frames", json={"effect": "jinglebells", "pts": pts}).get_json()
    assert len(d["frames"]) > 100 and len(d["frames"][0]) == 8
    assert client.post("/api/preview_frames", json={"effect": "chase", "pts": pts}).status_code == 400


def test_settings_port_validation(client, app_module):
    import socket
    s = socket.socket()
    s.bind(("0.0.0.0", 0))
    s.listen(1)
    busy = s.getsockname()[1]
    try:
        assert client.post("/api/settings", json={"port": 80}).status_code == 400
        assert client.post("/api/settings", json={"port": "abc"}).status_code == 400
        if busy >= 1024:
            assert client.post("/api/settings", json={"port": busy}).status_code == 409
    finally:
        s.close()
    restarted = []
    app_module.threading.Timer = lambda d, f: type("T", (), {"start": lambda self: restarted.append(f)})()
    try:
        r = client.post("/api/settings", json={"port": 18555, "allowed_hosts": "a.example.com, b.example.com"})
        assert r.status_code == 200 and r.get_json()["restarting"] and restarted
        assert app_module.SETTINGS == {"port": 18555, "allowed_hosts": ["a.example.com", "b.example.com"],
                                       "manual_minutes": 60, "temp_unit": "F", "autostart": False}
    finally:
        app_module.threading.Timer = threading.Timer


def test_settings_lists_phone_links_and_makes_qr_codes(client):
    s = client.get("/api/settings").get_json()
    assert "links" in s and "port" in s
    r = client.get("/api/qr?text=http://192.168.1.8:8815/layout")
    assert r.status_code == 200 and r.data.startswith(b"<svg")
    assert client.get("/api/qr?text=https://evil.example").status_code == 400


def test_all_shows_are_effects(app_module):
    assert all(n in app_module.EFFECTS for n in shows.SHOWS)
