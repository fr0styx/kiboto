"""Kib's Paperwork view (later-paperwork): bills, receipts, contracts and statements from Kib's index,
with the dates and totals found in them, a folder offered inside the shared or own folder they are in,
totals per month and filters; only files the person may read; off until they turn it on."""

import sqlite3

import pytest

from backend.services import ai_access, kib_paperwork, rag_tags

ROWS = [
    # id, path, share, tier, owner, mtime, tags, text
    (
        1,
        "/mnt/user/Documents/scan/power-march.pdf",
        "documents",
        "public_share",
        "",
        3,
        "bill,year:2026",
        "Green Power Ltd\nInvoice date: 14.03.2026\nElectricity kWh used 312\nTotal due: EUR 84,20",
    ),
    (
        2,
        "/mnt/user/Documents/inbox/shop.pdf",
        "documents",
        "public_share",
        "",
        2,
        "bill",
        "Corner Shop receipt\n2026-03-02\nTotal: $12.50",
    ),
    (
        3,
        "/mnt/user/home/sam/Bank/april.pdf",
        "homes",
        "user_home",
        "sam",
        5,
        "bank,year:2026",
        "Account statement\nStatement date: 30.04.2026\nIBAN DE00 balance",
    ),
    (
        4,
        "/mnt/user/home/sam/Flat/lease.pdf",
        "homes",
        "user_home",
        "sam",
        1,
        "contract",
        "Tenancy agreement for the flat, rent, landlord, 01.01.2025",
    ),
    (
        5,
        "/mnt/user/home/den/Bills/game.pdf",
        "homes",
        "user_home",
        "den",
        9,
        "bill",
        "Game store receipt 2026-03-20 Total: $30.00",
    ),
    (6, "/mnt/user/Documents/notes.txt", "documents", "public_share", "", 8, "year:2026", "shopping list"),
    (
        7,
        "/mnt/user/home/sam/Private/tax.pdf",
        "homes",
        "user_home",
        "sam",
        7,
        "bill",
        "Tax office invoice 2026-03-05 Total: EUR 100,00",
    ),
]


class _Rag:
    def __init__(self, db):
        self.db = db

    @staticmethod
    def _build_rbac_clause(principal, alias="f"):
        return (f"({alias}.visibility_tier != 'user_home' OR {alias}.owner_username = ?)", [principal.username])

    def _get_conn(self, readonly=False):
        return sqlite3.connect(self.db)


class _Me:
    def __init__(self, username, skip=()):
        self.username = username
        self.kib_skip = skip


def _index(tmp_path):
    db = str(tmp_path / "rag.db")
    conn = sqlite3.connect(db)
    conn.executescript(
        """CREATE TABLE indexed_files (file_id INTEGER PRIMARY KEY, canonical_path TEXT, file_name TEXT, file_ext TEXT,
               share_name TEXT, visibility_tier TEXT, owner_username TEXT, mtime_ns INTEGER, parse_status TEXT);
           CREATE TABLE document_chunks (file_id INTEGER, chunk_index INTEGER, chunk_level TEXT, chunk_text TEXT,
               raw_chunk_text TEXT NOT NULL DEFAULT '');"""
    )
    rag_tags.ensure_schema(conn)
    for fid, path, share, tier, owner, mtime, tags, text in ROWS:
        name = path.rsplit("/", 1)[1]
        conn.execute(
            "INSERT INTO indexed_files VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'ok')",
            (fid, path, name, "." + name.rsplit(".", 1)[1], share, tier, owner, mtime * 1_000_000_000),
        )
        conn.execute("INSERT INTO document_chunks VALUES (?, 0, 'parent', 'whole text, never read', '')", (fid,))
        conn.execute("INSERT INTO document_chunks VALUES (?, 1, 'child', ?, '')", (fid, text))
        rag_tags.store(conn, fid, tags.split(","))
    conn.commit()
    conn.close()
    return _Rag(db)


def test_the_view_lists_only_paper_the_person_may_read_with_dates_and_totals(tmp_path):
    out = kib_paperwork.listing(_index(tmp_path), _Me("sam"))
    by_id = {it["id"]: it for it in out["items"]}
    # den's own folder and a plain note are not in it
    assert set(by_id) == {1, 2, 3, 4, 7}
    power = by_id[1]
    assert (power["kind"], power["date"], power["amount"], power["currency"]) == ("bill", "2026-03-14", 84.2, "EUR")
    assert power["category"] == "utilities"
    assert (power["root"], power["folder"]) == ("/mnt/user/Documents", "scan")
    assert by_id[3]["kind"] == "statement" and by_id[3]["root"] == "/mnt/user/home/sam"
    assert by_id[4]["kind"] == "contract" and by_id[4]["amount"] is None and by_id[4]["currency"] == ""
    assert out["counts"] == {"bill": 3, "statement": 1, "contract": 1}
    assert out["years"] == ["2026", "2025"]
    # newest date first
    assert [it["id"] for it in out["items"]][:2] == [3, 1]


def test_totals_per_month_add_up_each_currency(tmp_path):
    rag = _index(tmp_path)
    out = kib_paperwork.listing(rag, _Me("sam"), kind="bill", month="2026-03")
    assert [it["id"] for it in out["items"]] == [1, 7, 2]
    (march,) = out["months"]
    assert march["month"] == "2026-03" and march["count"] == 3
    assert march["totals"] == [{"currency": "EUR", "amount": 184.2}, {"currency": "USD", "amount": 12.5}]
    assert kib_paperwork.listing(rag, _Me("sam"), year="2025")["months"][0]["month"] == "2025-01"


STATEMENT = (
    "Contoso Bank\nAccount statement\nBank statement October 2026\nStatement date 31 October 2026\n"
    "Opening balance EUR 1,200.00\nCard payment Northwind EUR 49.45\nClosing balance EUR 1,350.55"
)
BILL = "Northwind Energy\nInvoice date: 15.11.2026\nIBAN DE00 1234 for your transfer\nTotal due: EUR 84,20"


def _paper(tmp_path, rows):
    """An index like Kib's: each chunk's text after the index's breadcrumb, and its own words beside it."""
    db = str(tmp_path / "paper.db")
    conn = sqlite3.connect(db)
    conn.executescript(
        """CREATE TABLE indexed_files (file_id INTEGER PRIMARY KEY, canonical_path TEXT, file_name TEXT, file_ext TEXT,
               share_name TEXT, visibility_tier TEXT, owner_username TEXT, mtime_ns INTEGER, parse_status TEXT);
           CREATE TABLE document_chunks (file_id INTEGER, chunk_index INTEGER, chunk_level TEXT, chunk_text TEXT,
               raw_chunk_text TEXT NOT NULL DEFAULT '');"""
    )
    rag_tags.ensure_schema(conn)
    for fid, name, tags, text, raw_kept in rows:
        conn.execute(
            "INSERT INTO indexed_files VALUES (?, ?, ?, '.pdf', 'documents', 'public_share', '', ?, 'ok')",
            (fid, f"/mnt/user/Documents/t5paper/{name}", name, fid * 1_000_000_000),
        )
        crumb = f"[Folder: t5paper | Doc: {text.splitlines()[0]} > {text.splitlines()[0]}]"
        conn.execute(
            "INSERT INTO document_chunks VALUES (?, 1, 'child', ?, ?)",
            (fid, f"{crumb}\n{text}", text if raw_kept else ""),
        )
        rag_tags.store(conn, fid, tags.split(","))
    conn.commit()
    conn.close()
    return _Rag(db)


def test_a_bank_statement_is_a_statement_with_its_closing_balance(tmp_path):
    rag = _paper(
        tmp_path,
        [
            (1, "statement.pdf", "bank,bill,year:2026", STATEMENT, True),
            (2, "power.pdf", "bill,bank,year:2026", BILL, True),
            (3, "old-index.pdf", "bank,bill", STATEMENT.replace("Contoso", "Fabrikam"), False),  # no own words kept
        ],
    )
    out = kib_paperwork.listing(rag, _Me("sam"))
    by_id = {it["id"]: it for it in out["items"]}
    st = by_id[1]
    assert (st["kind"], st["amount"], st["currency"], st["date"]) == ("statement", 1350.55, "EUR", "2026-10-31")
    assert st["sender"] == "Contoso Bank"  # the document's own first line, not the index's breadcrumb
    bill = by_id[2]  # an IBAN on a bill keeps it a bill
    assert (bill["kind"], bill["amount"], bill["sender"]) == ("bill", 84.2, "Northwind Energy")
    assert (by_id[3]["kind"], by_id[3]["amount"], by_id[3]["sender"]) == ("statement", 1350.55, "Fabrikam Bank")
    assert out["counts"] == {"bill": 1, "statement": 2, "contract": 0}
    # a balance is money held, not paid: the month counts the statement but adds only the bill
    months = {m["month"]: m for m in out["months"]}
    assert months["2026-10"]["count"] == 2 and months["2026-10"]["totals"] == []
    assert months["2026-11"]["totals"] == [{"currency": "EUR", "amount": 84.2}]


def test_statement_words_and_closing_balances_in_several_languages():
    kind = kib_paperwork.kind_of
    assert kind({"bank", "bill"}, "Kontoauszug Nr. 10/2026\nAlter Kontostand 1.200,00 EUR") == "statement"
    assert kind({"bank", "bill"}, "Invoice\nOpening hours 9-5\nIBAN FR76\nClosing balance due: 12.00") == "bill"
    assert kind({"bill", "bank"}, "Electricity bill", "relevé de compte octobre.pdf") == "statement"
    assert kind({"bill"}, "Bank statement") == "bill"  # without the bank tag nothing changes
    assert kind({"bank"}, "IBAN only") == "statement"
    cb = kib_paperwork.closing_balance
    assert cb("Neuer Kontostand: 1.350,55 €") == (1350.55, "EUR")
    assert cb("Closing balance: -$75.10") == (-75.1, "USD")
    assert cb("Solde final 2 048,00 EUR") == (2048.0, "EUR")
    assert cb("Opening balance EUR 1,200.00\nnothing closes here") == (None, "")


def test_folders_the_person_keeps_from_kib_stay_out(tmp_path):
    out = kib_paperwork.listing(_index(tmp_path), _Me("sam", ("/mnt/user/home/sam/Private/",)))
    assert 7 not in {it["id"] for it in out["items"]}


def test_a_locked_or_untagged_index_lists_nothing(tmp_path):
    db = str(tmp_path / "empty.db")
    sqlite3.connect(db).execute("CREATE TABLE indexed_files (file_id INTEGER)").connection.close()
    out = kib_paperwork.listing(_Rag(db), _Me("sam"))
    assert out["items"] == [] and out["months"] == [] and out["counts"] == {"bill": 0, "statement": 0, "contract": 0}


def test_the_folder_offered_stays_inside_the_shared_or_own_folder():
    root = kib_paperwork.root_of
    assert root("/mnt/user/Documents/a/b.pdf", "public_share", "documents", "") == "/mnt/user/Documents"
    assert root("/mnt/user/homes/sam/x.pdf", "user_home", "homes", "sam") == "/mnt/user/homes/sam"
    # no folder of that name: the file's own folder
    assert root("/srv/elsewhere/y.pdf", "public_share", "media", "") == "/srv/elsewhere"
    assert root("/z.pdf", "public_share", "", "") == "/"


def test_it_is_off_until_the_person_turns_it_on():
    assert kib_paperwork.is_on(None) is False
    assert kib_paperwork.is_on({"preferences": {"kib": {"paperwork": False}}}) is False
    assert kib_paperwork.is_on({"preferences": {"kib": {"paperwork": True}}}) is True


def _login(client, username, role_id, password="GoodPass123!"):
    from backend.users_db import create_user

    create_user(username, username, password, role_id=role_id)
    res = client.post("/api/auth/login", json={"username": username, "password": password})
    assert res.status_code == 200, res.text
    return {"Authorization": f"Bearer {res.json()['token']}"}


@pytest.fixture
def paperwork_off(client, auth_headers):
    client.put("/api/auth/me/preferences", json={"kib": {"paperwork": False}}, headers=auth_headers)
    yield
    client.put("/api/auth/me/preferences", json={"kib": {"paperwork": False}}, headers=auth_headers)


def test_the_route_is_off_until_turned_on_and_kids_only_look(
    client, auth_headers, paperwork_off, tmp_path, monkeypatch
):
    from backend.api import kib_paperwork as route
    from backend.services import rag_engine

    rag = _index(tmp_path)
    monkeypatch.setattr(rag_engine, "get_rag_engine", lambda: rag)
    monkeypatch.setattr(route.kib_paperwork, "listing", lambda r, p, k, y, m: {"on": True, "items": []})
    assert client.get("/api/ai/paperwork", headers=auth_headers).json() == {
        "on": False,
        "may_move": False,
        "items": [],
        "months": [],
        "counts": {},
        "years": [],
    }
    res = client.put("/api/auth/me/preferences", json={"kib": {"paperwork": True}}, headers=auth_headers)
    assert res.status_code == 200, res.text
    assert client.get("/api/ai/paperwork", headers=auth_headers).json()["may_move"] is True
    assert client.get("/api/ai/paperwork?kind=receipts", headers=auth_headers).status_code == 422

    monkeypatch.setattr(ai_access, "allowed", lambda principal, feature="chat": True)
    kid = _login(client, "kpw_kid", "kid")
    client.put("/api/auth/me/preferences", json={"kib": {"paperwork": True}}, headers=kid)
    res = client.get("/api/ai/paperwork", headers=kid)
    assert res.status_code == 200 and res.json()["on"] is True and res.json()["may_move"] is False
    guest = _login(client, "kpw_guest", "guest")
    assert client.get("/api/ai/paperwork", headers=guest).status_code == 403


def test_the_route_reads_the_real_index_listing(client, auth_headers, paperwork_off, tmp_path, monkeypatch):
    from backend.services import rag_engine

    rag = _index(tmp_path)
    monkeypatch.setattr(rag_engine, "get_rag_engine", lambda: rag)
    client.put("/api/auth/me/preferences", json={"kib": {"paperwork": True}}, headers=auth_headers)
    res = client.get("/api/ai/paperwork?kind=bill", headers=auth_headers)
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["on"] is True and body["counts"]["bill"] >= 1
    assert body["items"] and all(it["kind"] == "bill" for it in body["items"])
