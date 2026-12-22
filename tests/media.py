"""Tiny real media files made with ffmpeg, for tests that play video."""
import shutil
import subprocess
from pathlib import Path

HAVE_FFMPEG = bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))


def make_clip(path, seconds=2.0, size="320x240", vcodec="libx264", audio=True, rate=25,
              acodec="aac"):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    args = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
            "-f", "lavfi", "-i", f"testsrc2=size={size}:rate={rate}:duration={seconds}"]
    if audio:
        args += ["-f", "lavfi", "-i", f"sine=frequency=440:sample_rate=44100:duration={seconds}"]
    args += ["-c:v", vcodec, "-pix_fmt", "yuv420p"]
    if vcodec == "libx264":
        args += ["-preset", "ultrafast", "-g", str(rate)]
    if audio:
        args += ["-c:a", acodec, "-ac", "1"]
    args += ["-shortest", str(path)]
    subprocess.run(args, check=True)
    return path


def probe_streams(path):
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries",
                          "format=duration:stream=codec_type,codec_name,width,height",
                          "-of", "json", str(path)], capture_output=True, text=True, check=True)
    import json
    return json.loads(out.stdout)
