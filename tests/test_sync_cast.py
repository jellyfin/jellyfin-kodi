# -*- coding: utf-8 -*-
import sqlite3
from pathlib import Path
from unittest.mock import Mock
from xml.etree import ElementTree

import pytest

from jellyfin_kodi.helper import api
from jellyfin_kodi.objects.kodi.kodi import Kodi


def test_sync_cast_setting_presets(monkeypatch):
    root = Path(__file__).resolve().parents[1]
    setting = ElementTree.parse(root / "resources/settings.xml").find(
        ".//category[@id='sync']//setting[@id='syncCastLimit']"
    )
    assert setting.findtext("default") == "-1"
    presets = [o.text for o in setting.findall("./constraints/options/option")]
    assert presets == ["0", "5", "10", "25", "50", "-1"]
    people = [person(str(i)) for i in range(60)]
    helper = api.API.__new__(api.API)
    for value in presets:
        monkeypatch.setattr(api, "settings", {"syncCastLimit": value}.__getitem__)
        expected = people if value == "-1" else people[: int(value)]
        assert helper.get_sync_people(people) == expected


@pytest.mark.parametrize(
    "limit,expected",
    [
        ("0", ["Director", "Writer"]),
        (1, ["Guest", "Director", "Writer"]),
        ("2", ["Guest", "Director", "Lead", "Writer"]),
        ("-1", ["Guest", "Director", "Lead", "Extra", "Writer"]),
    ],
)
def test_sync_cast_filters_before_loading_artwork(monkeypatch, limit, expected):
    settings = {"syncCastLimit": limit}
    monkeypatch.setattr(api, "settings", settings.__getitem__)
    helper = api.API.__new__(api.API)
    artwork = Mock(side_effect=lambda person_id, *args: "art:" + person_id)
    monkeypatch.setattr(helper, "get_artwork", artwork)
    people = [
        {"Id": name, "Name": name, "Type": kind, "PrimaryImageTag": "tag"}
        for name, kind in [
            ("Guest", "GuestStar"),
            ("Director", "Director"),
            ("Lead", "Actor"),
            ("Extra", "Actor"),
            ("Writer", "Writer"),
        ]
    ]

    synced = helper.get_sync_people(people)

    assert [person["Name"] for person in synced] == expected
    assert [person["imageurl"] for person in synced] == ["art:" + n for n in expected]
    assert sorted(call[0][0] for call in artwork.call_args_list) == sorted(expected)


@pytest.fixture
def kodi():
    db = sqlite3.connect(":memory:")
    try:
        db.executescript(
            """
            CREATE TABLE actor (actor_id INTEGER PRIMARY KEY, name TEXT UNIQUE);
            CREATE TABLE actor_link (
                actor_id INTEGER, media_id INTEGER, media_type TEXT,
                role TEXT, cast_order INTEGER,
                UNIQUE(actor_id, media_id, media_type, role)
            );
            CREATE TABLE director_link (
                actor_id INTEGER, media_id INTEGER, media_type TEXT,
                UNIQUE(actor_id, media_id, media_type)
            );
            CREATE TABLE writer_link (
                actor_id INTEGER, media_id INTEGER, media_type TEXT,
                UNIQUE(actor_id, media_id, media_type)
            );
            """
        )
        instance = Kodi.__new__(Kodi)
        instance.cursor = db.cursor()
        Kodi.__init__(instance)
        yield instance
    finally:
        db.close()


def person(name, kind="Actor", role=None):
    return {"Name": name, "Type": kind, "Role": role, "imageurl": None}


def cast(kodi, media_id, media_type):
    return kodi.cursor.execute(
        """SELECT name, role, cast_order FROM actor_link JOIN actor USING (actor_id)
           WHERE media_id = ? AND media_type = ? ORDER BY cast_order""",
        (media_id, media_type),
    ).fetchall()


@pytest.mark.parametrize("kind", ["movie", "episode", "tvshow"])
def test_resync_replaces_only_current_cast(kodi, kind):
    other_kind = "episode" if kind == "movie" else "movie"
    original = [
        person("Lead", role="Old role"),
        person("Guest", "GuestStar", "Visitor"),
        person("Director", "Director"),
        person("Writer", "Writer"),
    ]
    for media_id, media_type in [(1, kind), (2, kind), (1, other_kind)]:
        kodi.add_people(original, media_id, media_type)

    kodi.add_people([person("Lead", role="New role")], 1, kind)
    assert cast(kodi, 1, kind) == [("Lead", "New role", 1)]

    kodi.add_people([], 1, kind)
    assert cast(kodi, 1, kind) == []
    unchanged = [("Lead", "Old role", 1), ("Guest", "Visitor", 2)]
    assert cast(kodi, 2, kind) == unchanged
    assert cast(kodi, 1, other_kind) == unchanged
    for table, name in [("director_link", "Director"), ("writer_link", "Writer")]:
        crew = kodi.cursor.execute(
            "SELECT name FROM {} JOIN actor USING (actor_id) "
            "WHERE media_id = 1 AND media_type = ?".format(table),
            (kind,),
        ).fetchall()
        assert crew == [(name,)]


def test_musicvideo_artist_links_remain_additive(kodi):
    first = person("First", "Artist")
    second = person("Second", "Artist")
    kodi.add_people([first, second], 1, "musicvideo")
    kodi.add_people([second], 1, "musicvideo")
    assert sorted(row[0] for row in cast(kodi, 1, "musicvideo")) == ["First", "Second"]
