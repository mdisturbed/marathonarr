import pytest

from mtn.config import channel_key, load_config, parse_channel_lines, state_dir_for


def test_lines_with_name_folder_and_number():
    specs, errs = parse_channel_lines(
        "Tulsa King = /library/TV/Tulsa King\n"
        "Movie Night = /library/Movies = 3105\n"
        "# a comment\n\n"
        "/library/archive/toons\n"
        "Odd = /library/a=b folder/\n")
    assert errs == []
    assert [(s.key, s.name, s.target, s.pinned_number) for s in specs] == [
        ("tulsa-king", "Tulsa King", "/library/TV/Tulsa King", None),
        ("movie-night", "Movie Night", "/library/Movies", 3105),
        ("toons", "toons", "/library/archive/toons", None),
        ("odd", "Odd", "/library/a=b folder", None),
    ]
    assert all(s.source == "folder" for s in specs)


def test_bad_lines_are_reported_not_fatal():
    specs, errs = parse_channel_lines(
        "Relative = library/TV\n"
        "Web = archive:collection:feature_films\n"
        "A = /x\nA = /y\n"
        "Zero = /z = 0\n")
    assert [s.name for s in specs] == ["A"]
    assert len(errs) == 4
    assert "full path" in errs[0] and "unknown source 'archive'" in errs[1]
    assert "more than once" in errs[2] and "1 or more" in errs[3]


def test_folder_prefix_is_accepted_for_future_sources():
    specs, errs = parse_channel_lines("Shows = folder:/library/TV")
    assert errs == [] and specs[0].target == "/library/TV"


def test_channel_key_is_url_safe_and_never_empty():
    assert channel_key("Tulsa King!") == "tulsa-king"
    assert channel_key("日本") .startswith("ch-")


def test_defaults(tmp_path):
    cfg, errs = load_config({}, tmp_path)
    assert errs == []
    assert (cfg.group, cfg.start_number, cfg.order, cfg.height) == ("Telecastarr", 3100, "episodes", 1080)
    assert (cfg.encoder, cfg.render_node, cfg.port, cfg.check_minutes) == ("auto", "/dev/dri/renderD128", 8800, 360)
    assert cfg.copy_when_matching is True and cfg.play_strm is True
    assert cfg.state_dir == tmp_path / "state"


def test_bad_values_fall_back_with_a_message(tmp_path):
    cfg, errs = load_config({"height": "480", "encoder": "nvenc", "order": "random",
                             "port": "80", "check_minutes": "x", "play_strm": "off"}, tmp_path)
    assert (cfg.height, cfg.encoder, cfg.order, cfg.port, cfg.check_minutes) == (1080, "auto", "episodes", 1024, 360)
    assert cfg.play_strm is False and len(errs) == 5


def test_needs_a_data_folder():
    with pytest.raises(ValueError):
        state_dir_for(None)
