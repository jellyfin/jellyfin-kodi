# -*- coding: utf-8 -*-

import pytest

from jellyfin_kodi.playlists import Playlists


class FakePlayer(object):
    """xbmc.Player() stands between a conflict and a prompt, so tests drive it."""

    def __init__(self, playing=False):
        self.playing = playing

    def isPlaying(self):
        return self.playing


def make_playlists():
    """Playlists without __init__, which would need a server and the add-on settings."""
    playlists = Playlists.__new__(Playlists)
    playlists.direct_path = False
    playlists.overwrite = False
    playlists.remember_refused = False
    playlists.player = FakePlayer()
    playlists.server_address = "http://localhost:8096"
    playlists.conflicts = []

    return playlists


def song(item_id, name, artists=None, ticks=1200000000):
    return {
        "Id": item_id,
        "Name": name,
        "Type": "Audio",
        "MediaType": "Audio",
        "Artists": artists or [],
        "RunTimeTicks": ticks,
    }


def movie(item_id, name, ticks=72000000000):
    return {
        "Id": item_id,
        "Name": name,
        "Type": "Movie",
        "MediaType": "Video",
        "RunTimeTicks": ticks,
    }


@pytest.mark.parametrize(
    "playlist,items,expected",
    [
        ({"MediaType": "Audio"}, [song("1", "a"), song("2", "b")], "music"),
        ({"MediaType": "Video"}, [movie("1", "a")], "video"),
        ({"MediaType": "Audio"}, [song("1", "a"), movie("2", "b")], "mixed"),
        # Empty playlists fall back to how the server labels them.
        ({"MediaType": "Audio"}, [], "music"),
        ({"MediaType": "Video"}, [], "video"),
        ({}, [], "video"),
    ],
)
def test_get_media_type(playlist, items, expected):
    assert make_playlists().get_media_type(playlist, items) == expected


@pytest.mark.parametrize(
    "name,expected",
    [
        ("Road trip", "Road trip"),
        ("AC/DC", "AC_DC"),
        ('why: "this"?', "why_ _this__"),
        ("trailing dots...", "trailing dots"),
        ("  padded  ", "padded"),
        ("...", "playlist"),
        ("Ambiance été", "Ambiance été"),
    ],
)
def test_normalize_name(name, expected):
    assert make_playlists().normalize_name(name) == expected


def test_normalize_name_is_length_capped():
    assert len(make_playlists().normalize_name("x" * 500)) == 100


def test_get_playlist_path():
    playlists = make_playlists()
    first = playlists.get_playlist_path({"Id": "aaaa", "Name": "Mix"}, "music", set())

    # Kodi labels an m3u by its filename, so the filename is the playlist name.
    assert first == "music/Mix.m3u"

    # A second playlist of the same name must not overwrite the first.
    second = playlists.get_playlist_path(
        {"Id": "bbbbccccdddd", "Name": "Mix"}, "music", {first}
    )

    assert second == "music/Mix (bbbbcccc).m3u"


def test_build_playlist_preserves_order_and_uses_plugin_paths():
    playlists = make_playlists()
    items = [song("s1", "First", ["Band"]), song("s2", "Second")]

    assert playlists.build_playlist({"Id": "p", "Name": "Mix"}, items) == (
        "#EXTM3U\n"
        "#JELLYFIN-PLAYLIST:p\n"
        "#EXTINF:120,Band - First\n"
        "plugin://plugin.video.jellyfin/?id=s1&mode=play\n"
        "#EXTINF:120,Second\n"
        "plugin://plugin.video.jellyfin/?id=s2&mode=play\n"
    )


def test_build_playlist_empty():
    assert make_playlists().build_playlist({"Id": "p", "Name": "Mix"}, []) == (
        "#EXTM3U\n#JELLYFIN-PLAYLIST:p\n"
    )


def test_get_label_episode():
    episode = {
        "Id": "e1",
        "Name": "Pilot",
        "Type": "Episode",
        "MediaType": "Video",
        "SeriesName": "Show",
    }

    assert make_playlists().get_label(episode) == "Show - Pilot"


def test_get_runtime_without_duration():
    assert make_playlists().get_runtime({"Id": "1"}) == -1


def test_delete_playlists_only_touches_marked_files(monkeypatch):
    """The one piece of this that removes user files, so be explicit about the rule."""
    import jellyfin_kodi.playlists as module

    listings = {
        "music": ["Road trip.m3u", "my own mixtape.m3u", "notes.txt"],
        "video": ["Shorts.m3u", "jellyfin_view_abc.xsp"],
        "mixed": ["Everything.m3u"],
    }
    # "my own mixtape.m3u" is the user's, it carries no marker.
    ours = {
        "music/Road trip.m3u",
        "video/Shorts.m3u",
        "mixed/Everything.m3u",
    }

    def fake_listdir(path):
        for media in listings:
            if media in path:
                return [], listings[media]

        return [], []

    deleted = []
    monkeypatch.setattr(module.xbmcvfs, "listdir", fake_listdir)
    monkeypatch.setattr(module.xbmcvfs, "translatePath", lambda p: p)
    monkeypatch.setattr(module.xbmcvfs, "delete", lambda p: deleted.append(p))

    playlists = make_playlists()
    playlists.has_marker = lambda path: path in ours
    playlists.delete_playlists(keep={"music/Road trip.m3u"})

    assert deleted == [
        "special://profile/playlists/video/Shorts.m3u",
        "special://profile/playlists/mixed/Everything.m3u",
    ]


def test_has_marker(tmp_path, monkeypatch):
    import jellyfin_kodi.playlists as module

    monkeypatch.setattr(module.xbmcvfs, "translatePath", lambda p: str(tmp_path) + "/")

    ours = tmp_path / "ours.m3u"
    ours.write_text("#EXTM3U\n#JELLYFIN-PLAYLIST:abc\n", encoding="utf-8")

    theirs = tmp_path / "theirs.m3u"
    theirs.write_text("#EXTM3U\n#EXTINF:1,track\n/music/track.mp3\n", encoding="utf-8")

    playlists = make_playlists()

    assert playlists.has_marker("music/ours.m3u") is True
    assert playlists.has_marker("music/theirs.m3u") is False
    assert playlists.has_marker("music/absent.m3u") is False


def test_is_ours_leaves_an_existing_user_playlist_alone(tmp_path, monkeypatch):
    import jellyfin_kodi.playlists as module

    monkeypatch.setattr(module.xbmcvfs, "translatePath", lambda p: str(tmp_path) + "/")

    theirs = tmp_path / "Bowie.m3u"
    theirs.write_text("#EXTM3U\n", encoding="utf-8")

    playlists = make_playlists()

    assert playlists.is_ours("music/Bowie.m3u") is False
    # A name nobody has taken is free.
    assert playlists.is_ours("music/Eno.m3u") is True


def test_add_playlist_skips_a_taken_name(monkeypatch):
    import jellyfin_kodi.playlists as module

    monkeypatch.setattr(
        module.server, "get_playlist_items", lambda *args, **kwargs: [song("s1", "One")]
    )

    playlists = make_playlists()
    playlists.is_ours = lambda path: False
    playlists.may_overwrite = lambda path, playlist: False

    written = set()
    wrote = []
    playlists.write_playlist = lambda path, content: wrote.append(path)

    assert playlists.add_playlist({"Id": "p1", "Name": "Bowie"}, written) is None
    assert wrote == []


def conflicted(tmp_path, monkeypatch, body="#EXTM3U\n#EXTINF:1,t\n/t.mp3\n"):
    """A local playlist of the user's, sitting where a Jellyfin one wants to go."""
    import jellyfin_kodi.playlists as module

    monkeypatch.setattr(module.xbmcvfs, "translatePath", lambda p: str(tmp_path) + "/")
    (tmp_path / "Bowie.m3u").write_text(body, encoding="utf-8")

    return make_playlists()


def test_may_overwrite_automatically(tmp_path, monkeypatch):
    playlists = conflicted(tmp_path, monkeypatch)
    playlists.overwrite = True

    assert playlists.may_overwrite("music/Bowie.m3u", {"Name": "Bowie"}) is True


def test_may_overwrite_does_not_ask_during_playback(tmp_path, monkeypatch):
    import jellyfin_kodi.playlists as module

    playlists = conflicted(tmp_path, monkeypatch)
    playlists.player = FakePlayer(playing=True)

    asked = []
    monkeypatch.setattr(module, "dialog", lambda *a, **k: asked.append(a) or True)

    assert playlists.may_overwrite("music/Bowie.m3u", {"Name": "Bowie"}) is False
    assert asked == []


def test_may_overwrite_asks_and_takes_yes(tmp_path, monkeypatch):
    import jellyfin_kodi.playlists as module

    playlists = conflicted(tmp_path, monkeypatch)
    monkeypatch.setattr(module, "dialog", lambda *a, **k: True)

    assert playlists.may_overwrite("music/Bowie.m3u", {"Name": "Bowie"}) is True


def test_refusal_is_remembered_and_then_honoured(tmp_path, monkeypatch):
    import jellyfin_kodi.playlists as module

    playlists = conflicted(tmp_path, monkeypatch)
    playlists.remember_refused = True

    asks = []

    def fake_dialog(*args, **kwargs):
        asks.append(args)

        return False

    monkeypatch.setattr(module, "dialog", fake_dialog)

    assert playlists.may_overwrite("music/Bowie.m3u", {"Name": "Bowie"}) is False
    assert len(asks) == 1

    # The tag goes under the header, and the rest of the user's file survives.
    written = (tmp_path / "Bowie.m3u").read_text(encoding="utf-8")

    assert written == "#EXTM3U\n#JELLYFIN-SKIP-OVERWRITE\n#EXTINF:1,t\n/t.mp3\n"

    # Asked once, not again.
    assert playlists.may_overwrite("music/Bowie.m3u", {"Name": "Bowie"}) is False
    assert len(asks) == 1


def test_refusal_is_not_remembered_when_the_setting_is_off(tmp_path, monkeypatch):
    import jellyfin_kodi.playlists as module

    playlists = conflicted(tmp_path, monkeypatch)
    asks = []
    monkeypatch.setattr(
        module, "dialog", lambda *a, **k: asks.append(a) and False or False
    )

    assert playlists.may_overwrite("music/Bowie.m3u", {"Name": "Bowie"}) is False
    assert playlists.may_overwrite("music/Bowie.m3u", {"Name": "Bowie"}) is False
    assert len(asks) == 2
    assert "SKIP-OVERWRITE" not in (tmp_path / "Bowie.m3u").read_text(encoding="utf-8")


def test_an_existing_tag_is_ignored_when_the_setting_is_off(tmp_path, monkeypatch):
    import jellyfin_kodi.playlists as module

    playlists = conflicted(
        tmp_path, monkeypatch, body="#EXTM3U\n#JELLYFIN-SKIP-OVERWRITE\n/t.mp3\n"
    )
    monkeypatch.setattr(module, "dialog", lambda *a, **k: True)

    assert playlists.may_overwrite("music/Bowie.m3u", {"Name": "Bowie"}) is True

    # And with automatic overwriting on, the tag does not hold it back either.
    playlists.overwrite = True

    assert playlists.may_overwrite("music/Bowie.m3u", {"Name": "Bowie"}) is True


def test_a_tagged_playlist_is_still_not_ours(tmp_path, monkeypatch):
    playlists = conflicted(
        tmp_path, monkeypatch, body="#EXTM3U\n#JELLYFIN-SKIP-OVERWRITE\n/t.mp3\n"
    )

    assert playlists.is_ours("music/Bowie.m3u") is False


def test_get_playlists_raises_when_the_server_does_not_answer(monkeypatch):
    import jellyfin_kodi.downloader as downloader

    # A 500 comes back from the http layer as None.
    monkeypatch.setattr(downloader, "_get", lambda *args, **kwargs: None)

    with pytest.raises(RuntimeError):
        downloader.get_playlists()


def synced(playlists, monkeypatch, answer=False, clock=None, listing=None):
    """Run sync_playlists over one Jellyfin playlist, Bowie, and record what it did."""
    import jellyfin_kodi.playlists as module

    calls = {"deleted": [], "written": [], "notified": 0, "asked": 0}

    def fake_dialog(kind, *args, **kwargs):
        if kind == "notification":
            calls["notified"] += 1

            return None

        calls["asked"] += 1

        if clock:
            clock.now += 60

        return answer

    monkeypatch.setattr(module, "settings", lambda *args, **kwargs: True)
    monkeypatch.setattr(module, "translate", lambda *args: "{0}")
    monkeypatch.setattr(module, "dialog", fake_dialog)
    monkeypatch.setattr(
        module.server,
        "get_playlists",
        listing or (lambda: [{"Id": "p1", "Name": "Bowie"}]),
    )
    monkeypatch.setattr(
        module.server, "get_playlist_items", lambda *args, **kwargs: [song("s1", "One")]
    )
    playlists.delete_playlists = lambda keep=None: calls["deleted"].append(keep)
    playlists.write_playlist = lambda path, content: calls["written"].append(path)

    playlists.sync_playlists()

    return calls


def test_a_failed_listing_deletes_nothing(monkeypatch):
    def unreachable():
        raise ConnectionError("server unreachable")

    calls = synced(make_playlists(), monkeypatch, listing=unreachable)

    assert calls["deleted"] == []


def test_a_new_refusal_is_notified(tmp_path, monkeypatch):
    playlists = conflicted(tmp_path, monkeypatch)
    calls = synced(playlists, monkeypatch, answer=False)

    assert calls["asked"] == 1
    assert calls["notified"] == 1
    assert calls["written"] == []


def test_a_remembered_refusal_is_not_notified(tmp_path, monkeypatch):
    playlists = conflicted(
        tmp_path, monkeypatch, body="#EXTM3U\n#JELLYFIN-SKIP-OVERWRITE\n/t.mp3\n"
    )
    playlists.remember_refused = True
    calls = synced(playlists, monkeypatch)

    assert calls["asked"] == 0
    assert calls["notified"] == 0


def test_a_skip_during_playback_is_not_notified(tmp_path, monkeypatch):
    playlists = conflicted(tmp_path, monkeypatch)
    playlists.player = FakePlayer(playing=True)
    calls = synced(playlists, monkeypatch)

    assert calls["asked"] == 0
    assert calls["notified"] == 0


class FakeClock(object):
    now = 1000.0

    def monotonic(self):
        return self.now


def test_an_unanswered_prompt_is_not_remembered(tmp_path, monkeypatch):
    import jellyfin_kodi.playlists as module

    clock = FakeClock()
    monkeypatch.setattr(module, "time", clock)

    playlists = conflicted(tmp_path, monkeypatch)
    playlists.remember_refused = True

    assert synced(playlists, monkeypatch, clock=clock)["asked"] == 1
    assert "SKIP-OVERWRITE" not in (tmp_path / "Bowie.m3u").read_text(encoding="utf-8")

    # So the next sync asks again.
    playlists.conflicts = []

    assert synced(playlists, monkeypatch, clock=clock)["asked"] == 1
