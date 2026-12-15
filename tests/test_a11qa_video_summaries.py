"""A11-QA-24: an episode's air date and summary come from TMDb only while online details are on;
turning them off hides what was fetched before (the cache stays for when they are turned on again)."""

from unittest.mock import patch

from backend.services import video_meta, video_online
from tests.test_mediacv_a_videos import SeasonNet, tree  # noqa: F401 (the fixture)
from tests.test_videos_meta import TMDB_V3, _index, _library, _no_disk


def _episodes(client, headers):
    show = client.get("/api/videos/show", params={"key": "harbourlights"}, headers=headers).json()
    return [(e["aired"], e["summary"]) for e in show["seasons"][0]["episodes"]]


def test_summaries_go_when_online_details_are_turned_off(client, auth_headers, tree, tmp_path):  # noqa: F811
    engine = _index(tmp_path, _library(tree))
    with patch("backend.services.rag_engine._RAG_ENGINE", engine), _no_disk(tree):
        video_online.save({"tmdb": {"key": TMDB_V3}})
        video_meta.run_once(http=SeasonNet())
        assert _episodes(client, auth_headers)[0] == ("2019-02-02", "The keeper arrives.")
        video_online.save({"tmdb": {"fetch": False}})
        assert _episodes(client, auth_headers) == [("", ""), ("", "")]
        video_online.save({"tmdb": {"fetch": True}})  # kept: back at once when turned on again
        assert _episodes(client, auth_headers)[0] == ("2019-02-02", "The keeper arrives.")
