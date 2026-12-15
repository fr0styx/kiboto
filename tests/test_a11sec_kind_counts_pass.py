"""A11-SEC-8: Files Home's kind counts are kept a minute per person, and the key now tells an API key
and a session apart, and names whose private folders the session opened with a password. Before, an
administrator's API key, or another session of theirs, got for a minute the counts a session with a
private-folder pass had read, Bob's home among them (only numbers, never names)."""

from backend.auth import AuthenticatedPrincipal
from backend.services import kind_counts, private_pass, rag_engine
from tests.test_filescv_f_home import FILES, _fresh, _index  # noqa: F401  (the fixture)


def _admin(**raw):
    return AuthenticatedPrincipal(
        username="admin", user_id="u-admin", role_id="superadmin", scopes=["*"], is_admin=True, **raw
    )


def test_a_pass_sessions_counts_are_never_another_callers(monkeypatch, tmp_path):
    monkeypatch.setattr(rag_engine, "_RAG_ENGINE", _index(tmp_path, FILES, read=["/mnt/user"]))
    monkeypatch.setattr(private_pass, "_passes", {})
    roots = ["/mnt/user"]
    with_pass = _admin(created_at=1000.0)
    private_pass.grant(with_pass, "alex")
    opened = kind_counts.for_person(with_pass, roots)["video"]
    key = kind_counts.for_person(_admin(is_api_token=True, token_id="t1"), roots)["video"]
    other_session = kind_counts.for_person(_admin(created_at=2000.0), roots)["video"]
    assert key == other_session < opened  # alex's home counted only for the session that opened it
    monkeypatch.setattr(private_pass, "_passes", {})
    assert kind_counts.for_person(_admin(created_at=1000.0), roots)["video"] == key  # the pass ended
