import json
import logging
import threading
from pathlib import Path

import mtn
import plugin as plugin_module
from fakes import fake_models
from mtn.dispatcharr import Adapter
from plugin import Plugin
from test_service import cfg_lines, fake_run, library

ROOT = Path(__file__).resolve().parents[1] / "telecastarr"


def make(tmp_path, channels=None):
    library(tmp_path)
    models = fake_models()
    p = Plugin()
    p._adapter_factory = lambda: Adapter(models)
    queued = []
    ctx = {"settings": {"channels": channels if channels is not None else cfg_lines(tmp_path)},
           "code_dir": str(ROOT), "data_dir": str(tmp_path / "data"),
           "logger": logging.getLogger("test"), "report_progress": lambda pct, msg: None,
           "dispatch_task": lambda action, params: queued.append(action)}
    return p, ctx, models, queued


def test_manifest_matches_the_plugin_class():
    man = json.loads((ROOT / "plugin.json").read_text())
    assert man["manifest_version"] == 2
    assert (man["name"], man["version"]) == (Plugin.name, Plugin.version) == ("Telecastarr", mtn.VERSION)
    assert man["fields"] == Plugin.fields and man["actions"] == Plugin.actions
    assert man["capabilities"] == Plugin.capabilities
    assert man["min_dispatcharr_version"] == "v0.34.0" and man["license"] == "MIT"


def test_capabilities_are_exactly_what_version_one_uses():
    assert set(Plugin.capabilities) == {"persistent_service", "network_listener", "subprocess",
                                        "outbound_network", "background_tasks"}
    assert "filesystem_write" not in Plugin.capabilities         # writes stay in data_dir
    assert "external_dependencies" not in Plugin.capabilities    # nothing installed or bundled


def test_every_action_is_declared_and_remove_asks_first():
    by_id = {a["id"]: a for a in Plugin.actions}
    assert list(by_id) == ["preview", "apply", "refresh", "status", "remove"]
    assert by_id["refresh"]["async"] is True
    assert by_id["remove"]["confirm"]["required"] is True
    assert "not touched" in by_id["remove"]["confirm"]["message"]


def test_fields_and_defaults():
    by_id = {f["id"]: f for f in Plugin.fields if f["type"] != "info"}
    assert set(by_id) == {"channels", "order", "group", "start_number", "height", "encoder",
                          "copy_when_matching", "play_strm", "check_minutes", "render_node", "port",
                          "library_folders", "time_zone", "day_start", "playback", "channel_logos",
                          "head_start", "web_items"}
    assert by_id["playback"]["default"] == "direct"
    assert by_id["head_start"]["default"] == 30 and by_id["web_items"]["default"] == 20
    assert by_id["day_start"]["default"] == "05:00" and by_id["time_zone"]["default"] == ""
    assert (by_id["group"]["default"], by_id["start_number"]["default"], by_id["port"]["default"]) == \
        ("Telecastarr", 3100, 8800)
    assert (by_id["height"]["default"], by_id["encoder"]["default"], by_id["order"]["default"]) == \
        ("1080", "auto", "episodes")
    assert by_id["play_strm"]["default"] is True and by_id["copy_when_matching"]["default"] is True
    for f in Plugin.fields:
        assert f["type"] in {"string", "text", "number", "boolean", "select", "info"}


def test_preview_apply_status_and_remove(tmp_path):
    p, ctx, m, queued = make(tmp_path)
    r = p.run("preview", {}, ctx)
    assert r["status"] == "ok" and "Tulsa King would get channel 3100" in r["message"]
    assert m.Channel.objects.all().count() == 0
    r = p.run("apply", {}, ctx)
    assert r["status"] == "ok" and "A scan has started" in r["message"] and queued == ["refresh"]
    assert m.Channel.objects.all().count() == 2
    r = p.run("status", {}, ctx)
    assert r["status"] == "ok" and "Tulsa King, channel 3100: 0 item(s)" in r["message"]
    r = p.run("remove", {}, ctx)
    assert r["status"] == "ok" and r["_dispatcharr"] == {"refresh": "ui"}
    assert m.Channel.objects.all().count() == 0


def test_refresh_runs_and_reports(tmp_path, monkeypatch):
    p, ctx, m, _ = make(tmp_path)
    assert p.run("refresh", {}, ctx)["message"] == "Nothing is set up yet. Press Apply first."
    p.run("apply", {}, ctx)
    import mtn.service as svc
    real = svc.refresh_once
    monkeypatch.setattr(plugin_module, "refresh_once",
                        lambda cfg, store, adapter, **kw: real(cfg, store, adapter, run=fake_run(), **kw))
    r = p.run("refresh", {}, ctx)
    assert r["status"] == "ok" and "Tulsa King: 3 item(s)" in r["message"]


def test_apply_without_a_task_queue_says_to_press_rescan(tmp_path):
    p, ctx, _, _ = make(tmp_path)
    del ctx["dispatch_task"]
    assert "Press Rescan" in p.run("apply", {}, ctx)["message"]


def test_errors_are_reported_not_raised(tmp_path):
    p, ctx, _, _ = make(tmp_path)
    assert p.run("dance", {}, ctx)["status"] == "error"
    p._adapter_factory = lambda: (_ for _ in ()).throw(RuntimeError("db down"))
    r = p.run("apply", {}, ctx)
    assert r["status"] == "error" and "db down" in r["message"]
    ctx["data_dir"] = None
    assert "data folder" in p.run("status", {}, ctx)["message"]


def test_constructing_the_plugin_starts_nothing():
    before = threading.active_count()
    Plugin()
    assert threading.active_count() == before


def test_leader_hook_starts_one_named_service(tmp_path):
    started = {}
    ctx = {"get_settings": lambda: {}, "dispatch_scheduled_task": lambda *a: None,
           "data_dir": str(tmp_path), "logger": logging.getLogger("t"),
           "start_service": lambda target, name=None: started.update(target=target, name=name)}
    Plugin().on_leader_acquired(ctx)
    assert started["name"] == "telecastarr" and callable(started["target"])
    stop = threading.Event()
    stop.set()
    started["target"](stop)                       # returns at once when told to stop
