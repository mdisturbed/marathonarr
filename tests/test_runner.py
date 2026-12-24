import json
import subprocess
import sys
from pathlib import Path

import pytest

from media import HAVE_FFMPEG, make_clip, probe_streams
from mtn.runner import Runner

RUNNER = Path(__file__).resolve().parents[1] / "telecastarr" / "mtn" / "runner.py"


class FakeProc:
    def __init__(self, code, err=b""):
        self.returncode, self._err = code, err

    def communicate(self):
        return None, self._err

    def poll(self):
        return self.returncode

    def terminate(self):
        pass


def fake_popen(script):
    calls = []

    def popen(args, **kw):
        calls.append(args)
        return FakeProc(*script.pop(0)) if script else FakeProc(0)
    popen.calls = calls
    return popen


def plan(n=2, loops=1, encoder="cpu"):
    return {"segments": [{"src": f"/m/{i}.mkv", "duration": 10.0, "offset": 3.0 if i == 0 else 0.0,
                          "has_audio": True} for i in range(n)],
            "loops": loops, "height": 720, "encoder": encoder, "user_agent": "UA"}


def ts_offsets(calls):
    return [float(c[c.index("-output_ts_offset") + 1]) for c in calls]


def test_items_follow_each_other_with_continuous_timestamps():
    p = fake_popen([])
    r = Runner(plan(2, loops=2), run_popen=p, clock=iter(range(0, 100)).__next__)
    assert r.run() == 0
    assert ts_offsets(p.calls) == [0.0, 7.0, 17.0, 27.0]           # first item starts 3 s in
    assert [c[c.index("-i") + 1] for c in p.calls] == ["/m/0.mkv", "/m/1.mkv"] * 2
    assert "-ss" in p.calls[0] and "-ss" not in p.calls[2]          # only the very first is part-way


def test_intel_graphics_failure_switches_to_the_processor():
    p = fake_popen([(1, b"Failed to initialise VAAPI connection")])
    r = Runner(plan(2, encoder="vaapi"), run_popen=p, clock=iter(range(0, 100)).__next__)
    assert r.run() == 0
    encs = ["h264_vaapi" if "h264_vaapi" in c else "libx264" for c in p.calls]
    assert encs == ["h264_vaapi", "libx264", "libx264"]
    assert ts_offsets(p.calls) == [0.0, 0.0, 7.0]


def test_viewer_leaving_stops_the_runner():
    p = fake_popen([(0,), (1, b"av_interleaved_write_frame(): Broken pipe")])
    assert Runner(plan(3, loops=5), run_popen=p, clock=iter(range(0, 100)).__next__).run() == 0
    assert len(p.calls) == 2


def test_bad_items_are_skipped_but_a_broken_channel_does_not_spin():
    p = fake_popen([(1, b"Invalid data"), (0,)])
    assert Runner(plan(2, loops=1), run_popen=p, clock=iter(range(0, 100)).__next__).run() == 0
    p2 = fake_popen([(1, b"Invalid data")] * 10)
    assert Runner(plan(2, loops=5), run_popen=p2, clock=iter(range(0, 100)).__next__).run() == 3
    assert len(p2.calls) == 2


def test_stop_ends_after_the_current_item():
    holder = {}

    def popen(args, **kw):
        holder["r"].stop()
        return FakeProc(0)
    r = Runner(plan(3, loops=3), run_popen=popen, clock=iter(range(0, 100)).__next__)
    holder["r"] = r
    assert r.run() == 0 and len(r.played) == 1


@pytest.mark.skipif(not HAVE_FFMPEG, reason="needs ffmpeg")
def test_real_runner_joins_different_formats_into_one(tmp_path):
    a = make_clip(tmp_path / "a.mp4", seconds=2.0, size="320x240", rate=25)
    b = make_clip(tmp_path / "b.mkv", seconds=2.0, size="640x480", vcodec="mpeg4", rate=30,
                  acodec="libmp3lame")
    c = make_clip(tmp_path / "c.mp4", seconds=1.5, size="400x300", audio=False)
    p = {"segments": [{"src": str(a), "duration": 2.0, "offset": 0.5, "has_audio": True},
                      {"src": str(b), "duration": 2.0, "offset": 0.0, "has_audio": True},
                      {"src": str(c), "duration": 1.5, "offset": 0.0, "has_audio": False}],
         "loops": 1, "height": 720, "encoder": "cpu", "user_agent": "test"}
    pf = tmp_path / "plan.json"
    pf.write_text(json.dumps(p))
    out = tmp_path / "out.ts"
    with open(out, "wb") as fh:
        res = subprocess.run([sys.executable, str(RUNNER), str(pf)], stdout=fh, stderr=subprocess.PIPE,
                             timeout=120)
    assert res.returncode == 0, res.stderr.decode()
    info = probe_streams(out)
    v = [s for s in info["streams"] if s["codec_type"] == "video"]
    au = [s for s in info["streams"] if s["codec_type"] == "audio"]
    assert len(v) == 1 and v[0]["codec_name"] == "h264" and (v[0]["width"], v[0]["height"]) == (1280, 720)
    assert len(au) == 1 and au[0]["codec_name"] == "aac"
    assert 4.5 <= float(info["format"]["duration"]) <= 5.6      # 1.5 + 2 + 1.5 seconds


@pytest.mark.skipif(not HAVE_FFMPEG, reason="needs ffmpeg")
def test_real_runner_falls_back_when_intel_graphics_is_missing(tmp_path):
    a = make_clip(tmp_path / "a.mp4", seconds=1.0)
    p = {"segments": [{"src": str(a), "duration": 1.0, "offset": 0.0, "has_audio": True}],
         "loops": 1, "height": 720, "encoder": "vaapi", "render_node": str(tmp_path / "renderD128")}
    pf = tmp_path / "plan.json"
    pf.write_text(json.dumps(p))
    out = tmp_path / "out.ts"
    with open(out, "wb") as fh:
        res = subprocess.run([sys.executable, str(RUNNER), str(pf)], stdout=fh, stderr=subprocess.PIPE,
                             timeout=60)
    assert res.returncode == 0 and out.stat().st_size > 10000


def test_ffmpeg_killed_by_sigpipe_means_the_viewer_left():
    import signal
    p = fake_popen([(-signal.SIGPIPE, b"")])
    assert Runner(plan(3, loops=5), run_popen=p, clock=iter(range(0, 100)).__next__).run() == 0
    assert len(p.calls) == 1


@pytest.mark.skipif(not HAVE_FFMPEG, reason="needs ffmpeg")
def test_real_direct_play_keeps_files_as_they_are(tmp_path):
    """H.264 episodes of different sizes are copied, an AC-3 one has only its audio converted
    and an HEVC one only its video, so the stream stays one video and one audio codec."""
    from mtn.encode import item_plan
    from mtn.schedule import Item
    clips = [("a.mkv", "640x360", "libx264", "eac3"), ("b.mkv", "640x272", "libx264", "eac3"),
             ("c.mkv", "640x360", "libx264", "ac3"), ("d.mkv", "640x268", "libx265", "eac3")]
    segs = []
    for name, size, vc, ac in clips:
        path = make_clip(tmp_path / name, seconds=2.0, size=size, vcodec=vc, acodec=ac, rate=24)
        v = "hevc" if vc == "libx265" else "h264"
        it = Item(name, name, "", 2.0, str(path), sig=f"{v}|{size}|yuv420p|{ac}|48000|1")
        segs.append({"src": str(path), "duration": 2.0, "offset": 0.0, "has_audio": True,
                     "direct": item_plan(it, ("h264", "eac3"))})
    assert [(s["direct"]["video"], s["direct"]["audio"]) for s in segs] == \
        [("copy", "copy"), ("copy", "copy"), ("copy", "convert"), ("convert", "copy")]
    pf = tmp_path / "plan.json"
    pf.write_text(json.dumps({"segments": segs, "loops": 1, "height": 1080, "encoder": "cpu",
                              "user_agent": "test"}))
    out = tmp_path / "out.ts"
    with open(out, "wb") as fh:
        res = subprocess.run([sys.executable, str(RUNNER), str(pf)], stdout=fh, stderr=subprocess.PIPE,
                             timeout=120)
    assert res.returncode == 0, res.stderr.decode()
    info = probe_streams(out)
    v = [s for s in info["streams"] if s["codec_type"] == "video"]
    au = [s for s in info["streams"] if s["codec_type"] == "audio"]
    assert len(v) == 1 and v[0]["codec_name"] == "h264" and v[0]["width"] == 640
    assert len(au) == 1 and au[0]["codec_name"] == "eac3"
    assert 7.5 <= float(info["format"]["duration"]) <= 8.6
    dec = subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-i", str(out), "-f", "null", "-"],
                         capture_output=True, text=True, timeout=60)
    assert "Error submitting packet" not in dec.stderr and "decode" not in dec.stderr.lower()
    frames = subprocess.run(["ffprobe", "-v", "error", "-count_frames", "-select_streams", "v:0",
                             "-show_entries", "stream=nb_read_frames", "-of", "csv=p=0", str(out)],
                            capture_output=True, text=True, timeout=60).stdout.strip()
    assert int(frames.split()[0]) >= 4 * 48 - 4                          # every frame of all four clips


def bursts(calls):
    return [float(c[c.index("-readrate_initial_burst") + 1]) if "-readrate_initial_burst" in c
            else 0.0 for c in calls]


def test_head_start_goes_out_first_then_normal_speed():
    p = fake_popen([])
    pl = plan(3)                                    # 7 s, then 10 s, then 10 s
    pl["head_start"] = 12
    assert Runner(pl, run_popen=p, clock=iter(range(0, 100)).__next__).run() == 0
    assert bursts(p.calls) == [7.0, 5.0, 0.0]       # spread over the first items, then none
    assert all("-re" in c for c in p.calls[2:]) and "-re" not in p.calls[0]
    assert all(c[c.index("-readrate") + 1] == "1" for c in p.calls[:2])


def test_no_head_start_reads_at_playing_speed():
    p = fake_popen([])
    assert Runner(plan(2), run_popen=p, clock=iter(range(0, 100)).__next__).run() == 0
    assert bursts(p.calls) == [0.0, 0.0] and all("-re" in c for c in p.calls)


def test_a_retry_on_the_processor_keeps_the_head_start():
    p = fake_popen([(1, b"Failed to initialise VAAPI connection")])
    pl = plan(2, encoder="vaapi")
    pl["head_start"] = 30
    assert Runner(pl, run_popen=p, clock=iter(range(0, 100)).__next__).run() == 0
    assert bursts(p.calls) == [7.0, 7.0, 10.0]


@pytest.mark.skipif(not HAVE_FFMPEG, reason="ffmpeg not installed")
def test_real_head_start_sends_the_first_seconds_at_once(tmp_path):
    """Two 6 s clips with a 9 s head start: 9 s go out at once, the other 3 at playing speed,
    so the whole 12 s takes about 3 s, against about 12 s without it."""
    import time
    segs = []
    for name in ("a.mkv", "b.mkv"):
        path = make_clip(tmp_path / name, seconds=6.0, size="320x240", acodec="aac", rate=24)
        segs.append({"src": str(path), "duration": 6.0, "offset": 0.0, "has_audio": True,
                     "direct": {"video": "copy", "audio": "copy", "vcodec": "h264", "acodec": "aac"}})
    took = {}
    for head in (9, 0):
        pf = tmp_path / f"plan{head}.json"
        pf.write_text(json.dumps({"segments": segs, "loops": 1, "height": 1080, "encoder": "cpu",
                                  "user_agent": "test", "head_start": head}))
        out = tmp_path / f"out{head}.ts"
        start = time.monotonic()
        with open(out, "wb") as fh:
            res = subprocess.run([sys.executable, str(RUNNER), str(pf)], stdout=fh,
                                 stderr=subprocess.PIPE, timeout=60)
        took[head] = time.monotonic() - start
        assert res.returncode == 0, res.stderr.decode()
        assert 11.5 <= float(probe_streams(out)["format"]["duration"]) <= 12.6
    assert took[9] < 6.0 and took[0] > 10.5, took
