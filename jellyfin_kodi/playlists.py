# -*- coding: utf-8 -*-

#################################################################################################

import os
import re
import time
from urllib.parse import urlencode

import xbmc
import xbmcvfs

from . import downloader as server
from .helper import api, settings, translate, dialog
from .jellyfin import Jellyfin
from .helper import LazyLogger

#################################################################################################

LOG = LazyLogger(__name__)

# Kodi's music and video playlist windows each list their own folder plus mixed/,
# so a playlist holding both kinds belongs there. Default server only, like the
# rest of the add-on.
PLAYLIST_PATHS = {
    "music": "special://profile/playlists/music/",
    "video": "special://profile/playlists/video/",
    "mixed": "special://profile/playlists/mixed/",
}
MEDIA_TYPES = {"Audio": "music", "Video": "video"}
# Kodi labels an m3u by its filename and has no display name field, so the file is
# named after the playlist and says it is ours from the inside. PlayListM3U.cpp
# drops any # line that is not one of its own markers, so both of these are safe.
MARKER = "#JELLYFIN-PLAYLIST:"
REFUSED_MARKER = "#JELLYFIN-SKIP-OVERWRITE"
MARKER_SEARCH_LINES = 2
# An unanswered prompt would hold the library thread.
PROMPT_TIMEOUT = 60000
# Reserved on Windows, replaced rather than dropped so names stay readable.
ILLEGAL_CHARACTERS = re.compile(r'[\\/:*?"<>|\x00-\x1f]')
FILENAME_LIMIT = 100
# An m3u directive is a single line, a name holding a line break would split it.
LINE_BREAKS = re.compile(r"[\r\n]+")

#################################################################################################


class Playlists(object):
    """Mirror the server's playlists into Kodi's own playlist folders as m3u files.

    m3u rather than xsp: a smart playlist is a set of rules, it cannot express an
    arbitrary list of items in a given order.

    A rename on the server renames the file, so every sync rewrites the full set
    and drops any of our files the run did not write. A file sitting where a
    playlist wants to go, without the marker, belongs to the user.
    """

    def __init__(self):

        self.server = Jellyfin()
        self.direct_path = settings("useDirectPaths") == "1"
        self.overwrite = settings("overwriteLocalPlaylists.bool")
        self.remember_refused = settings("rememberRefusedOverwrites.bool")
        self.player = xbmc.Player()
        self.server_address = None
        # Names of the playlists the user was asked about this run and that
        # were left alone.
        self.conflicts = []

    def sync_playlists(self):
        """Entry point. Never raises, a failed playlist sync must not abort a library sync."""
        try:
            if not settings("syncPlaylists.bool"):
                self.delete_playlists()

                return

            if self.direct_path:
                self.server_address = self.server.auth.get_server_info(
                    self.server.auth.server_id
                )["address"]

            written = set()

            for playlist in server.get_playlists():

                path = self.add_playlist(playlist, written)

                if path:
                    written.add(path)

            self.delete_playlists(keep=written)
            LOG.info("--[ playlists/%s ]", len(written))

            if self.conflicts:
                self.report_skipped(self.conflicts)
        except Exception as error:
            LOG.exception(error)

    def add_playlist(self, playlist, written):
        """Write a single playlist.

        Returns the path we wrote, relative to the profile, or None when the
        destination is the user's and we left it alone.
        """
        items = []

        for item in server.get_playlist_items(
            playlist["Id"], api.info() if self.direct_path else None
        ):
            if item.get("MediaType") in MEDIA_TYPES:
                items.append(item)
            else:
                LOG.debug(
                    "[ skip playlist entry/%s ] %s", item.get("Id"), item.get("Name")
                )

        media = self.get_media_type(playlist, items)
        path = self.get_playlist_path(playlist, media, written)

        if not self.is_ours(path) and not self.may_overwrite(path, playlist):
            LOG.info(
                "[ skip playlist/%s ] %s is a local playlist of the same name",
                playlist["Id"],
                path,
            )

            return None

        self.write_playlist(path, self.build_playlist(playlist, items))

        return path

    def report_skipped(self, skipped):
        """Say so on screen, so an untouched playlist does not look like a sync bug."""
        LOG.info("[ playlists skipped ] %s", ", ".join(skipped))
        dialog(
            "notification",
            heading="{jellyfin}",
            message=translate(33266),
            icon="{jellyfin}",
            sound=False,
        )

    def get_media_type(self, playlist, items):
        """music, video or mixed, decided by what the playlist actually holds.

        Its own MediaType only says what it was created as, and a music playlist
        can still have a movie in it.
        """
        media = set(MEDIA_TYPES[x["MediaType"]] for x in items)

        if len(media) == 1:
            return media.pop()

        if media:
            return "mixed"

        # Nothing playable in it, fall back to how the server labels the playlist.
        return MEDIA_TYPES.get(playlist.get("MediaType"), "video")

    def get_playlist_path(self, playlist, media, written):
        """Two playlists can share a name, the filename cannot. Fall back to the id."""
        path = "%s/%s.m3u" % (media, self.normalize_name(playlist["Name"]))

        if path in written:
            path = "%s/%s (%s).m3u" % (
                media,
                self.normalize_name(playlist["Name"]),
                playlist["Id"][:8],
            )

        return path

    def normalize_name(self, name):

        name = ILLEGAL_CHARACTERS.sub("_", name)
        name = name.strip().rstrip(".").strip()

        return name[:FILENAME_LIMIT] or "playlist"

    def build_playlist(self, playlist, items):
        """Render the extended m3u."""
        lines = ["#EXTM3U", "%s%s" % (MARKER, playlist["Id"])]
        resolved = 0

        for item in items:

            path = self.get_item_path(item)

            if not path:
                LOG.info(
                    "[ unresolved playlist entry/%s ] %s", item["Id"], item.get("Name")
                )

                continue

            lines.append(
                "#EXTINF:%s,%s" % (self.get_runtime(item), self.get_label(item))
            )
            lines.append(path)
            resolved += 1

        if items and not resolved:
            LOG.info("[ empty playlist/%s ] %s", playlist["Id"], playlist["Name"])

        return "\n".join(lines) + "\n"

    def get_item_path(self, item):
        """The path Kodi should play.

        In add-on mode, the same play url the browse listing hands Kodi, so
        playback and playstate reporting behave as they do elsewhere and entries
        outside the Kodi library still resolve. In direct path mode, the file.
        """
        if self.direct_path:
            return api.API(item, self.server_address).get_file_path(item.get("Path"))

        return "%s?%s" % (
            "plugin://plugin.video.jellyfin/",
            urlencode({"id": item["Id"], "mode": "play"}),
        )

    def get_runtime(self, item):

        ticks = item.get("RunTimeTicks")

        return int(ticks / 10000000) if ticks else -1

    def one_line(self, text):
        return LINE_BREAKS.sub(" ", text).strip()

    def get_label(self, item):

        name = self.one_line(item.get("Name") or "")

        if item.get("Type") == "Episode" and item.get("SeriesName"):
            return "%s - %s" % (item["SeriesName"], name)

        artists = item.get("Artists") or []

        if artists:
            return "%s - %s" % (", ".join(artists), name)

        return name

    def translate(self, path):
        """Profile relative path, i.e. music/jellyfin_Road trip.m3u, to a real path."""
        media, filename = path.split("/", 1)

        return os.path.join(xbmcvfs.translatePath(PLAYLIST_PATHS[media]), filename)

    def find_marker(self, path, marker):
        """True when the file is there and carries the given marker near the top."""
        file = self.translate(path)

        try:
            with open(file, "r", encoding="utf-8") as infile:
                for _ in range(MARKER_SEARCH_LINES):

                    line = infile.readline()

                    if not line:
                        break

                    if line.startswith(marker):
                        return True
        except FileNotFoundError:
            return False
        except Exception as error:
            # Unreadable counts as the user's, so it is neither overwritten nor
            # deleted.
            LOG.warning("[ unreadable playlist/%s ] %s", path, error)

        return False

    def has_marker(self, path):
        """True when the file at this path is one of ours."""
        return self.find_marker(path, MARKER)

    def is_ours(self, path):
        """True when the spot is free, or what sits there is ours to rewrite."""
        return not os.path.isfile(self.translate(path)) or self.has_marker(path)

    def may_overwrite(self, path, playlist):
        """Decide what happens to a local playlist sitting where this one goes."""
        if self.overwrite:
            LOG.warning("[ overwrite local playlist ] %s", path)

            return True

        if self.player.isPlaying():
            # Syncs run off the websocket too, so this can land mid playback with
            # nobody at the remote. Leave it for a quieter run.
            LOG.info("[ playing, not asking about playlist ] %s", path)

            return False

        if self.remember_refused and self.find_marker(path, REFUSED_MARKER):
            LOG.info("[ overwrite refused earlier ] %s", path)

            return False

        asked = time.monotonic()

        if dialog(
            "yesno",
            "{jellyfin}",
            translate(33272).format(playlist["Name"]),
            autoclose=PROMPT_TIMEOUT,
        ):
            LOG.warning("[ overwrite local playlist ] %s", path)

            return True

        self.conflicts.append(playlist["Name"])

        # Kodi reports a prompt that closed itself as a no. Nobody answered it,
        # so ask again next time.
        if time.monotonic() - asked >= PROMPT_TIMEOUT / 1000:
            LOG.info("[ no answer about playlist ] %s", path)
        elif self.remember_refused:
            self.mark_refused(path)

        return False

    def mark_refused(self, path):
        """Tag the user's own playlist so the question is asked once, not every sync."""
        file = self.translate(path)

        try:
            with open(file, "r", encoding="utf-8") as infile:
                lines = infile.read().splitlines()
        except Exception as error:
            LOG.warning("[ unreadable playlist/%s ] %s", path, error)

            return

        # Under #EXTM3U where there is one.
        at = 1 if lines and lines[0].startswith("#EXTM3U") else 0
        lines.insert(at, REFUSED_MARKER)

        try:
            with open(file, "w", encoding="utf-8", newline="\n") as outfile:
                outfile.write("\n".join(lines) + "\n")
        except Exception as error:
            LOG.warning("[ unwritable playlist/%s ] %s", path, error)

            return

        LOG.info("MARK refused %s", path)

    def write_playlist(self, path, content):
        """Only touch the file when it changed, so Kodi is not told to reload for nothing."""
        file = self.translate(path)
        folder = os.path.dirname(file)

        os.makedirs(folder, exist_ok=True)

        try:
            with open(file, "r", encoding="utf-8") as infile:
                if infile.read() == content:
                    return
        except Exception:
            pass

        with open(file, "w", encoding="utf-8", newline="\n") as outfile:
            outfile.write(content)

        LOG.info("UPDATE playlist %s", path)

    def delete_playlist(self, path):

        xbmcvfs.delete(self.translate(path))
        LOG.info("DELETE playlist %s", path)

    def delete_playlists(self, keep=None):
        """Remove our m3u playlists, except the ones the caller just wrote."""
        keep = keep or set()

        for media in PLAYLIST_PATHS:

            _, files = xbmcvfs.listdir(xbmcvfs.translatePath(PLAYLIST_PATHS[media]))

            for file in files:

                path = "%s/%s" % (media, file)

                if file.endswith(".m3u") and path not in keep and self.has_marker(path):
                    self.delete_playlist(path)
