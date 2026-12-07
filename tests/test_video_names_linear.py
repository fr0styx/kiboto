"""Video names come from requests too (a path to look up, a file to play), so reading one takes time
in step with its length: a long crafted name can't hold a worker for seconds."""

import time

import pytest

from backend.services import media_organizer, media_sidecars, video_names

CRAFTED = [".", " ", "-", "!.", "a.", " -", "(", "[a", " 1999", ".s01e02", " 1x02", "a - 05", " ep05", ".2019"]
LONG = 20000


def _crafted(piece, tail="!"):
    return (piece * (LONG // len(piece)))[:LONG] + tail


@pytest.mark.parametrize("piece", CRAFTED)
def test_a_long_crafted_name_is_classified_at_once(piece):
    name = _crafted(piece)
    started = time.perf_counter()
    video_names.classify(f"/Videos/{name}/{name}.mkv")
    media_organizer.clean_title(name)
    for pattern in (
        video_names._DOTTED_YEAR,
        video_names._FOLDER_YEAR,
        media_sidecars._TRAILING_YEAR,
        media_organizer.MOVIE_YEAR_PATTERN,
        *media_organizer.TV_PATTERNS,
    ):
        pattern.match(name)
        pattern.search(name)
    assert time.perf_counter() - started < 0.5  # seconds per name before; milliseconds now


def test_a_name_longer_than_a_file_name_can_be_is_not_parsed():
    assert media_organizer.parse_media_filename("x" * 255 + ".mkv")["is_video"] is True
    too_long = media_organizer.parse_media_filename("x" * 256 + ".mkv")
    assert too_long["is_video"] is False and "longer" in too_long["error"]
    assert media_sidecars.parsed_name("/v/" + "Film.2019." * 30 + ".mkv")["year"] is None


@pytest.mark.parametrize(
    ("stem", "dotted"),
    [
        ("Film.2019.1080p", True),
        ("Film.Name.2019", True),
        (".hidden.2019", True),
        ("..2019", True),
        (".2019", False),
        ("Film 2019", False),
        ("Film_x.2019", False),
        ("Film.20190", False),
        ("Film.x2019.mkv", True),
    ],
)
def test_a_release_style_name_with_dots_is_found_as_before(stem, dotted):
    assert bool(video_names._DOTTED_YEAR.search(stem)) is dotted


@pytest.mark.parametrize(
    ("name", "media_type", "title", "year", "season", "episode"),
    [
        ("Show.Name.S01E02.Pilot.1080p.mkv", "tv", "Show Name", None, 1, 2),
        ("Show Name 2023 - S02E10.mkv", "tv", "Show Name", 2023, 2, 10),
        ("Show_Name_3x04.mkv", "tv", "Show Name", None, 3, 4),
        ("[Group] Title - 05 [1080p].mkv", "tv", "Title", None, 1, 5),
        ("Title.Episode.07.720p.mkv", "tv", "Title", None, 1, 7),
        ("Title.EP08.mkv", "tv", "Title", None, 1, 8),
        ("The.Film.1999.1080p.BluRay.mkv", "movie", "The Film", 1999, None, None),
        ("The Film (2004) [x265].mkv", "movie", "The Film", 2004, None, None),
        ("Holiday clip.mkv", "movie", "Holiday clip", None, None, None),
    ],
)
def test_names_are_read_as_before(name, media_type, title, year, season, episode):
    got = media_organizer.parse_media_filename(name)
    assert (got["media_type"], got["title"], got["year"], got["season"], got["episode"]) == (
        media_type,
        title,
        year,
        season,
        episode,
    )


@pytest.mark.parametrize(
    ("folder", "expected"),
    [("Show (2019)", ("Show", 2019)), ("Show.-.[2020]", ("Show", 2020)), ("Show 2019", ("Show 2019", None))],
)
def test_a_folders_year_is_read_as_before(folder, expected):
    assert video_names.folder_title(folder) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Film (2019)", "Film "),
        ("Film (a) (b)", "Film "),
        ("Film (a)\n", "Film \n"),
        ("Film (a\nb)", "Film (a\nb)"),
        ("(a\n(b)", "(a\n"),
        ("Film )", "Film )"),
        ("Film", "Film"),
        ("()", ""),
    ],
)
def test_a_note_at_the_end_is_dropped_as_before(text, expected):
    assert media_organizer._without_end_note(text) == expected


def test_the_trailing_year_of_a_film_is_read_as_before():
    assert media_sidecars._TRAILING_YEAR.match("Film.2019").groups() == ("Film", "2019")
    assert media_sidecars._TRAILING_YEAR.match("Film (2019)").groups() == ("Film", "2019")
    assert media_sidecars._TRAILING_YEAR.match("..2019").groups() == (".", "2019")
    assert media_sidecars._TRAILING_YEAR.match("2019") is None


def test_a_lookup_path_has_a_length_limit(client, auth_headers):
    r = client.post("/api/media/online/lookup", json={"path": "/x" * 2049}, headers=auth_headers)
    assert r.status_code == 422
