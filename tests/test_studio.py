"""Show Studio: edit song shows next to the waveform, make new ones from any song."""
import base64
import json
import math
import os
import struct
import time

import pytest

import shows

SEQ = {"title": "Studio Song", "duration": 12.0, "bpm": 120,
       "notes": [{"t": 1.0, "midi": 60, "pos": 0.0, "v": 1.0}],
       "hits": [{"t": 0.5 * k, "v": 1.0} for k in range(20)],
       "bangs": [{"t": 3.0, "v": 1.0}],
       "sections": [{"t": 0.0, "end": 6.0, "level": 0.7}, {"t": 6.0, "end": 12.0, "level": 0.8,
                                                           "palette": [[0, 0, 255], [0, 255, 255]]}],
       "blocks": [{"t": 8.0, "end": 10.0, "kind": "solid"}]}


@pytest.fixture
def seq_dir(data_dir):
    d = os.path.join(data_dir, "sequences")
    os.makedirs(d, exist_ok=True)
    return d


def test_save_then_load_a_show(client, seq_dir):
    r = client.put("/api/sequence/studio-song", json=SEQ)
    assert r.status_code == 200
    d = client.get("/api/sequence/studio-song").get_json()
    assert d["title"] == "Studio Song" and d["blocks"] == [{"t": 8.0, "end": 10.0, "kind": "solid"}]
    assert d["sections"][1]["palette"] == [[0, 0, 255], [0, 255, 255]]
    assert any(x["name"] == "studio-song" for x in client.get("/api/sequences").get_json())


def test_bad_shows_are_refused(client, seq_dir):
    assert client.put("/api/sequence/Bad Name", json=SEQ).status_code in (400, 404)
    assert client.put("/api/sequence/x", json={"duration": "soon"}).status_code == 400
    bad = dict(SEQ, blocks=[{"t": 1, "end": 2, "kind": "explode"}])          # unknown effect: dropped
    client.put("/api/sequence/x", json=bad)
    assert client.get("/api/sequence/x").get_json()["blocks"] == []


def test_render_draws_the_blocks_and_section_colours(client, app_module):
    d = client.post("/api/sequence/render", json={"seq": SEQ}).get_json()
    fps, n = d["fps"], d["n"]
    raw = base64.b64decode(d["frames"])
    assert len(raw) == (int(12 * fps) + 1) * n * 3

    def frame(t):
        k = int(t * fps) * n * 3
        return [tuple(raw[k + i * 3:k + i * 3 + 3]) for i in range(n)]
    assert all(c == (255, 255, 255) for c in frame(3.02))          # the bang: whole house white
    assert all(c == (0, 0, 255) for c in frame(9.0))               # solid block, section's own colour


def test_an_effect_block_can_black_out_the_house(app_module):
    seq = dict(SEQ, blocks=[{"t": 2.0, "end": 4.0, "kind": "blackout"}])
    s = shows.SequenceShow([(i / 7, 0.5) for i in range(8)], seq)
    assert all(max(c) == 0 for c in s.frame(3.02))                  # even the bang stays dark


def test_new_show_from_a_song(client, seq_dir):
    # 8 s of a click track: a loud full-band click every half second
    sr, out = 22050, bytearray()
    for i in range(sr * 8):
        t = i / sr
        click = math.exp(-((t % 0.5) * 60)) * math.sin(2 * math.pi * 880 * t) if (t % 0.5) < 0.08 else 0.0
        out += struct.pack("<h", int(max(-1, min(1, click + 0.3 * click * math.sin(2 * math.pi * 90 * t))) * 30000))
    r = client.post("/api/sequence/analyse?title=Click%20Test", data=bytes(out),
                    headers={"Content-Type": "application/octet-stream"})
    assert r.status_code == 200, r.get_json()
    d = r.get_json()
    assert d["name"] == "click-test" and d["duration"] == pytest.approx(8, abs=0.1) and d["notes"] > 5
    assert client.get("/api/sequence/click-test").status_code == 200


def test_the_song_file_can_be_uploaded(client, seq_dir):
    client.put("/api/sequence/studio-song", json=SEQ)
    assert client.put("/api/sequence/studio-song/audio", data=b"not an mp3" * 200).status_code == 400
    mp3 = b"ID3" + b"\x00" * 2000
    assert client.put("/api/sequence/studio-song/audio", data=mp3).status_code == 200
    assert client.get("/api/sequence/studio-song").get_json()["audio"] is True


def test_play_from_the_middle_and_play_unsaved_changes(client, app_module, monkeypatch):
    started = []
    monkeypatch.setattr(app_module, "start_effect", lambda ips, eff, c, s: started.append(eff))
    r = client.post("/api/sequence/play", json={"seq": SEQ, "start_at": time.time() - 7})   # 7 s in
    assert r.status_code == 200 and started == ["sequence"]
    assert client.post("/api/sequence/play", json={"seq": SEQ, "start_at": time.time() - 60}).status_code == 400


def test_delete_a_show(client, seq_dir):
    client.put("/api/sequence/gone-song", json=SEQ)
    assert client.delete("/api/sequence/gone-song").status_code == 200
    assert client.get("/api/sequence/gone-song").status_code == 404
