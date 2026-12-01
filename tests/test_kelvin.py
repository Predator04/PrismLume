def test_kelvin_uses_the_bulbs_white_mode(client, sent, app_module):
    r = client.post("/api/lan/control", json={"ip": "192.0.2.1", "cmd": {"name": "kelvin", "value": 3000}})
    assert r.status_code == 200
    ip, cmd, data = sent[-1]
    assert (ip, cmd) == ("192.0.2.1", "colorwc") and data["colorTemInKelvin"] == 3000
    assert app_module.CURRENT["192.0.2.1"]["kelvin"] == 3000


def test_kelvin_is_clamped_and_validated(client, sent):
    client.post("/api/lan/control", json={"ip": "192.0.2.1", "cmd": {"name": "kelvin", "value": 99999}})
    assert sent[-1][2]["colorTemInKelvin"] == 9000
    assert client.post("/api/lan/control", json={"ip": "192.0.2.1", "cmd": {"name": "kelvin", "value": "warm"}}).status_code == 400


def test_warm_white_looks_warm_on_screen(app_module):
    r, g, b = app_module._kelvin_rgb(2700)
    assert r == 255 and r > g > b
    r, g, b = app_module._kelvin_rgb(6500)
    assert min(r, g, b) > 220
