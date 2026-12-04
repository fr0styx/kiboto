"""Video player rebuild: what /fs/media/info tells the player (every audio and subtitle track,
chapters, HDR, cover pictures, subtitle files next to the video, art, .nfo details) and the
subtitles as WebVTT."""

import os
import shutil
import uuid

import pytest

from backend.services import media_info, media_sidecars, subtitles
from tests.media_samples import jpeg, make_mkv, make_mp3


@pytest.fixture()
def here(monkeypatch, tmp_path):
    """A fresh folder in the test pool (inside the browse roots) and a fresh data folder."""
    from backend import config

    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path / "data"))
    folder = os.path.join(os.environ["POOL_PATH"], f"vp-{uuid.uuid4().hex[:8]}")
    os.makedirs(folder)
    media_sidecars._list_cache.clear()
    yield folder
    shutil.rmtree(folder, ignore_errors=True)


def test_every_track_chapter_and_the_cover_are_listed(tmp_path):
    path = make_mkv(tmp_path / "film.mkv", cover=jpeg())
    info = media_info.probe(path)
    assert [(a["index"], a["codec"], a["language"], a["channels"]) for a in info["audio_streams"]] == [
        (1, "aac", "eng", 2),
        (2, "ac3", "ger", 6),
    ]
    assert info["audio_streams"][0]["title"] == "Stereo" and info["audio_streams"][0]["browser_ok"] is True
    assert info["audio_streams"][1]["default"] is True and info["audio_streams"][1]["browser_ok"] is None
    assert info["audio"]["index"] == 2  # the player starts with the track marked default
    (sub,) = info["subtitle_streams"]
    assert sub["kind"] == "text" and sub["language"] == "eng" and sub["forced"] is False
    assert [c["title"] for c in info["chapters"]] == ["Intro", "Main"] and info["chapters"][1]["start"] == 2.0
    assert info["has_cover"] is True and info["video"]["index"] == 0  # the attachment is not the film
    assert info["hdr"] is False and info["bit_depth"] == 8 and info["kind"] == "video"


def test_hdr_and_bit_depth(tmp_path):
    info = media_info.probe(make_mkv(tmp_path / "hdr.mkv", seconds=1, hdr=True, chapters=False))
    assert info["hdr"] is True and info["bit_depth"] == 10


def test_an_mp3_with_a_cover_is_audio_with_its_tags(tmp_path):
    info = media_info.probe(make_mp3(tmp_path / "song.mp3"))
    assert info["kind"] == "audio" and info["video"] is None
    assert info["tags"] == {"title": "Song", "artist": "Band", "album": "Record"}


def test_audio_that_browsers_play():
    assert media_info.audio_browser_ok("opus") is True
    assert media_info.audio_browser_ok("eac3") is None
    assert media_info.audio_browser_ok("dts") is False and media_info.audio_browser_ok("truehd") is False
    assert media_info.audio_browser_ok("pcm_s16le", "wav") is True
    assert media_info.audio_browser_ok("pcm_s16le", "matroska,webm") is False


# --- subtitle files next to the video ----------------------------------------------------------


def _touch(*parts, text="1\n00:00:01,000 --> 00:00:02,000\nHi\n"):
    path = os.path.join(*parts)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
    return path


def test_subtitle_files_are_found_by_name_and_in_subs_folders(here):
    video = os.path.join(here, "Film.2020.mkv")
    _touch(video, text="x")
    _touch(here, "FILM.2020.EN.SRT")
    _touch(here, "Film.2020.English.forced.ass")
    _touch(here, "Other.srt")  # another video's
    _touch(here, "Subs", "2_German.srt")  # the only video in the folder: every file in Subs/ is its
    _touch(here, "Subtitles", "Film.2020", "fr.vtt")
    found = {os.path.basename(s["path"]): s for s in media_sidecars.sidecar_subtitles(video)}
    assert set(found) == {"FILM.2020.EN.SRT", "Film.2020.English.forced.ass", "2_German.srt", "fr.vtt"}
    assert found["FILM.2020.EN.SRT"]["language"] == "en" and found["FILM.2020.EN.SRT"]["format"] == "srt"
    assert found["Film.2020.English.forced.ass"]["language"] == "en"
    assert found["Film.2020.English.forced.ass"]["forced"] is True
    assert found["2_German.srt"]["language"] == "de" and found["2_German.srt"]["label"] == "German"
    assert found["fr.vtt"]["format"] == "vtt"


def test_subs_folder_with_several_videos_only_gives_matching_names(here):
    for name in ("A.S01E01.mkv", "A.S01E02.mkv"):
        _touch(here, name, text="x")
    _touch(here, "Subs", "A.S01E02.en.srt")
    _touch(here, "Subs", "English.srt")
    found = media_sidecars.sidecar_subtitles(os.path.join(here, "A.S01E02.mkv"))
    assert [os.path.basename(s["path"]) for s in found] == ["A.S01E02.en.srt"]


# --- subtitles as WebVTT -----------------------------------------------------------------------


def test_srt_becomes_webvtt_with_its_italics_and_an_offset():
    cues = subtitles.parse_srt(
        "1\n00:00:01,500 --> 00:00:03,000\n<i>Hello</i> <font color=red>you</font> & me\n\n"
        "2\n00:01:00,000 --> 00:01:02,250\n{\\an8}Top line\nsecond\n"
    )
    assert cues[0].text == "<i>Hello</i> you &amp; me" and cues[1].text == "Top line\nsecond"
    vtt = subtitles.to_vtt(cues, offset=2.0)
    assert vtt.startswith("WEBVTT\n")
    assert "00:00:00.000 --> 00:00:01.000" in vtt  # the cue already started at the stream's 0
    assert "00:00:58.000 --> 00:01:00.250" in vtt


def test_unbalanced_tags_are_closed():
    assert subtitles.html_to_vtt("<i>open <b>both</i> end") == "<i>open <b>both</b></i> end"


def test_ass_becomes_webvtt_and_raw_ass_moves_with_the_offset():
    text = (
        "[Script Info]\nTitle: x\n\n[V4+ Styles]\nFormat: Name\nStyle: Default\n\n[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
        "Dialogue: 0,0:00:05.00,0:00:07.50,Default,,0,0,0,,{\\i1}Hi{\\i0}\\Nthere, {\\pos(10,10)}you\n"
    )
    (cue,) = subtitles.parse_ass(text)
    assert (cue.start, cue.end, cue.text) == (5.0, 7.5, "<i>Hi</i>\nthere, you")
    moved = subtitles.shift_ass(text, 2.0)
    assert "Dialogue: 0,0:00:03.00,0:00:05.50,Default" in moved and "[V4+ Styles]" in moved


def test_old_windows_encodings_are_read():
    assert subtitles.decode_text("Caf\xe9".encode("cp1252")) == "Café"
    assert subtitles.decode_text("Zoë".encode("utf-16")) == "Zoë"


def test_vtt_offset_keeps_cue_settings():
    cues = subtitles.parse_vtt("WEBVTT\n\nNOTE x\n\n00:10.000 --> 00:12.000 line:0\nTop\n")
    assert "00:00:05.000 --> 00:00:07.000 line:0\nTop" in subtitles.to_vtt(cues, 5)


def test_embedded_track_through_the_route(client, auth_headers, here):
    video = make_mkv(os.path.join(here, "film.mkv"))
    r = client.get("/api/fs/subtitles", params={"path": video, "stream": 3}, headers=auth_headers)
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/vtt")
    assert "00:00:00.500 --> 00:00:01.500\nHello <i>there</i>" in r.text
    r = client.get("/api/fs/subtitles", params={"path": video, "stream": 3, "offset": 1}, headers=auth_headers)
    assert "00:00:00.000 --> 00:00:00.500" in r.text and "00:00:01.000 --> 00:00:02.000\nSecond line" in r.text
    assert client.get("/api/fs/subtitles", params={"path": video, "stream": 9}, headers=auth_headers).status_code == 404
    assert os.listdir(subtitles.cache_dir())  # read once, kept for the next time


def test_picture_subtitles_are_refused_as_text(client, auth_headers, here, monkeypatch):
    video = make_mkv(os.path.join(here, "film.mkv"))
    monkeypatch.setattr(media_info, "subtitle_kind", lambda codec: "image")
    r = client.get("/api/fs/subtitles", params={"path": video, "stream": 3}, headers=auth_headers)
    assert r.status_code == 415 and r.json()["text"]["msg_key"] == "srv.media_subs_picture"


def test_sidecar_ass_raw_and_webvtt_through_the_route(client, auth_headers, here):
    ass = _touch(
        here,
        "film.ass",
        text="[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
        "Dialogue: 0,0:00:01.00,0:00:02.00,Default,,0,0,0,,Hi\n",
    )
    r = client.get("/api/fs/subtitles", params={"path": ass, "raw": 1}, headers=auth_headers)
    assert r.headers["content-type"].startswith("text/x-ssa") and "Dialogue:" in r.text
    r = client.get("/api/fs/subtitles", params={"path": ass}, headers=auth_headers)
    assert r.headers["content-type"].startswith("text/vtt") and "00:00:01.000 --> 00:00:02.000\nHi" in r.text


# --- the whole answer ---------------------------------------------------------------------------


def test_media_info_route_gives_tracks_files_art_and_details(client, auth_headers, here):
    video = make_mkv(os.path.join(here, "Some.Film.2019.1080p.mkv"), cover=jpeg())
    _touch(here, "Some.Film.2019.1080p.de.srt")
    with open(os.path.join(here, "fanart.jpg"), "wb") as f:
        f.write(jpeg((0, 0, 200), (320, 180)))
    r = client.get("/api/fs/media/info", params={"path": video}, headers=auth_headers)
    assert r.status_code == 200, r.text
    info = r.json()
    assert [a["index"] for a in info["audio_streams"]] == [1, 2]
    assert (
        info["subtitle_streams"][0]["url"].startswith("/api/fs/subtitles?")
        and "stream=3" in info["subtitle_streams"][0]["url"]
    )
    (side,) = info["sidecar_subtitles"]
    assert side["language"] == "de" and side["url"].startswith("/api/fs/subtitles?path=")
    assert info["details"]["title"] == "Some Film" and info["details"]["year"] == 2019
    assert info["poster_url"] and info["backdrop_url"] and info["converted"] == {"copy": False, "full": False}
    poster = client.get(info["poster_url"], headers=auth_headers)
    assert poster.status_code == 200 and poster.headers["content-type"] == "image/webp"
    assert (
        client.get(info["poster_url"], headers={**auth_headers, "If-None-Match": poster.headers["etag"]}).status_code
        == 304
    )
    assert client.get(info["backdrop_url"], headers=auth_headers).status_code == 200


def test_nfo_details_win_over_the_file_name(here):
    video = os.path.join(here, "Show", "Season 2", "show.s02e05.mkv")
    _touch(video, text="x")
    _touch(here, "Show", "tvshow.nfo", text="<tvshow><title>The Show</title></tvshow>")
    _touch(
        here,
        "Show",
        "Season 2",
        "show.s02e05.nfo",
        text="<?xml version='1.0'?><episodedetails><title>Fifth</title><season>2</season><episode>5</episode>"
        "<plot>Things happen.</plot><aired>2021-04-01</aired></episodedetails>",
    )
    d = media_sidecars.details(video)
    assert d == {
        "title": "Fifth",
        "year": 2021,
        "plot": "Things happen.",
        "season": 2,
        "episode": 5,
        "show": "The Show",
        "source": "nfo",
    }


def test_show_art_is_found_one_folder_up(here):
    video = os.path.join(here, "Show", "Season 1", "Show.S01E01.mkv")
    _touch(video, text="x")
    _touch(here, "Show", "poster.JPG", text="x")
    _touch(here, "Show", "fanart.jpg", text="x")
    art = media_sidecars.local_art(video)
    assert art["poster"].endswith("Show/poster.JPG") and art["backdrop"].endswith("Show/fanart.jpg")


def test_next_episode_crosses_season_folders(here):
    for rel in ("S1/Show.S01E01.mkv", "S1/Show.S01E02.mkv", "Season 2/Show.S02E01.mkv", "Season 2/Show.S02E02.mkv"):
        _touch(here, *rel.split("/"), text="x")
    nxt = media_sidecars.next_item(os.path.join(here, "S1", "Show.S01E01.mkv"))
    assert nxt == {"path": os.path.join(here, "S1", "Show.S01E02.mkv"), "reason": "episode"}
    nxt = media_sidecars.next_item(os.path.join(here, "S1", "Show.S01E02.mkv"))
    assert nxt == {"path": os.path.join(here, "Season 2", "Show.S02E01.mkv"), "reason": "season"}
    assert media_sidecars.next_item(os.path.join(here, "Season 2", "Show.S02E02.mkv")) is None


def test_next_file_in_a_folder_by_natural_order(here):
    for name in ("clip 2.mp4", "clip 10.mp4", "clip 1.mp4", "notes.txt"):
        _touch(here, name, text="x")
    assert media_sidecars.next_item(os.path.join(here, "clip 2.mp4"))["path"].endswith("clip 10.mp4")
