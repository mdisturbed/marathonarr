import os

import pytest

from mtn.sources.folder import (FolderError, episode_order, parse_name, read_nfo, read_strm, scan,
                                shuffle_order)


def touch(path, text=""):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


@pytest.mark.parametrize("stem,parent,grand,want", [
    ("Tulsa King - S01E02 - Center of the Universe", "Season 1", "Tulsa King",
     {"title": "Tulsa King", "season": 1, "episode": 2, "sub_title": "Center of the Universe"}),
    ("Tulsa.King.S02E10.1080p.WEB-DL.x264", "Season 02", "Tulsa King (2022)",
     {"title": "Tulsa King", "season": 2, "episode": 10}),
    ("S01E03", "Season 1", "Tulsa King (2022)",
     {"title": "Tulsa King", "season": 1, "episode": 3}),
    ("3x07 The Fight", "Season 3", "Show", {"title": "Show", "season": 3, "episode": 7, "sub_title": "The Fight"}),
    ("E05 Pilot", "Season 1", "My Show", {"title": "My Show", "season": 1, "episode": 5, "sub_title": "Pilot"}),
    ("Back to the Future (1985)", "Back to the Future (1985)", "Movies",
     {"title": "Back to the Future", "year": 1985}),
    ("The.General.1926.720p.BluRay", "Movies", "x", {"title": "The General", "year": 1926}),
    ("His Girl Friday [archive.org]", "movies", "archive", {"title": "His Girl Friday"}),
])
def test_parse_name(stem, parent, grand, want):
    assert parse_name(stem, parent, grand) == want


def test_episode_nfo_wins_over_the_file_name(tmp_path):
    nfo = touch(tmp_path / "x.nfo", """<?xml version="1.0" encoding="utf-8" standalone="yes"?>
<episodedetails><title>Center of the Universe</title><showtitle>Tulsa King</showtitle>
<season>1</season><episode>2</episode><plot>Dwight &amp; co.</plot></episodedetails>
https://www.thetvdb.com/?tab=episode""")
    assert read_nfo(nfo) == {"title": "Tulsa King", "sub_title": "Center of the Universe", "season": 1,
                             "episode": 2, "description": "Dwight & co."}


def test_movie_nfo(tmp_path):
    nfo = touch(tmp_path / "m.nfo", "<movie><title>The General</title><year>1926</year>"
                                    "<outline>A train.</outline></movie>")
    assert read_nfo(nfo) == {"title": "The General", "year": 1926, "description": "A train."}


def test_nfo_with_entities_or_garbage_is_ignored(tmp_path):
    bomb = touch(tmp_path / "b.nfo", '<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "aaaa">]>'
                                     "<movie><title>&a;</title></movie>")
    junk = touch(tmp_path / "j.nfo", "not xml at all")
    other = touch(tmp_path / "o.nfo", "<tvshow><title>x</title></tvshow>")
    assert read_nfo(bomb) == {} and read_nfo(junk) == {} and read_nfo(other) == {}
    assert read_nfo(tmp_path / "missing.nfo") == {}


def test_strm_only_takes_web_addresses(tmp_path):
    assert read_strm(touch(tmp_path / "a.strm", "\n# note\nhttps://archive.org/download/x/x.mp4\n")) == \
        "https://archive.org/download/x/x.mp4"
    assert read_strm(touch(tmp_path / "b.strm", "file:///etc/passwd")) is None
    assert read_strm(touch(tmp_path / "c.strm", "/mnt/user/data/x.mkv")) is None
    assert read_strm(touch(tmp_path / "d.strm", "")) is None


def make_show(root):
    show = root / "Tulsa King (2022)"
    touch(show / "tvshow.nfo", "<tvshow><title>Tulsa King</title></tvshow>")
    touch(show / "Season 2" / "Tulsa King - S02E01 - Back.mkv")
    touch(show / "Season 1" / "Tulsa King - S01E02 - Center of the Universe.mkv")
    touch(show / "Season 1" / "Tulsa King - S01E01 - Go West, Old Man.mkv")
    touch(show / "Season 1" / "Tulsa King - S01E01 - Go West, Old Man.nfo",
          "<episodedetails><title>Go West, Old Man</title><season>1</season><episode>1</episode>"
          "<plot>Dwight is sent to Tulsa.</plot></episodedetails>")
    touch(show / "Season 1" / "Tulsa King - S01E01 - Go West, Old Man-thumb.jpg")
    touch(show / "Season 00" / "Tulsa King - S00E01 - Inside the Series.mkv")
    touch(show / "Extras" / "Behind the scenes.mkv")
    touch(show / "Season 1" / "Tulsa King - S01E01-trailer.mkv")
    touch(show / "Season 1" / ".hidden.mkv")
    return show


def test_scan_a_series_folder(tmp_path):
    show = make_show(tmp_path)
    entries = episode_order(scan(show))
    assert [(e.season, e.episode) for e in entries] == [(1, 1), (1, 2), (2, 1), (0, 1)]
    first = entries[0]
    assert (first.title, first.sub_title, first.description) == \
        ("Tulsa King", "Go West, Old Man", "Dwight is sent to Tulsa.")
    assert first.kind == "file" and first.path == first.source_file and first.path.endswith(".mkv")
    assert len({e.item_id for e in entries}) == 4


def test_ids_stay_the_same_between_scans_and_ignore_the_mount_point(tmp_path):
    a = make_show(tmp_path / "one")
    b = make_show(tmp_path / "two")
    assert sorted(e.item_id for e in scan(a)) == sorted(e.item_id for e in scan(b))


def test_strm_files_are_items_unless_switched_off(tmp_path):
    root = tmp_path / "archive" / "movies"
    touch(root / "His Girl Friday (1940)" / "His Girl Friday (1940).strm", "https://archive.org/download/hgf/hgf.mp4")
    touch(root / "Bad (1950)" / "Bad (1950).strm", "rtmp://example/live")
    got = scan(root)
    assert [(e.kind, e.path, e.title, e.year) for e in got] == \
        [("url", "https://archive.org/download/hgf/hgf.mp4", "His Girl Friday", 1940)]
    assert got[0].source_file.endswith(".strm")
    assert scan(root, play_strm=False) == []


def test_missing_folder_is_a_clear_error(tmp_path):
    with pytest.raises(FolderError) as e:
        scan(tmp_path / "nope")
    assert "mapped into the Dispatcharr container" in str(e.value)


@pytest.mark.skipif(os.geteuid() == 0, reason="root can read anything")
def test_unreadable_folder_is_a_clear_error(tmp_path):
    d = tmp_path / "locked"
    d.mkdir()
    d.chmod(0)
    try:
        with pytest.raises(FolderError):
            scan(d)
    finally:
        d.chmod(0o755)


def test_shuffle_is_fixed_and_adding_a_file_does_not_reshuffle(tmp_path):
    for i in range(8):
        touch(tmp_path / f"Film {i} (19{50 + i}).mp4")
    before = [e.item_id for e in shuffle_order(scan(tmp_path), "movies")]
    assert before == [e.item_id for e in shuffle_order(scan(tmp_path), "movies")]
    assert before != [e.item_id for e in episode_order(scan(tmp_path))]
    touch(tmp_path / "Film 9 (1999).mp4")
    after = [e.item_id for e in shuffle_order(scan(tmp_path), "movies")]
    assert [i for i in after if i in before] == before


def test_movies_folder_sorts_by_name(tmp_path):
    for name in ("b film (1950).mp4", "A Film (1960).mp4", "Film 10 (1940).mp4", "Film 9 (1941).mp4"):
        touch(tmp_path / name)
    assert [e.title for e in episode_order(scan(tmp_path))] == ["A Film", "b film", "Film 9", "Film 10"]
