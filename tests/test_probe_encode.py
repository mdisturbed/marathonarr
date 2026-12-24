import json
import subprocess
from types import SimpleNamespace

import pytest

from media import HAVE_FFMPEG, make_clip
from mtn.encode import can_copy, concat_script, convert_args, copy_args, detect_encoder
from mtn.probe import Probe, ProbeCache, ProbeError, parse_probe, probe_args
from mtn.schedule import Item

needs_ffmpeg = pytest.mark.skipif(not HAVE_FFMPEG, reason="needs ffmpeg")


def ffprobe_json(duration=60.0, v="h264", w=1920, h=1080, a="aac"):
    streams = [{"codec_type": "video", "codec_name": v, "width": w, "height": h, "pix_fmt": "yuv420p"}]
    if a:
        streams.append({"codec_type": "audio", "codec_name": a, "sample_rate": "48000", "channels": 6})
    return json.dumps({"format": {"duration": str(duration)}, "streams": streams})


def test_parse_probe_reads_format_and_signature():
    pr = parse_probe(ffprobe_json())
    assert pr.duration == 60.0 and pr.has_audio
    assert pr.sig == "h264|1920x1080|yuv420p|aac|48000|6"
    assert not parse_probe(ffprobe_json(a=None)).has_audio


def test_parse_probe_skips_cover_art_and_rejects_audio_only():
    data = json.loads(ffprobe_json(v="hevc"))
    data["streams"].insert(0, {"codec_type": "video", "codec_name": "mjpeg", "width": 600, "height": 900})
    assert parse_probe(json.dumps(data)).vcodec == "hevc"
    with pytest.raises(ProbeError):
        parse_probe(json.dumps({"format": {"duration": "9"}, "streams": [{"codec_type": "audio"}]}))
    with pytest.raises(ProbeError):
        parse_probe(json.dumps({"format": {}, "streams": []}))


def test_probe_args_for_addresses_send_a_user_agent_and_time_out():
    args = probe_args("https://archive.org/x.mp4", True, "Telecastarr/0.1.0")
    assert args[args.index("-user_agent") + 1] == "Telecastarr/0.1.0" and "-rw_timeout" in args
    assert "-user_agent" not in probe_args("/m/x.mkv", False)


def test_cache_measures_each_file_once_and_again_when_it_changes(tmp_path):
    f = tmp_path / "a.mkv"
    f.write_bytes(b"x" * 10)
    calls = []

    def run(args, **kw):
        calls.append(args)
        return SimpleNamespace(returncode=0, stdout=ffprobe_json(), stderr="")
    c = ProbeCache(tmp_path / "cache.json", run=run)
    assert c.get(str(f), str(f), False).duration == 60.0
    assert c.get(str(f), str(f), False).duration == 60.0 and len(calls) == 1
    c.save()
    c2 = ProbeCache(tmp_path / "cache.json", run=run)
    c2.get(str(f), str(f), False)
    assert len(calls) == 1                                  # survives a restart
    f.write_bytes(b"x" * 20)
    c2.get(str(f), str(f), False)
    assert len(calls) == 2


def test_failed_files_are_remembered_but_failed_addresses_are_retried(tmp_path):
    f, s = tmp_path / "bad.mkv", tmp_path / "x.strm"
    f.write_bytes(b"x")
    s.write_text("https://x/y.mp4")
    n = {"calls": 0}

    def run(args, **kw):
        n["calls"] += 1
        return SimpleNamespace(returncode=1, stdout="", stderr="Invalid data found\n")
    c = ProbeCache(tmp_path / "cache.json", run=run)
    for _ in range(2):
        with pytest.raises(ProbeError):
            c.get(str(f), str(f), False)
        with pytest.raises(ProbeError):
            c.get(str(s), "https://x/y.mp4", True)
    assert n["calls"] == 3


def test_forget_missing_drops_old_entries(tmp_path):
    f = tmp_path / "a.mkv"
    f.write_bytes(b"x")
    c = ProbeCache(tmp_path / "c.json", run=lambda a, **k: SimpleNamespace(returncode=0, stdout=ffprobe_json(), stderr=""))
    c.get(str(f), str(f), False)
    c.forget_missing(set())
    c.save()
    assert json.loads((tmp_path / "c.json").read_text())["entries"] == {}


@needs_ffmpeg
def test_real_ffprobe(tmp_path):
    clip = make_clip(tmp_path / "c.mp4", seconds=1.0)
    pr = ProbeCache(tmp_path / "c.json").get(str(clip), str(clip), False)
    assert 0.9 < pr.duration < 1.2 and pr.vcodec == "h264" and pr.acodec == "aac"


def item(i, sig="h264|1920x1080|yuv420p|aac|48000|2", kind="file", dur=10.0):
    return Item(str(i), str(i), "", dur, f"/m/{i}.mkv", kind=kind, sig=sig)


def test_can_copy_only_when_every_local_file_matches_and_is_playable():
    assert can_copy([item(1), item(2)])
    assert not can_copy([item(1), item(2, sig="h264|1280x720|yuv420p|aac|48000|2")])
    assert not can_copy([item(1), item(2, kind="url")])
    assert can_copy([item(1, sig="hevc|1920x1080|yuv420p10le|aac|48000|2")])     # HEVC joins too
    assert not can_copy([item(1, sig="mpeg4|1920x1080|yuv420p|aac|48000|2")])
    assert not can_copy([item(1, sig="h264|1920x1080|yuv420p|dts|48000|6")])
    assert not can_copy([])


def test_concat_script_starts_mid_item_and_quotes_paths():
    its = [Item("a", "A", "", 10, "/m/it's.mkv"), Item("b", "B", "", 10, "/m/b.mkv")]
    assert concat_script(its, 1, 4.5, loops=1).splitlines() == [
        "ffconcat version 1.0", "file '/m/b.mkv'", "inpoint 4.500", "file '/m/it'\\''s.mkv'"]
    assert copy_args("/p.ffconcat")[-3:] == ["-f", "mpegts", "pipe:1"] and "copy" in copy_args("x")


def test_convert_args_cpu():
    a = convert_args("/m/a.mkv", is_url=False, offset=95.25, height=720, encoder="cpu",
                     render_node="/dev/dri/renderD128", has_audio=True, ts_offset=1234.5, user_agent="UA")
    s = " ".join(a)
    assert "-ss 95.250 -re -i /m/a.mkv" in s and "libx264" in s and "vaapi" not in s
    assert "scale=1280:720" in s and "-output_ts_offset 1234.500" in s and a[-1] == "pipe:1"
    assert "-user_agent" not in a and "-map 0:a:0" in s


def test_convert_args_vaapi_url_without_audio():
    a = convert_args("https://archive.org/x.mp4", is_url=True, offset=0, height=1080, encoder="vaapi",
                     render_node="/dev/dri/renderD129", has_audio=False, ts_offset=0, user_agent="UA/1")
    s = " ".join(a)
    assert "vaapi=va:/dev/dri/renderD129" in s and "h264_vaapi" in s and "hwupload" in s
    assert "-user_agent UA/1" in s and "-reconnect 1" in s and "-ss" not in a
    assert "anullsrc" in s and "-map 1:a:0" in s and "-shortest" in a


def test_detect_encoder_choices(tmp_path):
    node = tmp_path / "renderD128"
    ok = lambda args, **kw: SimpleNamespace(returncode=0, stdout="", stderr="")
    bad = lambda args, **kw: SimpleNamespace(returncode=1, stdout="", stderr="x\nFailed to initialise VAAPI\n")
    assert detect_encoder("cpu", str(node), run=ok)[0] == "cpu"
    enc, note = detect_encoder("auto", str(node), run=ok)
    assert enc == "cpu" and "not in the container" in note
    node.write_text("")
    assert detect_encoder("auto", str(node), run=ok) == ("vaapi", f"Intel graphics (VAAPI on {node})")
    enc, note = detect_encoder("vaapi", str(node), run=bad)
    assert enc == "cpu" and "Failed to initialise VAAPI" in note

    def boom(args, **kw):
        raise subprocess.TimeoutExpired(args, 30)
    assert detect_encoder("auto", str(node), run=boom)[0] == "cpu"


# -- direct play ------------------------------------------------------------------------------

from mtn.encode import channel_format, converted_count, direct_args, item_plan   # noqa: E402


def tulsa_king():
    """The format mix of the real Tulsa King folder (39 episodes, Dec 2026)."""
    mix = [(12, "h264|1920x1080|yuv420p|eac3|48000|6"), (10, "h264|1920x1080|yuv420p|ac3|48000|6"),
           (8, "hevc|1920x804|yuv420p|eac3|48000|6"), (8, "h264|1920x816|yuv420p|eac3|48000|6"),
           (1, "hevc|1920x956|yuv420p|eac3|48000|6")]
    out = []
    for count, sig in mix:
        out += [item(len(out) + 1, sig=sig) for _ in range(count)]
    return out


def test_channel_format_takes_the_most_common_codecs():
    items = tulsa_king()
    fmt = channel_format(items)
    assert fmt == ("h264", "eac3")
    plans = [item_plan(it, fmt) for it in items]
    whole = sum(1 for p in plans if p["video"] == "copy" and p["audio"] == "copy")
    audio_only = sum(1 for p in plans if p["video"] == "copy" and p["audio"] == "convert")
    video_only = sum(1 for p in plans if p["video"] == "convert" and p["audio"] == "copy")
    assert (whole, audio_only, video_only) == (20, 10, 9)      # sizes differ, but that's fine
    assert converted_count(items, fmt) == 19
    assert channel_format([item(1, sig="mpeg4|640x480|yuv420p|mp3|44100|2")]) is None
    assert channel_format([item(1, sig="h264|640x480|yuv420p|opus|48000|2")]) == ("h264", "aac")


def test_direct_args_copy_what_matches_and_convert_the_rest():
    base = dict(is_url=False, offset=0.0, render_node="/dev/dri/renderD128", ts_offset=12.0,
                user_agent="UA")
    whole = direct_args("/m/a.mkv", plan={"video": "copy", "audio": "copy", "vcodec": "h264",
                                         "acodec": "eac3"}, encoder="vaapi", **base)
    assert whole[whole.index("-c:v") + 1] == "copy" and whole[whole.index("-c:a") + 1] == "copy"
    assert "-hwaccel" not in whole and "-vf" not in whole and "-output_ts_offset" in whole
    audio = direct_args("/m/b.mkv", plan={"video": "copy", "audio": "convert", "vcodec": "h264",
                                         "acodec": "eac3"}, encoder="vaapi", **base)
    assert audio[audio.index("-c:v") + 1] == "copy" and audio[audio.index("-c:a") + 1] == "eac3"
    video = direct_args("/m/c.mkv", plan={"video": "convert", "audio": "copy", "vcodec": "h264",
                                         "acodec": "eac3"}, encoder="vaapi", **base)
    assert video[video.index("-c:v") + 1] == "h264_vaapi" and "scale" not in " ".join(video)
    cpu = direct_args("/m/c.mkv", plan={"video": "convert", "audio": "silence", "vcodec": "h264",
                                       "acodec": "eac3"}, encoder="cpu", **base)
    assert cpu[cpu.index("-c:v") + 1] == "libx264" and "anullsrc=r=48000:cl=stereo" in cpu
