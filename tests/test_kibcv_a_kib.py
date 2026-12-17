"""kibcv-a: Kib for one person. Each person's chats are kept for their own time within the
household's cap of a year; a person's own Kib settings (KibPrefs); who may use Kib person by person;
what Kib can see for them, read from the index alone; skipped folders stay out of their answers; an
answer's marks and what a chat drew on; voice memos to text as a switch of its own."""

import sqlite3
from types import SimpleNamespace

import pytest

from backend.services import ai_access, kib_person
from backend.services import ai_conversations_db as convs

SAM = {
    "id": "u-sam",
    "username": "sam",
    "display_name": "Sam",
    "role_id": "adult",
    "home_directory": "/mnt/user/home/sam",
}
DEN = {
    "id": "u-den",
    "username": "den",
    "display_name": "Den",
    "role_id": "kid",
    "home_directory": "/mnt/user/home/den",
}
ANA = {"id": "u-ana", "username": "ana", "display_name": "Ana", "role_id": "guest"}


NOW = 1796912400.0  # 10 Dec 2026 14:20 UTC; the purge reads the same frozen clock


def _age(db, cid, days):
    with convs.get_conv_db_connection(db) as conn:
        conn.execute("UPDATE conversations SET updated_at = ? WHERE id = ?", (NOW - days * 86400, cid))


def test_keep_days_and_the_household_cap():
    assert kib_person.household_cap({}) == 365
    assert kib_person.household_cap({"conversation_retention_days": 0}) == 365  # "keep forever" from before
    assert kib_person.household_cap({"conversation_retention_days": 900}) == 365
    assert kib_person.household_cap({"conversation_retention_days": 30}) == 30
    assert kib_person.household_cap({"conversation_retention_days": "x"}) == 365
    assert kib_person.keep_days({}, 365) == 90
    assert kib_person.keep_days({"keep_days": 180}, 30) == 30
    assert kib_person.keep_days({"keep_days": "x"}, 365) == 90
    assert kib_person.prefs_of({"preferences": {"kib": "x"}}) == {}


def test_each_persons_chats_go_after_their_own_time(tmp_path, monkeypatch):
    monkeypatch.setattr(convs, "time", SimpleNamespace(time=lambda: NOW))
    db = str(tmp_path / "c.db")
    convs.init_conversations_db(db)
    people = {"u-sam": {**SAM, "preferences": {"kib": {"keep_days": 30}}}, "u-den": DEN}
    monkeypatch.setattr(kib_person, "_person", lambda uid, **_kw: people.get(uid))
    old_sam = convs.create_conversation("u-sam", "old", db_path=db)["id"]
    new_sam = convs.create_conversation("u-sam", "new", db_path=db)["id"]
    pinned = convs.create_conversation("u-sam", "pinned", db_path=db)["id"]
    convs.update_conversation(pinned, "u-sam", is_pinned=True, db_path=db)
    den_60 = convs.create_conversation("u-den", "60 days", db_path=db)["id"]
    den_100 = convs.create_conversation("u-den", "100 days", db_path=db)["id"]
    gone_400 = convs.create_conversation("u-gone", "a year and more", db_path=db)["id"]
    for cid, days in ((old_sam, 40), (new_sam, 10), (pinned, 400), (den_60, 60), (den_100, 100), (gone_400, 400)):
        _age(db, cid, days)
    assert sorted(convs.chat_owners(db)) == ["u-den", "u-gone", "u-sam"]
    assert kib_person.purge_old_chats({"conversation_retention_days": 365}, db_path=db) == 3
    left = {c["id"] for uid in ("u-sam", "u-den", "u-gone") for c in convs.list_conversations(uid, db_path=db)}
    assert left == {new_sam, pinned, den_60}


def test_the_scheduler_deletes_by_person(monkeypatch):
    from backend.services import scheduler

    seen = []
    monkeypatch.setattr(kib_person, "purge_old_chats", lambda *a, **_kw: seen.append(1) or 2)
    monkeypatch.setitem(scheduler._LAST_AI_RETENTION, "at", 0.0)
    scheduler._run_ai_retention(10_000.0)
    scheduler._run_ai_retention(10_001.0)  # within the hour: not again
    assert seen == [1]


def test_web_and_skipped_folders(monkeypatch):
    from backend import users_db

    assert kib_person.web_allowed(SimpleNamespace(role_id="adult"))
    assert not kib_person.web_allowed(SimpleNamespace(role_id="kid"))
    assert kib_person.skipped_for(None) == ()
    me = {**SAM, "preferences": {"kib": {"skip": ["Paperwork/", "../x", "", "Old/Taxes"]}}}
    assert kib_person.skipped_for(me) == ("/mnt/user/home/sam/Paperwork/", "/mnt/user/home/sam/Old/Taxes/")
    me["preferences"]["kib"]["own_files"] = False
    assert kib_person.skipped_for(me) == ("/mnt/user/home/sam/",)
    monkeypatch.setattr(users_db, "default_home", lambda name: "")
    assert kib_person.skipped_for({"username": "x"}) == ()
    monkeypatch.setattr(users_db, "get_user_by_id", lambda uid, **_kw: me)
    p = SimpleNamespace(user_id="u-sam", is_api_token=False)
    kib_person.mark_skips(p)
    assert p.kib_skip == ("/mnt/user/home/sam/",)
    token = SimpleNamespace(user_id="u-sam", is_api_token=True)
    kib_person.mark_skips(token)
    assert not hasattr(token, "kib_skip")

    def broken(uid, **_kw):
        raise sqlite3.OperationalError("locked")

    monkeypatch.setattr(users_db, "get_user_by_id", broken)
    other = SimpleNamespace(user_id="u-sam", is_api_token=False)
    kib_person.mark_skips(other)
    assert not hasattr(other, "kib_skip")


def test_skipped_folders_stay_out_of_kibs_answers():
    from backend.services.rag_engine_search import RagSearchMixin

    p = SimpleNamespace(
        username="sam", user_id="u-sam", role_id="superadmin", scopes=["*"], kib_skip=("/mnt/user/home/sam/Paperwork/",)
    )
    ok = RagSearchMixin._post_rbac_checker(p)
    assert not ok("/mnt/user/home/sam/Paperwork/tax.pdf")
    assert not ok("/mnt/user/home/sam/Paperwork")
    plain = RagSearchMixin._post_rbac_checker(SimpleNamespace(**{**vars(p), "kib_skip": ()}))
    assert ok("/mnt/user/home/sam/Recipes/lasagne.docx") == plain("/mnt/user/home/sam/Recipes/lasagne.docx")


class _Rag:
    def __init__(self, db):
        self.db = db

    @staticmethod
    def _build_rbac_clause(principal, alias="f"):
        return (f"({alias}.visibility_tier != 'user_home' OR {alias}.owner_username = ?)", [principal.username])

    def _get_conn(self, readonly=False):
        return sqlite3.connect(self.db)


def _index(tmp_path):
    db = str(tmp_path / "rag.db")
    conn = sqlite3.connect(db)
    conn.execute(
        "CREATE TABLE indexed_files (canonical_path TEXT, parent_dir TEXT, file_name TEXT, modality TEXT,"
        " share_name TEXT, visibility_tier TEXT, owner_username TEXT, allowed_users_csv TEXT)"
    )
    rows = [
        ("/mnt/user/home/sam/Recipes/a.docx", "/mnt/user/home/sam/Recipes", "a.docx", "text", "", "user_home", "sam"),
        ("/mnt/user/home/sam/Paperwork/b.pdf", "/mnt/user/home/sam/Paperwork", "b.pdf", "text", "", "user_home", "sam"),
        ("/mnt/user/Photos/c.jpg", "/mnt/user/Photos", "c.jpg", "image", "Photos", "public_share", ""),
        ("/mnt/user/Documents/d.pdf", "/mnt/user/Documents", "d.pdf", "text", "Documents", "public_share", ""),
        ("/mnt/user/home/den/e.txt", "/mnt/user/home/den", "e.txt", "text", "", "user_home", "den"),
        ("/mnt/user/home/ana/f.txt", "/mnt/user/home/ana", "f.txt", "text", "", "user_home", "ana"),
    ]
    conn.executemany("INSERT INTO indexed_files VALUES (?, ?, ?, ?, ?, ?, ?, '')", rows)
    conn.commit()
    conn.close()
    return _Rag(db)


def test_what_kib_can_see_is_read_from_the_index(tmp_path, monkeypatch):
    from backend import users_db
    from backend.services import sleep_wait

    rag = _index(tmp_path)
    monkeypatch.setattr(users_db, "list_users", lambda **_kw: [SAM, DEN, ANA])
    monkeypatch.setattr(sleep_wait, "path_asleep", lambda p, **_kw: p.endswith("Backups"))
    me = {**SAM, "preferences": {"kib": {"keep_days": 30, "skip": ["Paperwork"]}}}
    out = kib_person.sees(
        SimpleNamespace(username="sam", role_id="adult"),
        me,
        rag,
        {"watched_paths": ["/mnt/user/Photos", "/mnt/user/Backups"], "conversation_retention_days": 180},
    )
    assert out["own"] is True
    assert out["shared"] == 2
    assert out["photos"] is True
    assert out["others"] == ["Den", "Ana"]
    assert out["asleep"] == 1
    assert out["web"] is True
    assert out["own_folders"] == ["Paperwork", "Recipes"]
    assert out["skipped"] == ["Paperwork"]
    assert (out["cap"], out["keep"]) == (180, 30)
    kid = kib_person.sees(SimpleNamespace(username="den", role_id="kid"), None, rag, {})
    assert kid["web"] is False and kid["own_folders"] == [] and kid["keep"] == 90


def test_what_kib_can_see_survives_a_locked_index(monkeypatch):
    class Broken:
        @staticmethod
        def _build_rbac_clause(principal, alias="f"):
            raise sqlite3.OperationalError("locked")

    out = kib_person.sees(SimpleNamespace(username="sam", role_id="adult"), None, Broken(), {})
    assert out["own"] is False and out["shared"] == 0 and out["asleep"] == 0


def test_who_may_use_kib_person_by_person(monkeypatch):
    from backend import users_db

    boss = {"id": "u-boss", "username": "boss", "role_id": "superadmin"}
    monkeypatch.setattr(users_db, "list_users", lambda **_kw: [boss, SAM, DEN, ANA])
    cfg = {ai_access.PEOPLE: {"u-den": False, "u-boss": False}}
    people = {p["id"]: p for p in ai_access.people_with_access(cfg)}
    assert people["u-boss"]["on"] is True and people["u-boss"]["fixed"] is True
    assert people["u-den"]["on"] is False and people["u-den"]["web"] is False
    assert people["u-sam"]["web"] is True
    assert ai_access.person_switch(cfg, "u-den") is False
    assert ai_access.person_switch(cfg, "u-sam") is None
    assert ai_access.person_switch({}, "") is None
    assert ai_access.clean_people({"u-den": True}, {"u-den"}) == {"u-den": True}
    with pytest.raises(ValueError):
        ai_access.clean_people({"u-x": True}, {"u-den"})
    with pytest.raises(ValueError):
        ai_access.clean_people({"u-den": "yes"}, {"u-den"})
    with pytest.raises(ValueError):
        ai_access.clean_people([], {"u-den"})
    den = SimpleNamespace(role_id="kid", user_id="u-den", username="den", scopes=[])
    assert ai_access.allowed(den, cfg) is False
    sam = SimpleNamespace(role_id="adult", user_id="u-sam", username="sam", scopes=[])
    assert ai_access.allowed(sam, {ai_access.PEOPLE: {"u-sam": True}}) is True


def test_what_an_answer_drew_on_and_its_marks(tmp_path):
    db = str(tmp_path / "c.db")
    convs.init_conversations_db(db)
    assert convs.drew_on(None, [{"path": "a"}, {"path": "b"}], None, None) == {"photos": 2}
    assert convs.drew_on([{"path": "/mnt/user/Documents/Recipes/x.docx"}], None, None, None) == {"from": "Recipes"}
    assert convs.drew_on([{"path": ""}], None, [{"url": "u"}], None) == {"web": True}
    assert convs.drew_on(None, None, None, [{"tool": "get_storage_status"}]) == {"nas": True}
    assert convs.drew_on(None, None, None, [{"tool": "calculate"}, "x"]) is None
    cid = convs.create_conversation("u-sam", "Lasagne", db_path=db)["id"]
    convs.append_message(cid, "u-sam", "user", "How long?", db_path=db)
    convs.append_message(
        cid, "u-sam", "assistant", "45 minutes", citations=[{"path": "/mnt/user/Documents/Recipes/x.docx"}], db_path=db
    )
    convs.append_message(cid, "u-sam", "assistant", "Six photos", photos=[{"path": "p"}], db_path=db)
    meta = convs.get_conversation(cid, "u-sam", db_path=db)["meta"]
    assert meta["drew"] == {"from": "Recipes"}  # the first answer that drew on something
    assert convs.mark_answer(cid, "u-sam", 0, True, db_path=db)["marks"] == {"0": 1}
    assert convs.mark_answer(cid, "u-sam", 1, False, db_path=db)["marks"] == {"0": 1, "1": -1}
    assert convs.mark_answer(cid, "u-sam", 0, None, db_path=db)["marks"] == {"1": -1}
    assert convs.mark_answer(cid, "u-den", 0, True, db_path=db) is None  # not theirs
    with convs.get_conv_db_connection(db) as conn:
        conn.execute("UPDATE conversations SET meta_json = '[1]' WHERE id = ?", (cid,))
    assert convs.mark_answer(cid, "u-sam", 2, True, db_path=db)["marks"] == {"2": 1}
    with convs.get_conv_db_connection(db) as conn:
        conn.execute("UPDATE conversations SET meta_json = '{x' WHERE id = ?", (cid,))
    assert convs.mark_answer(cid, "u-sam", 3, False, db_path=db)["marks"] == {"3": -1}


def test_a_persons_kib_settings_are_checked():
    from pydantic import ValidationError

    from backend.api.auth import KibPrefs, MyPreferences

    p = KibPrefs(skip=["/Paperwork/", "Paperwork", "Old/Taxes", ""])
    assert p.skip == ["Paperwork", "Old/Taxes"]
    assert p.web_new_chats is False and p.keep_days == 90 and p.sources is True
    assert KibPrefs(skip=["../x", "a/../b"]).skip == []  # never above their own folder
    with pytest.raises(ValidationError):
        KibPrefs(keep_days=45)
    assert MyPreferences(kib={"keep_days": 30}).kib.keep_days == 30


def test_voice_memos_have_their_own_switch():
    from backend.services import transcribe

    cfg = {"transcribe_endpoint": "http://192.0.2.5:9000", "transcribe_video": True}
    assert transcribe.settings(cfg)["audio"] is True
    assert transcribe.settings({**cfg, "transcribe_audio": False})["audio"] is False


# --- the routes -------------------------------------------------------------------------------


def _login(client, username, role_id, password="GoodPass123!"):
    from backend.users_db import create_user

    create_user(username, username, password, role_id=role_id)
    res = client.post("/api/auth/login", json={"username": username, "password": password})
    assert res.status_code == 200, res.text
    return {"Authorization": f"Bearer {res.json()['token']}"}


def test_the_routes_see_mark_and_switch_people(client, auth_headers, tmp_path, monkeypatch):
    from backend.services import sleep_wait

    monkeypatch.setenv("AI_CONVERSATIONS_DB_PATH", str(tmp_path / "c.db"))
    convs.init_conversations_db(str(tmp_path / "c.db"))
    monkeypatch.setattr(sleep_wait, "path_asleep", lambda p, **_kw: False)
    kid = _login(client, "kibcv_kid", "kid")
    res = client.get("/api/ai/sees", headers=auth_headers)
    assert res.status_code == 200, res.text
    assert set(res.json()) >= {"own", "shared", "photos", "others", "asleep", "web", "keep", "cap"}
    # the household's switch for one person, then the person's own route says so
    people = client.get("/api/ai/access", headers=auth_headers).json()["people"]
    den = next(p for p in people if p["name"] == "kibcv_kid")
    assert den["web"] is False
    res = client.put("/api/ai/access", json={"people": {den["id"]: True}}, headers=auth_headers)
    assert res.status_code == 200, res.text
    assert next(p for p in res.json()["people"] if p["id"] == den["id"])["on"] is True
    assert client.get("/api/ai/access/me", headers=kid).json()["allowed"] is True
    assert client.get("/api/ai/sees", headers=kid).json()["web"] is False
    assert client.put("/api/ai/access", json={"people": {"nobody": True}}, headers=auth_headers).status_code == 400
    assert client.put("/api/ai/access", json={"people": {den["id"]: False}}, headers=kid).status_code == 403
    client.put("/api/ai/access", json={"people": {den["id"]: False}}, headers=auth_headers)
    assert client.get("/api/ai/sees", headers=kid).status_code == 403
    # a mark on an answer is kept with the chat
    cid = client.post("/api/ai/conversations", json={"title": "x"}, headers=auth_headers).json()["conversation"]["id"]
    res = client.patch(f"/api/ai/conversations/{cid}", json={"mark": {"answer": 0, "good": True}}, headers=auth_headers)
    assert res.status_code == 200, res.text
    meta = client.get(f"/api/ai/conversations/{cid}", headers=auth_headers).json()["conversation"]["meta"]
    assert meta["marks"] == {"0": 1}
    res = client.patch("/api/ai/conversations/nope", json={"mark": {"answer": 0, "good": True}}, headers=auth_headers)
    assert res.status_code == 404
    # the person's own Kib settings
    res = client.put("/api/auth/me/preferences", json={"kib": {"web_new_chats": True, "keep_days": 30}}, headers=kid)
    assert res.status_code == 200, res.text
    assert client.get("/api/auth/me", headers=kid).json()["preferences"]["kib"]["keep_days"] == 30
    assert client.put("/api/auth/me/preferences", json={"kib": {"keep_days": 45}}, headers=kid).status_code == 422
    # Kib desktop mascot style & seasonal outfit persistence and validation
    res = client.put(
        "/api/auth/me/preferences",
        json={"kib": {"style": "holo-prism", "season": "halloween"}},
        headers=kid,
    )
    assert res.status_code == 200, res.text
    kib_saved = client.get("/api/auth/me", headers=kid).json()["preferences"]["kib"]
    assert kib_saved["style"] == "holo-prism"
    assert kib_saved["season"] == "halloween"
    # Partial PUT must preserve previously saved Kib preferences
    assert kib_saved["keep_days"] == 30
    assert kib_saved["web_new_chats"] is True
    assert (
        client.put("/api/auth/me/preferences", json={"kib": {"style": "unknown-skin"}}, headers=kid).status_code == 422
    )
    assert client.put("/api/auth/me/preferences", json={"kib": {"season": "monsoon"}}, headers=kid).status_code == 422


def test_kib_prefs_accept_all_mascot_styles_and_seasons():
    from pydantic import ValidationError

    from backend.api.auth import KibPrefs

    defaults = KibPrefs()
    assert defaults.style == "neo-flat"
    assert defaults.season == "auto"
    for style in (
        "neo-flat",
        "monoline-cad",
        "pure-visor",
        "swiss-flat",
        "pixel-oled",
        "ink-paper",
        "anodized-glass",
        "liquid-glass",
        "matte-ceramic",
        "obsidian-carbon",
        "soft-vinyl",
        "holo-prism",
    ):
        assert KibPrefs(style=style).style == style
    for season in ("auto", "off", "winter", "newyear", "valentine", "spring", "summer", "halloween", "autumn"):
        assert KibPrefs(season=season).season == season
    with pytest.raises(ValidationError):
        KibPrefs(style="not-a-style")
    with pytest.raises(ValidationError):
        KibPrefs(season="not-a-season")
