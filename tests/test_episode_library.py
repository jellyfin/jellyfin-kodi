from unittest.mock import Mock, call

import pytest

from jellyfin_kodi import database
from jellyfin_kodi.helper import api, utils, wrapper
from jellyfin_kodi.objects import TVShows


def episode(item_id):
    return {
        "Id": item_id,
        "Name": item_id,
        "SeriesId": "series",
        "Path": "/media/Episode.mkv",
        "DateCreated": "2024-01-01T00:00:00Z",
        "UserData": {},
    }


@pytest.fixture
def shows(monkeypatch, tmp_path):
    config = tmp_path / "data.json"
    config.write_text('{"Servers": [{}]}', encoding="utf-8")
    monkeypatch.setattr(api.xbmcvfs, "translatePath", lambda path: str(config))
    monkeypatch.setattr(api, "settings", lambda key: None)
    monitor = Mock()
    monitor.waitForAbort.return_value = False
    monkeypatch.setattr(wrapper.xbmc, "Monitor", lambda: monitor)
    monkeypatch.setattr(wrapper, "window", lambda key: key == "jellyfin_online.bool")
    monkeypatch.setattr(database, "get_sync", lambda: {"Whitelist": ["a", "Mixed:b"]})

    server = Mock()
    server.auth.get_server_info.return_value = {"address": "http://jellyfin"}
    video = Mock()
    video.cursor.fetchall.return_value = []
    video.cursor.fetchone.return_value = (7,)
    handler = TVShows(server, Mock(), video, direct_path=False)
    handler.jellyfin_db = Mock()
    mappings = {"series": (1,), "old": (2, 3, 4)}
    handler.jellyfin_db.get_item_by_id.side_effect = mappings.get
    handler.update_file = Mock()
    return handler


def test_new_episodes_look_up_each_library_once(shows):
    ancestors = shows.server.jellyfin.get_ancestors
    libraries = {"first": "a", "second": "b", "excluded": "c"}
    ancestors.side_effect = lambda item_id: [{"Id": libraries[item_id]}]

    for item_id in libraries:
        shows.episode(episode(item_id))

    assert [args[1] for args, _ in shows.update_file.call_args_list] == [
        "plugin://plugin.video.jellyfin/a/series/?filename=Episode.mkv&id=first&dbid=8&mode=play",
        "plugin://plugin.video.jellyfin/b/series/?filename=Episode.mkv&id=second&dbid=8&mode=play",
    ]
    assert ancestors.call_args_list == [call("first"), call("second"), call("excluded")]


def test_existing_episode_still_resolves_the_library(shows):
    shows.server.jellyfin.get_ancestors.return_value = [{"Id": "b"}]
    shows.episode(episode("old"))
    assert shows.update_file.call_args[0][1] == (
        "plugin://plugin.video.jellyfin/b/series/?filename=Episode.mkv&id=old&dbid=2&mode=play"
    )
    shows.server.jellyfin.get_ancestors.assert_called_once_with("old")


def test_caller_supplied_library_needs_no_lookup(shows):
    shows.library = {"Id": "a"}
    shows.episode(episode("new"))
    filename = shows.update_file.call_args[0][1]
    assert filename.startswith("plugin://plugin.video.jellyfin/a/series/")
    shows.server.jellyfin.get_ancestors.assert_not_called()


def test_native_episode_keeps_its_filename(shows, monkeypatch):
    shows.direct_path = True
    monkeypatch.setattr(utils, "window", lambda *args: False)
    item = episode("native")
    monkeypatch.setattr(utils.xbmcvfs, "exists", lambda path: path == item["Path"])
    shows.server.jellyfin.get_ancestors.return_value = [{"Id": "a"}]
    shows.episode(item)
    assert shows.update_file.call_args[0][1] == "Episode.mkv"
    shows.server.jellyfin.get_ancestors.assert_called_once_with("native")


def test_failed_lookup_does_not_create_an_episode(shows):
    shows.server.jellyfin.get_ancestors.side_effect = TimeoutError
    with pytest.raises(TimeoutError):
        shows.episode(episode("missing"))
    shows.jellyfin_db.add_reference.assert_not_called()
    shows.update_file.assert_not_called()
