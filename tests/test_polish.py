import types


def test_tiny_colour_changes_are_skipped_but_real_ones_and_refreshes_go_out(app_module):
    w = app_module._worth_sending
    assert w(None, [10, 10, 10], 0)                      # first send
    assert not w([100, 100, 100], [100, 100, 100], 0.5)  # no change
    assert not w([100, 100, 100], [103, 98, 101], 0.5)   # invisible change
    assert w([100, 100, 100], [110, 100, 100], 0.5)      # visible change
    assert w([3, 3, 3], [0, 0, 0], 0.1)                  # going fully dark always lands
    assert w([100, 100, 100], [101, 100, 100], 2.5)      # periodic refresh beats packet loss


def test_update_check_reads_the_release_list_not_the_cached_latest(app_module, monkeypatch):
    A = app_module
    calls = []

    def fake_get(url, **k):
        calls.append(url)
        r = types.SimpleNamespace(status_code=200)
        r.raise_for_status = lambda: None
        r.json = lambda: [{"tag_name": "v2.24.0", "draft": False, "prerelease": False},
                          {"tag_name": "v9.0.0", "draft": True, "prerelease": False},
                          {"tag_name": "v2.30.0", "draft": False, "prerelease": True},
                          {"tag_name": "v2.25.1", "draft": False, "prerelease": False}]
        return r
    monkeypatch.setattr(A.requests, "get", fake_get)
    assert A._latest_release()["tag_name"] == "v2.25.1"     # highest published, not draft/prerelease
    assert "/releases?per_page=" in calls[0]


def test_adding_a_bulb_validates_its_address(client):
    assert client.post("/api/lan/add", json={"device_id": "NEW", "ip": "999.1.1.1"}).status_code == 400
    assert client.post("/api/lan/add", json={"device_id": "NEW", "ip": "-f"}).status_code == 400
    assert client.post("/api/lan/add", json={"device_id": "NEW", "ip": " 192.0.2.50 "}).status_code == 200


def test_offline_indicator_stays_quiet_when_ping_is_unavailable(app_module, monkeypatch):
    monkeypatch.setattr(app_module, "_ping_usable", False)
    assert app_module._probe_ip("192.0.2.1") is True
