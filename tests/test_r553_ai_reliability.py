"""Regression tests for Batch 1.1a (r553): AI pack lifecycle, Qwen3 budget, grounding, recipes & ACLs."""

from __future__ import annotations

import sqlite3
from types import SimpleNamespace

from backend.services import ai_conversations_db, ai_pack, gpu_queue, rag_documents, rag_grounding
from backend.services.rag_engine import RagSearchEngine


def test_ai_pack_idle_tick_respects_active_gpu_queue(monkeypatch) -> None:
    stopped = []
    monkeypatch.setattr(ai_pack, "in_use", lambda cfg: True)
    monkeypatch.setattr(ai_pack, "_ours_running", lambda: (True, True))
    monkeypatch.setattr(ai_pack, "pack_name", lambda: "kiboto-ovms")
    monkeypatch.setattr(ai_pack, "_docker", lambda method, path: (stopped.append(path), (204, {}))[1])
    monkeypatch.setitem(ai_pack._LAST_USE, "at", 0.0)

    monkeypatch.setattr(gpu_queue, "snapshot", lambda: {"active": {"chat": 1}, "waiting": {}})
    assert ai_pack.idle_tick({"idle_unload_minutes": 1}, indexing=False, clock=lambda: 9999.0) is False
    assert stopped == []

    monkeypatch.setattr(gpu_queue, "snapshot", lambda: {"active": {}, "waiting": {}})
    assert ai_pack.idle_tick({"idle_unload_minutes": 1}, indexing=False, clock=lambda: 9999.0) is True
    assert len(stopped) == 1


def test_ai_pack_wake_for_singleflight(monkeypatch) -> None:
    starts = []
    monkeypatch.setattr(ai_pack, "is_pack_url", lambda url: True)
    monkeypatch.setattr(ai_pack, "_ours_running", lambda: (True, False))
    monkeypatch.setattr(ai_pack, "pack_name", lambda: "kiboto-ovms")
    monkeypatch.setattr(ai_pack, "_docker", lambda method, path: (starts.append(path), (204, {}))[1])
    monkeypatch.setattr(ai_pack, "models_ready", lambda: True)
    monkeypatch.setattr(ai_pack, "_RUNNING", {"at": 0.0, "value": False})
    assert ai_pack.wake_for("http://kiboto-ovms:8000/v3", clock=lambda: 1000.0) is True
    assert len(starts) == 1
    # Cached running hit inside window skips Docker start
    assert ai_pack.wake_for("http://kiboto-ovms:8000/v3", clock=lambda: 1001.0) is True
    assert len(starts) == 1


def test_qwen3_and_gemma3_get_32k_context_budget() -> None:
    ram = 32 * 1024**3
    assert ai_conversations_db.get_dynamic_token_budget(model_name="qwen3-4b-int4", system_ram_bytes=ram) >= 6000
    assert ai_conversations_db.get_dynamic_token_budget(model_name="gemma3-4b", system_ram_bytes=ram) >= 6000


def test_rag_grounding_normalizes_comma_numbers_and_widens_source_window() -> None:
    long_prefix = "filler text " * 200  # > 1500 chars
    source = long_prefix + "The NAS backup completed with 1,500 files archived."
    res = rag_grounding.score_answer_grounding("The NAS backup archived 1500 files.", [{"chunk_text": source}])
    assert res["supported"] == 1
    assert res["score"] == 100


def test_recipe_metadata_does_not_fabricate_times() -> None:
    text = (
        "Pasta Recipe\nIngredients:\n- 200g pasta\n- 2 cloves garlic\nInstructions:\n1. Boil pasta\n2. Toss with garlic"
    )
    doc_type, _title, meta_out, _children, _parents = rag_documents.generate_contextual_hierarchical_chunks(
        file_name="pasta.txt",
        file_ext=".txt",
        raw_text=text,
    )
    assert doc_type == "recipe"
    assert meta_out.get("prep_time") == ""
    assert meta_out.get("cook_time") == ""
    assert meta_out.get("servings") == ""


def test_get_ai_chat_tools_filters_by_principal_scopes() -> None:
    from backend.api.media import get_ai_chat_tools

    limited = SimpleNamespace(
        username="guest",
        role_id="user",
        scopes=("shares:read",),
        has_scope=lambda s: s == "shares:read",
        has_any_scope=lambda *s: "shares:read" in s,
    )
    admin = SimpleNamespace(
        username="admin", role_id="superadmin", scopes=("*",), has_scope=lambda s: True, has_any_scope=lambda *s: True
    )
    lim_names = {t["name"] for t in get_ai_chat_tools(limited)["tools"]}
    adm_names = {t["name"] for t in get_ai_chat_tools(admin)["tools"]}
    assert "search_nas_knowledge" in lim_names
    assert "control_docker_container" not in lim_names
    assert "control_docker_container" in adm_names


def test_place_labels_scoped_per_principal(tmp_path) -> None:
    db_path = tmp_path / "rag.db"
    conn = sqlite3.connect(str(db_path))
    conn.execute(
        "CREATE TABLE indexed_files (file_id INTEGER PRIMARY KEY, canonical_path TEXT, visibility_tier TEXT, owner_username TEXT, share_name TEXT, allowed_users_csv TEXT)"
    )
    conn.execute("CREATE TABLE photo_assets (file_id INTEGER PRIMARY KEY, location_label TEXT)")
    conn.execute(
        "INSERT INTO indexed_files VALUES (1, '/mnt/user/homes/alice/a.jpg', 'user_home', 'alice', 'homes', '')"
    )
    conn.execute("INSERT INTO indexed_files VALUES (2, '/mnt/user/homes/bob/b.jpg', 'user_home', 'bob', 'homes', '')")
    conn.execute("INSERT INTO photo_assets VALUES (1, 'Paris, France')")
    conn.execute("INSERT INTO photo_assets VALUES (2, 'Tokyo, Japan')")
    conn.commit()
    conn.close()

    eng = object.__new__(RagSearchEngine)
    eng._get_conn = lambda readonly=True: sqlite3.connect(str(db_path))  # type: ignore[method-assign]
    assert eng._place_labels(None) == []

    alice = SimpleNamespace(username="alice", role_id="user", scopes=("shares:read",), has_any_scope=lambda *s: False)
    bob = SimpleNamespace(username="bob", role_id="user", scopes=("shares:read",), has_any_scope=lambda *s: False)
    alice_labels = eng._place_labels(alice)
    bob_labels = eng._place_labels(bob)
    assert "Paris, France" in alice_labels and "Tokyo, Japan" not in alice_labels
    assert "Tokyo, Japan" in bob_labels and "Paris, France" not in bob_labels
