"""ffmpeg command lines: converting one item to the channel's format, joining matching files
as they are, and checking whether Intel graphics (VAAPI) can encode in this container."""
from __future__ import annotations

import os
import subprocess

FPS = 30
GOP = FPS * 2
WIDTHS = {720: 1280, 1080: 1920}
VIDEO_KBPS = {720: (3500, 5000), 1080: (6000, 8500)}        # target, peak
COPY_VIDEO = {"h264", "hevc"}
COPY_AUDIO = {"aac", "ac3", "eac3", "mp3", "mp2"}
AUDIO_TARGETS = {"aac", "ac3", "eac3"}       # what a mismatched audio track is converted to
AUDIO_KBPS = {"aac": 192, "ac3": 448, "eac3": 640}


def _quote(path: str) -> str:
    return "'" + path.replace("'", "'\\''") + "'"


def can_copy(items) -> bool:
    """True when every item is a local file with the same format that clients can play as is."""
    live = [it for it in items if it.duration and it.duration > 0]
    if not live or any(it.kind != "file" or not it.sig for it in live):
        return False
    first = live[0].sig
    vcodec, _, _, acodec, _, _ = (first.split("|") + [""] * 6)[:6]
    return vcodec in COPY_VIDEO and acodec in COPY_AUDIO and all(it.sig == first for it in live)


def _parts(sig: str):
    """(video codec, audio codec) from a signature, '' where unknown."""
    p = (sig.split("|") + [""] * 6)[:6]
    return p[0], p[3]


def channel_format(items):
    """The (video codec, audio codec) a channel plays in when files play as they are: the
    most common of each among its items. None when no item has a format players take as is.

    One MPEG-TS stream can change picture size between items, but a player that started on
    H.264 can't switch to HEVC, or from E-AC-3 to AC-3, on the same stream. So items in the
    channel's own codecs play untouched, and only the part of an item that differs (its video
    or its audio track) is converted to match."""
    vids, auds = {}, {}
    for it in items:
        if not (it.duration and it.duration > 0) or not it.sig:
            continue
        v, a = _parts(it.sig)
        if v in COPY_VIDEO:
            vids[v] = vids.get(v, 0) + it.duration
        if it.has_audio and a in COPY_AUDIO:
            auds[a] = auds.get(a, 0) + it.duration
    if not vids:
        return None
    vcodec = max(sorted(vids), key=lambda k: vids[k])
    acodec = max(sorted(auds), key=lambda k: auds[k]) if auds else "aac"
    if acodec not in AUDIO_TARGETS:
        acodec = "aac" if "aac" in auds else acodec
    return vcodec, acodec


def item_plan(it, fmt) -> dict:
    """How one item plays on a channel whose format is fmt: each part copied or converted."""
    v, a = _parts(it.sig or "")
    video = "copy" if v == fmt[0] else "convert"
    if not it.has_audio:
        audio = "silence"
    else:
        audio = "copy" if a == fmt[1] else "convert"
    return {"video": video, "audio": audio, "vcodec": fmt[0], "acodec": fmt[1]}


def converted_count(items, fmt) -> int:
    """Items on a direct-play channel that need any converting."""
    n = 0
    for it in items:
        if it.duration and it.duration > 0:
            p = item_plan(it, fmt)
            if p["video"] != "copy" or p["audio"] != "copy":
                n += 1
    return n


def concat_script(items, index: int, offset: float, loops: int = 3) -> str:
    """ffconcat list starting at items[index] + offset (from YouTube Channels 0.3.1)."""
    live = [(i, it) for i, it in enumerate(items) if it.duration and it.duration > 0]
    start = next((n for n, (i, _) in enumerate(live) if i == index), 0)
    order = [it for _, it in live[start:] + live[:start]]
    lines = ["ffconcat version 1.0"]
    for n, it in enumerate(order * max(1, loops)):
        lines.append(f"file {_quote(it.path)}")
        if n == 0 and offset > 0:
            lines.append(f"inpoint {offset:.3f}")
    return "\n".join(lines) + "\n"


def concat_programmes(progs, now: float) -> str:
    """ffconcat list for a programme list [(start, end, item)] joined in as it airs at now."""
    lines = ["ffconcat version 1.0"]
    for n, (start, end, it) in enumerate(progs):
        lines.append(f"file {_quote(it.path)}")
        if n == 0 and now > start:
            lines.append(f"inpoint {now - start:.3f}")
        if end - start < it.duration - 0.5:
            lines.append(f"outpoint {end - start:.3f}")
    return "\n".join(lines) + "\n"


_CATCHUP = None


def has_catchup(ffmpeg: str = "ffmpeg") -> bool:
    """Whether this ffmpeg has -readrate_catchup (7.1 and later). Asked once."""
    global _CATCHUP
    if _CATCHUP is None:
        try:
            out = subprocess.run([ffmpeg, "-hide_banner", "-h", "full"], capture_output=True,
                                 text=True, timeout=20).stdout
            _CATCHUP = "-readrate_catchup" in out
        except (OSError, subprocess.SubprocessError):
            _CATCHUP = False
    return _CATCHUP


def pace(burst: float = 0.0) -> list:
    """Read the input at playing speed. With a burst, the first seconds go out as fast as they
    can first, so Dispatcharr has a buffer at once; after that it plays at normal speed. Newer
    ffmpeg treats the burst as reading behind and replays it at its catch-up speed, which
    defaults to playing speed, so the catch-up speed is set high too."""
    if burst and burst > 0:
        args = ["-readrate", "1", "-readrate_initial_burst", f"{burst:.1f}"]
        if has_catchup():
            args += ["-readrate_catchup", "1000"]
        return args
    return ["-re"]


def copy_args(script_path: str, burst: float = 0.0) -> list:
    """Join matching files without converting: the YouTube Channels path."""
    return ["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", *pace(burst), "-f", "concat",
            "-safe", "0", "-i", script_path, "-map", "0:v:0", "-map", "0:a:0?", "-c", "copy",
            "-f", "mpegts", "pipe:1"]


def _scale_chain(height: int) -> str:
    width = WIDTHS.get(height, height * 16 // 9 // 2 * 2)
    return (f"scale={width}:{height}:force_original_aspect_ratio=decrease,"
            f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,setsar=1,fps={FPS}")


def convert_args(src: str, *, is_url: bool, offset: float, height: int, encoder: str,
                 render_node: str, has_audio: bool, ts_offset: float, user_agent: str,
                 length: float | None = None, burst: float = 0.0) -> list:
    """One item, converted to the channel's one format (H.264, AAC stereo 48 kHz, 30 fps,
    fixed picture size) as MPEG-TS on stdout, with timestamps continuing from ts_offset so
    items can follow each other on one connection."""
    target, peak = VIDEO_KBPS.get(height, VIDEO_KBPS[1080])
    args = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin"]
    if encoder == "vaapi":
        # Decode on the graphics chip where it can (ffmpeg falls back to the processor for
        # formats it cannot), scale on the processor, encode on the graphics chip.
        args += ["-init_hw_device", f"vaapi=va:{render_node}", "-filter_hw_device", "va",
                 "-hwaccel", "vaapi", "-hwaccel_device", "va"]
    if is_url:
        args += ["-user_agent", user_agent, "-reconnect", "1", "-reconnect_streamed", "1",
                 "-reconnect_on_network_error", "1", "-reconnect_delay_max", "10",
                 "-rw_timeout", str(30 * 1000000)]
    if offset > 0.5:
        args += ["-ss", f"{offset:.3f}"]
    args += [*pace(burst), "-i", src]
    if not has_audio:
        args += ["-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo"]
    args += ["-map", "0:v:0", "-map", "0:a:0" if has_audio else "1:a:0"]
    if not has_audio:
        args += ["-shortest"]
    vf = _scale_chain(height)
    if encoder == "vaapi":
        args += ["-vf", vf + ",format=nv12,hwupload", "-c:v", "h264_vaapi", "-rc_mode", "VBR",
                 "-b:v", f"{target}k", "-maxrate", f"{peak}k", "-g", str(GOP)]
    else:
        args += ["-vf", vf + ",format=yuv420p", "-c:v", "libx264", "-preset", "veryfast",
                 "-crf", "21", "-maxrate", f"{peak}k", "-bufsize", f"{peak * 2}k",
                 "-g", str(GOP), "-keyint_min", str(GOP), "-sc_threshold", "0"]
    args += ["-c:a", "aac", "-ar", "48000", "-ac", "2", "-b:a", "160k"]
    if length is not None and length > 0:
        args += ["-t", f"{length:.3f}"]                 # a scheduled item cut at the day's end
    args += ["-output_ts_offset", f"{ts_offset:.3f}", "-f", "mpegts", "pipe:1"]
    return args


def direct_args(src: str, *, is_url: bool, offset: float, plan: dict, encoder: str,
                render_node: str, ts_offset: float, user_agent: str,
                length: float | None = None, burst: float = 0.0) -> list:
    """One item played as it is where it can be: its video and audio are copied when they
    are in the channel's codecs, and only a part that differs is converted to match. Picture
    size and frame rate stay as they are. MPEG-TS on stdout, timestamps from ts_offset."""
    vcopy, audio = plan.get("video") == "copy", plan.get("audio", "copy")
    vcodec, acodec = plan.get("vcodec", "h264"), plan.get("acodec", "aac")
    args = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin"]
    if not vcopy and encoder == "vaapi":
        args += ["-init_hw_device", f"vaapi=va:{render_node}", "-filter_hw_device", "va",
                 "-hwaccel", "vaapi", "-hwaccel_device", "va"]
    if is_url:
        args += ["-user_agent", user_agent, "-reconnect", "1", "-reconnect_streamed", "1",
                 "-reconnect_on_network_error", "1", "-reconnect_delay_max", "10",
                 "-rw_timeout", str(30 * 1000000)]
    if offset > 0.5:
        args += ["-ss", f"{offset:.3f}"]
    args += [*pace(burst), "-i", src]
    if audio == "silence":
        args += ["-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo"]
    args += ["-map", "0:v:0", "-map", "1:a:0" if audio == "silence" else "0:a:0"]
    if audio == "silence":
        args += ["-shortest"]
    if vcopy:
        args += ["-c:v", "copy"]
    elif encoder == "vaapi":
        args += ["-vf", "format=nv12,hwupload", "-c:v", f"{vcodec}_vaapi", "-rc_mode", "VBR",
                 "-b:v", "8000k", "-maxrate", "12000k", "-g", str(GOP)]
    else:
        lib = "libx265" if vcodec == "hevc" else "libx264"
        args += ["-vf", "format=yuv420p", "-c:v", lib, "-preset", "veryfast", "-crf", "21",
                 "-maxrate", "12000k", "-bufsize", "24000k", "-g", str(GOP)]
    if audio == "copy":
        args += ["-c:a", "copy"]
    else:
        args += ["-c:a", acodec, "-ar", "48000", "-b:a", f"{AUDIO_KBPS.get(acodec, 192)}k"]
    if length is not None and length > 0:
        args += ["-t", f"{length:.3f}"]
    args += ["-output_ts_offset", f"{ts_offset:.3f}", "-f", "mpegts", "pipe:1"]
    return args


def vaapi_test_args(render_node: str) -> list:
    return ["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin",
            "-init_hw_device", f"vaapi=va:{render_node}", "-filter_hw_device", "va",
            "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=30", "-frames:v", "30",
            "-vf", "format=nv12,hwupload", "-c:v", "h264_vaapi", "-f", "null", "-"]


def detect_encoder(setting: str, render_node: str, run=subprocess.run):
    """Which encoder to use: ("vaapi" | "cpu", explanation)."""
    if setting == "cpu":
        return "cpu", "processor (chosen in settings)"
    if not os.path.exists(render_node):
        why = f"{render_node} is not in the container"
        return "cpu", f"processor, because {why}" if setting == "auto" else \
            f"processor: Intel graphics was chosen but {why}"
    try:
        res = run(vaapi_test_args(render_node), capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return "cpu", f"processor: the Intel graphics test could not run ({exc})"
    if res.returncode == 0:
        return "vaapi", f"Intel graphics (VAAPI on {render_node})"
    err = (res.stderr or "").strip().splitlines()
    return "cpu", f"processor: the Intel graphics test failed ({(err[-1] if err else 'no detail')[:160]})"
