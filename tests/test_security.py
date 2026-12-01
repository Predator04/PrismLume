def test_cross_site_writes_are_blocked(client):
    assert client.post("/api/effect/stop", json={}, headers={"Origin": "http://evil.example"}).status_code == 403
    assert client.post("/api/effect/stop", json={}, headers={"Origin": "http://localhost"}).status_code == 200
    assert client.post("/api/effect/stop", json={}).status_code == 200


def test_host_check_blocks_dns_rebinding(client, app_module):
    ok = ["localhost", "localhost:8815", "192.168.1.8:8815", "[::1]:8815", "nas:8813", "my-pc.local",
          "box.lan", "pc.tail1234.ts.net"]
    for host in ok:
        assert client.get("/version", headers={"Host": host}).status_code == 200, host
    assert client.get("/version", headers={"Host": "evil.example.com"}).status_code == 403
    app_module.SETTINGS["allowed_hosts"] = ["lights.example.com"]
    assert client.get("/version", headers={"Host": "lights.example.com"}).status_code == 200


def test_pin_is_hashed_and_locks_out_guessing(client, app_module, data_dir):
    A = app_module
    assert client.post("/api/auth/set", json={"pin": "1234"}).status_code == 200
    stored = open(f"{data_dir}/pin.txt").read()
    assert stored.startswith("pbkdf2$") and "1234" not in stored
    c2 = A.app.test_client()
    for _ in range(4):
        assert c2.post("/api/auth/login", json={"pin": "0000"}).status_code == 401
    r = c2.post("/api/auth/login", json={"pin": "0000"})
    assert r.status_code == 401 and "locked" in r.get_json()["error"]
    assert c2.post("/api/auth/login", json={"pin": "1234"}).status_code == 429   # even the right PIN waits
    A._pin_fails.clear()
    assert c2.post("/api/auth/login", json={"pin": "1234"}).status_code == 200


def test_old_plain_text_pin_is_upgraded(app_module, data_dir):
    open(f"{data_dir}/pin.txt", "w").write("4321")
    stored = app_module._load_pin()
    assert stored.startswith("pbkdf2$") and app_module._check_pin("4321", stored)


def test_only_known_bulbs_get_commands(client, sent):
    r = client.post("/api/lan/control", json={"ip": "8.8.8.8", "cmd": {"name": "turn", "value": 1}})
    assert r.status_code == 404 and not sent
    r = client.post("/api/lan/control", json={"ip": "192.0.2.1", "cmd": {"name": "turn", "value": 1}})
    assert r.status_code == 200 and sent[0][0] == "192.0.2.1"
    assert client.post("/api/effect/start", json={"ips": ["8.8.8.8"], "effect": "chase"}).status_code == 400


def test_trigger_url_needs_its_token_when_a_pin_is_set(client, app_module):
    A = app_module
    A.SCENES["Movie"] = {"192.0.2.1": [255, 0, 0]}
    A.PIN = A._hash_pin("1234")
    assert client.get("/trigger/Movie").status_code == 401
    assert client.get(f"/trigger/Movie?k={A._trigger_token('Movie')}").status_code == 200
    assert client.get(f"/trigger/Other?k={A._trigger_token('Movie')}").status_code == 401


def test_ping_cannot_be_handed_an_option(app_module):
    assert app_module._probe_ip("-f") is False
