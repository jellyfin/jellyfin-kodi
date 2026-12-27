# -*- coding: utf-8 -*-

from unittest.mock import MagicMock

import pytest

from jellyfin_kodi.objects import actions


class FakePlayUtils:
    """Stands in for PlayUtils, filling in PlaybackInfo like the real one."""

    def __init__(self, item, *args):
        self.item = item

    def get_sources(self):
        return [{"Container": self.item["Container"]}]

    def select_source(self, sources):
        self.item["PlaybackInfo"] = {
            "Path": "first-item-path",
            "Method": "DirectStream",
            "ServerAddress": "http://server",
            "Token": "token",
            "AudioStreamIndex": None,
        }
        return sources[0]

    def set_external_subs(self, source, listitem):
        pass


def _queued_path(monkeypatch, container):
    items = [
        {"Id": i, "Name": i, "UserData": {}, "Container": container}
        for i in ("first", "second")
    ]
    playlist = MagicMock()
    this = MagicMock()
    this.get_playlist.return_value = playlist

    monkeypatch.setattr(actions.playutils, "PlayUtils", FakePlayUtils)
    monkeypatch.setattr(actions.playutils, "set_properties", MagicMock())
    monkeypatch.setattr(actions, "xbmc", MagicMock())
    monkeypatch.setattr(actions, "xbmcgui", MagicMock())

    actions.Actions.play_playlist(this, {"Items": items})

    return playlist.add.call_args_list[1][0][0]


@pytest.mark.parametrize(
    "container,extension",
    [
        ("flac", "flac"),
        ("mp3", "mp3"),
        ("m4a,mp4", "m4a"),
        (None, "mp3"),
    ],
)
def test_queued_track_uses_source_container(monkeypatch, container, extension):
    path = _queued_path(monkeypatch, container)
    filename = path.split("?")[0]

    assert filename == "http://server/Audio/second/stream." + extension
