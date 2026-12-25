"""Checks that this container can reach the public domain sources and play from them.

    python3 telecastarr/mtn/check.py            the four sources
    python3 telecastarr/mtn/check.py "nasa: apollo" "archive: collection:prelinger"

For each one it runs a search, reads two videos' records, measures them with ffprobe and plays a
few seconds with the plugin's own ffmpeg command. It touches no settings, channels or files.
"""
from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path

if __package__ in (None, ""):                       # run as a script
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from mtn import VERSION                                             # noqa: E402
from mtn.encode import channel_format, direct_args, item_plan        # noqa: E402
from mtn.probe import URL_TIMEOUT, ProbeError, parse_probe, probe_args   # noqa: E402
from mtn.rules import RuleError, parse_target                        # noqa: E402
from mtn.schedule import Item                                        # noqa: E402
from mtn.sources import openimages, public                           # noqa: E402
from mtn.sources.web import Cache, SourceError, Web                  # noqa: E402

DEFAULT = ("archive: collection:Film_Noir", "nasa: apollo", "openimages: newsreels", "loc:")
AGENT = f"Telecastarr/{VERSION} (+https://github.com/mdisturbed/telecastarr)"
SECONDS = 5


def candidates(web, rule):
    if rule.source == "openimages":                 # one page, not the whole set
        recs, _, _, _ = openimages.parse_page(web.get(openimages._first(openimages.set_for(rule.target))))
        return recs
    return public.SOURCES[rule.source].pool(web, rule.target, rule.filters)


def play(entry, run=subprocess.run) -> str:
    """Measure one video and play a few seconds from its middle. Returns a line about it."""
    res = run(probe_args(entry.path, True, AGENT), capture_output=True, text=True, timeout=URL_TIMEOUT)
    if res.returncode != 0:
        raise ProbeError(f"ffprobe: {(res.stderr or 'no detail').strip().splitlines()[-1][:200]}")
    pr = parse_probe(res.stdout)
    item = Item(entry.item_id, entry.title, "", pr.duration, entry.path, kind="url", sig=pr.sig,
                has_audio=pr.has_audio)
    fmt = channel_format([item]) or ("h264", "aac")
    plan = item_plan(item, fmt)
    started = time.monotonic()
    out = run(direct_args(entry.path, is_url=True, offset=pr.duration / 2, plan=plan, encoder="cpu",
                          render_node="", ts_offset=0.0, user_agent=AGENT, length=SECONDS, burst=SECONDS),
              capture_output=True, timeout=120)
    took = time.monotonic() - started
    if out.returncode != 0 or len(out.stdout) < 10_000:
        err = (out.stderr or b"").decode("utf-8", "replace").strip().splitlines()
        raise ProbeError(f"ffmpeg: {(err[-1] if err else 'no video came out')[:200]}")
    how = "as it is" if plan["video"] == "copy" and plan["audio"] != "convert" else "with a part converted"
    return (f"plays {how} ({pr.vcodec} {pr.width}x{pr.height}, {pr.acodec or 'no sound'}, "
            f"{pr.duration / 60:.0f} min), started in {took:.1f} s")


def check(text: str, web, run=subprocess.run, say=print) -> bool:
    say(f"\n{text}")
    try:
        rule = parse_target(text)
        if rule.source not in public.SOURCES:
            raise RuleError("this check is for archive:, nasa:, openimages: and loc: lines")
        cands = candidates(web, rule)
        say(f"  search: {len(cands)} video(s) or item(s) read")
        good, last = 0, "nothing matched"
        for c in cands[:6]:
            if good >= 2:
                break
            for entry, _ in public.SOURCES[rule.source].expand(web, c)[:1]:
                try:
                    say(f"  {entry.title[:60]}: {play(entry, run)}")
                    good += 1
                except (ProbeError, subprocess.TimeoutExpired, OSError) as exc:
                    last = f"{entry.title[:60]}: {exc}"
                    say(f"  {last}")
        say("  OK" if good else f"  FAILED: {last}")
        return good > 0
    except (RuleError, SourceError) as exc:
        say(f"  FAILED: {exc}")
        return False


def main(argv) -> int:
    web = Web(Cache(None), AGENT)
    results = [check(t, web) for t in (argv[1:] or DEFAULT)]
    print(f"\n{sum(results)} of {len(results)} passed (Telecastarr {VERSION}).")
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
