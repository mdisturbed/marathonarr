import json
import os
import socket
import threading
import time
import urllib.request

import pytest

from media import HAVE_FFMPEG, make_clip
from mtn.playout import PlayoutServer, loops_for, python_exe, runner_plan
from mtn.schedule import Item
from mtn.state import State

SIG = "h264|320x240|yuv420p|aac|44100|1"
SETTINGS = {"height": 720, "encoder": "cpu", "render_node": "/dev/dri/renderD128",
            "copy_when_matching": True, "user_agent": "UA"}


def state_with(items, anchor=0.0, key="tulsa-king"):
    st = State("/nonexistent/state.json")
    cs = st.channel(key)
    cs.items, cs.anchor = items, anchor
    return st


def srv(tmp_path, st, settings=SETTINGS, clock=lambda: 15.0):
    return PlayoutServer(lambda: st, lambda: settings, 0, tmp_path / ".playout", clock=clock)


def test_loops_for_a_day():
    assert loops_for(3600, 3) == 25 and loops_for(0, 0) == 1 and loops_for(1, 1000) == 2


def test_python_exe_is_python():
    assert "python" in os.path.basename(python_exe())


def test_matching_files_are_joined_as_they_are(tmp_path):
    a, b = tmp_path / "a.mp4", tmp_path / "b.mp4"
    a.write_bytes(b"x")
    b.write_bytes(b"x")
    st = state_with([Item("a", "A", "", 10, str(a), sig=SIG), Item("b", "B", "", 10, str(b), sig=SIG)])
    (mode, text, suffix), problem = srv(tmp_path, st).command_for(st.channel("tulsa-king"), SETTINGS, 15.0)
    assert problem is None and mode == "copy" and suffix == ".ffconcat"
    assert text.splitlines()[1:3] == [f"file '{b}'", "inpoint 5.000"]


def test_mixed_files_or_copy_off_go_through_the_runner(tmp_path):
    a, b = tmp_path / "a.mp4", tmp_path / "b.mkv"
    a.write_bytes(b"x")
    b.write_bytes(b"x")
    items = [Item("a", "A", "", 10, str(a), sig=SIG), Item("b", "B", "", 10, str(b), sig="hevc|1|2|3|4|5"),
             Item("u", "U", "", 10, "https://archive.org/u.mp4", kind="url", sig=SIG)]
    st = state_with(items)
    (mode, text, _), _ = srv(tmp_path, st).command_for(st.channel("tulsa-king"), SETTINGS, 15.0)
    plan = json.loads(text)
    assert mode == "convert" and plan["height"] == 720 and plan["encoder"] == "cpu"
    assert [(s["src"], s["offset"], s["is_url"]) for s in plan["segments"]] == \
        [(str(b), 5.0, False), ("https://archive.org/u.mp4", 0.0, True), (str(a), 0.0, False)]
    # direct play (the default): the H.264 items are copied, the HEVC one has its video converted
    assert [s["direct"]["video"] for s in plan["segments"]] == ["convert", "copy", "copy"]
    (mode, text, _), _ = srv(tmp_path, st).command_for(st.channel("tulsa-king"),
                                                       dict(SETTINGS, playback="convert"), 15.0)
    assert mode == "convert" and not any("direct" in s for s in json.loads(text)["segments"])
    st2 = state_with([Item("a", "A", "", 10, str(a), sig=SIG)])
    (mode, _, _), _ = srv(tmp_path, st2).command_for(st2.channel("tulsa-king"),
                                                     dict(SETTINGS, copy_when_matching=False), 1.0)
    assert mode == "convert"


def test_missing_files_are_skipped_and_a_missing_current_file_is_reported(tmp_path):
    a = tmp_path / "a.mp4"
    a.write_bytes(b"x")
    st = state_with([Item("a", "A", "", 10, str(a), sig=SIG), Item("gone", "G", "", 10, str(tmp_path / "g.mp4"), sig=SIG)])
    chosen, problem = srv(tmp_path, st).command_for(st.channel("tulsa-king"), SETTINGS, 15.0)
    assert chosen is None and "file missing" in problem
    chosen, problem = srv(tmp_path, st).command_for(st.channel("tulsa-king"), SETTINGS, 5.0)
    assert problem is None and chosen[1].count("file '") == loops_for(10, 1)


def test_runner_plan_only_first_item_part_way():
    its = [Item(str(i), "", "", 10.0, f"/m/{i}", has_audio=i != 1) for i in range(3)]
    p = runner_plan(its, 2, 4.0, height=1080, encoder="vaapi", render_node="/dev/x", user_agent="UA", loops=3)
    assert [(s["src"], s["offset"], s["has_audio"]) for s in p["segments"]] == \
        [("/m/2", 4.0, True), ("/m/0", 0.0, True), ("/m/1", 0.0, False)]
    assert (p["loops"], p["render_node"], p["encoder"]) == (3, "/dev/x", "vaapi")


def _serve(server, stop):
    server.serve_until(stop, poll=0.1)


def test_http_errors_and_health(tmp_path):
    st = state_with([])
    s = srv(tmp_path, st)
    s.bind()
    stop = threading.Event()
    t = threading.Thread(target=_serve, args=(s, stop), daemon=True)
    t.start()
    try:
        base = f"http://127.0.0.1:{s.port}"
        assert urllib.request.urlopen(base + "/health", timeout=5).read() == b"ok"
        for path, code in (("/ch/nope", 404), ("/ch/tulsa-king", 503), ("/other", 404)):
            with pytest.raises(urllib.error.HTTPError) as e:
                urllib.request.urlopen(base + path, timeout=5)
            assert e.value.code == code
    finally:
        stop.set()
        t.join(5)
        s.close()


def _read_stream(port, key, want=200_000, timeout=60):
    sock = socket.create_connection(("127.0.0.1", port), timeout=timeout)
    sock.sendall(f"GET /ch/{key} HTTP/1.0\r\n\r\n".encode())
    data, started = b"", time.time()
    while len(data) < want and time.time() - started < timeout:
        chunk = sock.recv(65536)
        if not chunk:
            break
        data += chunk
    sock.close()
    return data


@pytest.mark.skipif(not HAVE_FFMPEG, reason="needs ffmpeg")
@pytest.mark.parametrize("mixed", [False, True])
def test_real_stream_plays(tmp_path, mixed):
    a = make_clip(tmp_path / "a.mp4", seconds=3.0)
    b = make_clip(tmp_path / "b.mkv", seconds=3.0, size="640x360" if mixed else "320x240",
                  vcodec="mpeg4" if mixed else "libx264")
    sig_b = "mpeg4|640x360|yuv420p|aac|44100|1" if mixed else SIG
    st = state_with([Item("a", "A", "", 3.0, str(a), sig=SIG), Item("b", "B", "", 3.0, str(b), sig=sig_b)])
    s = srv(tmp_path, st, clock=time.time)
    s.bind()
    stop = threading.Event()
    t = threading.Thread(target=_serve, args=(s, stop), daemon=True)
    t.start()
    try:
        data = _read_stream(s.port, "tulsa-king", want=60_000)
        assert data.startswith(b"HTTP/1.0 200 OK")
        body = data.split(b"\r\n\r\n", 1)[1]
        assert len(body) > 20_000 and body[0] == 0x47              # MPEG-TS sync byte
        deadline = time.time() + 10
        while s.active() and time.time() < deadline:               # the viewer left: child ends
            time.sleep(0.2)
        assert s.active() == {}
        assert list((tmp_path / ".playout").iterdir()) == []         # plan files cleaned up
    finally:
        stop.set()
        t.join(10)
        s.close()


@pytest.mark.skipif(not HAVE_FFMPEG, reason="needs ffmpeg")
@pytest.mark.parametrize("mixed", [False, True])
def test_real_schedule_channel_plays(tmp_path, mixed):
    from mtn.rules import parse_target
    from mtn.state import schedule_to_dict
    a = make_clip(tmp_path / "a.mp4", seconds=3.0)
    b = make_clip(tmp_path / "b.mkv", seconds=3.0, size="640x360" if mixed else "320x240",
                  vcodec="mpeg4" if mixed else "libx264")
    sig_b = "mpeg4|640x360|yuv420p|aac|44100|1" if mixed else SIG
    st = state_with([Item("a", "A", "", 3.0, str(a), sig=SIG)], anchor=time.time(), key="pool-a")
    pb = st.channel("pool-b")
    pb.items, pb.anchor, pb.hidden = [Item("b", "B", "", 3.0, str(b), sig=sig_b)], time.time(), True
    ch = st.channel("tv")
    ch.source = "schedule"
    ch.schedule = schedule_to_dict(parse_target("schedule: daily 05:00-17:00 Pool A; else Pool B").schedule)
    settings = dict(SETTINGS, time_zone="UTC", day_start=300)
    s = srv(tmp_path, st, settings=settings, clock=time.time)
    s.bind()
    stop = threading.Event()
    t = threading.Thread(target=_serve, args=(s, stop), daemon=True)
    t.start()
    try:
        data = _read_stream(s.port, "tv", want=40_000)
        assert data.startswith(b"HTTP/1.0 200 OK")
        body = data.split(b"\r\n\r\n", 1)[1]
        assert len(body) > 10_000 and body[0] == 0x47
        assert _read_stream(s.port, "pool-b", want=10).startswith(b"HTTP/1.0 404")   # hidden pool
    finally:
        stop.set()
        t.join(10)
        s.close()
