"""/api/live: what each bulb shows right now, for the phone app's live view."""


def test_live_reports_each_bulbs_colour_and_place(client, app_module):
    A = app_module
    ips = A._ordered_ips()
    A.lan_turn(ips[0], True)
    A.lan_color(ips[0], [255, 0, 0])
    A.lan_turn(ips[1], False)
    d = client.get("/api/live").get_json()
    assert len(d["bulbs"]) == len(ips)
    first, second = d["bulbs"][0], d["bulbs"][1]
    assert first["ip"] == ips[0] and first["rgb"] == [255, 0, 0] and first["on"] is True
    assert second["rgb"] == [0, 0, 0] and second["on"] is False          # off shows dark
    assert all(0 <= b["x"] <= 1 and 0 <= b["y"] <= 1 for b in d["bulbs"])
