"""Plays public domain channels for real: ffprobe and ffmpeg read small videos over HTTP from a
local web server standing in for the sources' download hosts."""
import re
import subprocess
import threading
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

import pytest
from fakes import fake_models
from media import HAVE_FFMPEG, make_clip, probe_streams
from mtn import check
from mtn.config import load_config
from mtn.dispatcharr import Adapter
from mtn.playout import PlayoutServer
from mtn.service import apply_channels, playout_settings, refresh_once, status_text
from mtn.sources import archive, loc, nasa, openimages
from mtn.state import Store
from test_web_sources import NOON, client
from web_fakes import Sites

pytestmark = pytest.mark.skipif(not HAVE_FFMPEG, reason="ffmpeg not installed")


class Ranged(SimpleHTTPRequestHandler):
    """Serves files with byte ranges, as the real hosts do, and notes who asked."""
    agents: list = []

    def log_message(self, *a):
        pass

    def do_GET(self):
        self.agents.append(self.headers.get("User-Agent"))
        try:
            data = open(self.translate_path(self.path), "rb").read()
        except OSError:
            return self.send_error(404)
        m = re.match(r"bytes=(\d+)-(\d*)", self.headers.get("Range") or "")
        a, b = (int(m[1]), int(m[2] or len(data) - 1)) if m else (0, len(data) - 1)
        self.send_response(206 if m else 200)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(b - a + 1))
        if m:
            self.send_header("Content-Range", f"bytes {a}-{b}/{len(data)}")
        self.end_headers()
        try:
            self.wfile.write(data[a:b + 1])
        except OSError:
            pass


@pytest.fixture
def host(tmp_path, monkeypatch):
    root = tmp_path / "www"
    make_clip(root / "hgf dl.mp4", 4, "640x480")                               # plays as it is
    make_clip(root / "sintel.mp4", 3, "320x240", acodec="mp3")                 # another audio codec
    make_clip(root / "silent.mp4", 3, "640x480", audio=False)                  # a silent film
    make_clip(root / "worden.mp4", 3, "640x360")
    make_clip(root / "news.webm", 3, "320x240", vcodec="libvpx", acodec="libvorbis")
    srv = ThreadingHTTPServer(("127.0.0.1", 0), partial(Ranged, directory=str(root)))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"

    def media_url(url, hosts):
        for word, name in (("his_girl", "hgf%20dl.mp4"), ("sintel", "sintel.mp4"), ("mbrs", "silent.mp4"),
                           ("images-assets", "worden.mp4"), ("webm", "news.webm"), ("1480524", "worden.mp4")):
            if word in str(url):
                return f"{base}/{name}?{abs(hash(url))}"
        return None
    for mod in (archive, loc, nasa, openimages):
        monkeypatch.setattr(mod, "media_url", media_url)
    yield base
    srv.shutdown()


def tune(cfg, store, key, tmp_path, seconds):
    """What a viewer gets from a channel: the plugin's own server, read by ffmpeg."""
    st = store.read()
    srv = PlayoutServer(store.read, lambda: dict(playout_settings(cfg, st), encoder="cpu"), 0, tmp_path / "work",
                        clock=lambda: NOON + 0.5)
    srv.bind()
    stop, out = threading.Event(), tmp_path / f"{key}.ts"
    t = threading.Thread(target=srv.serve_until, args=(stop,), kwargs={"poll": 0.1})
    t.start()
    try:
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", f"http://127.0.0.1:{srv.port}/ch/{key}", "-t", str(seconds),
                        "-map", "0", "-c", "copy", str(out)], check=True, timeout=60)
    finally:
        stop.set()
        t.join()
        srv.close()
    return out


def frames(path):
    res = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-count_frames", "-show_entries",
                          "stream=nb_read_frames", "-of", "csv=p=0", str(path)], capture_output=True, text=True)
    return int(res.stdout.split()[0].strip(","))


def test_channels_play_from_the_web(tmp_path, host):
    cfg, errs = load_config({"channels": "Films = archive: x; not match sex, bonanza; order title\nSilents = loc:\n"
                                         "Space = nasa: apollo\nNews = openimages: newsreels",
                             "head_start": 30}, tmp_path / "data")
    store, ad = Store(cfg.state_dir), Adapter(fake_models())
    assert apply_channels(cfg, errs, store, ad, clock=lambda: NOON)[1] == []
    rep = refresh_once(cfg, store, ad, clock=lambda: NOON, web=client())
    assert rep.problem is None and not any("skipped" in m for m in rep.per_channel.values()), rep.per_channel
    st = store.read()
    assert [i.title for i in st.channel("films").items] == ["His Girl Friday", "Sintel"]
    assert "played as is" in status_text(cfg, store, clock=lambda: NOON)
    for key in ("films", "silents", "space", "news"):
        out = tune(cfg, store, key, tmp_path, 8)
        kinds = {s["codec_type"]: s["codec_name"] for s in probe_streams(out)["streams"]}
        assert kinds["video"] == "h264" and kinds["audio"] in ("aac", "mp3"), key    # sound on silent films too
        assert frames(out) > 150, key                                               # past the first video
    assert any((a or "").startswith("Telecastarr/") for a in Ranged.agents)


def test_the_live_check_reports_each_source(host):
    said = []
    for line in check.DEFAULT:
        assert check.check(line, client(), say=said.append), "\n".join(said)
    text = "\n".join(said)
    assert "plays as it is (h264 640x480, aac" in text and "no sound" in text
    sites = Sites()
    sites.down["www.loc.gov"] = (503, {}, b"")
    assert not check.check("loc:", client(sites), say=said.append)
    assert "FAILED: www.loc.gov could not be reached (it answered 503)" in said[-1]
