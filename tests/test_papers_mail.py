"""Papers › From e-mail (later-papers): mailboxes, the looks at them and what they bring, against a
throwaway IMAP server on 127.0.0.1 (tests/papers_mail_fake.py); never a real mailbox."""

from __future__ import annotations

import io
import logging
import sqlite3
from pathlib import Path

import pytest
from fastapi import HTTPException
from PIL import Image

from backend import config, secret_box
from backend.api import papers as papers_api
from backend.api import papers_mail as api
from backend.auth import AuthenticatedPrincipal
from backend.errors import ApiError
from backend.services import calendar_store as cs
from backend.services import papers_mail as mail
from backend.services import papers_store as store
from backend.services import scheduler, ssrf_guard
from tests.papers_mail_fake import Box, FakeImap, client_context, make_cert
from tests.papers_mail_fake import mail as a_mail

PASSWORD = "app-pass-1234"
PDF = b"%PDF-1.4\n1 0 obj << /Type /Catalog >> endobj\ntrailer << /Root 1 0 R >>\n%%EOF\n"


def _png() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (8, 8), color=(40, 120, 200)).save(buf, format="PNG")
    return buf.getvalue()


def _person(uid: str, role: str = "share_user", scopes: list[str] | None = None) -> AuthenticatedPrincipal:
    return AuthenticatedPrincipal(
        {
            "user_id": uid,
            "username": uid,
            "role_id": role,
            "scopes": scopes if scopes is not None else ["shares:read", "shares:user_write"],
        }
    )


SAM = _person("sam")
SAM_WHO = cs.Who("sam", "adult", False)


@pytest.fixture
def papers(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    pool = tmp_path / "pool"
    (pool / "Documents").mkdir(parents=True)
    monkeypatch.setattr(store, "DB_PATH", str(tmp_path / "papers.db"))
    monkeypatch.setattr(store, "INBOX_DIR", str(tmp_path / "papers_inbox"))
    monkeypatch.setattr(store, "FILED_FALLBACK_DIR", str(tmp_path / "papers_filed"))
    monkeypatch.setattr(config, "POOL_PATH", str(pool))
    monkeypatch.setattr(config, "ALLOWED_BROWSE_ROOTS", [str(pool)])
    monkeypatch.setattr(mail, "_person", lambda uid: (cs.Who(uid, "adult", False), uid, False))
    told: list[tuple[str, str]] = []
    monkeypatch.setattr(mail, "tell_paused", lambda username, box: told.append((username, box)) or True)
    monkeypatch.setattr(mail, "_BUSY", set())
    return told  # who was told that a mailbox paused


@pytest.fixture
def imap(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """A fake mail server over TLS, which the tests' Kiboto trusts and may reach on 127.0.0.1."""
    cert = make_cert(tmp_path)
    box = Box()
    server = FakeImap(box, cert, tls=True)
    monkeypatch.setattr(mail, "_tls", lambda: client_context(cert[0]))
    monkeypatch.setattr(ssrf_guard, "validate_mail_host", lambda host: (True, ""))
    monkeypatch.setattr(ssrf_guard, "resolve_away_from_here", lambda host: (["127.0.0.1"], ""))
    yield box, server
    server.close()


def _form(server: FakeImap, **extra) -> dict:
    return {
        "host": "localhost",
        "port": server.port,
        "security": "tls",
        "username": "sam@example.com",
        "password": PASSWORD,
        "folder": "INBOX",
        **extra,
    }


def _add(server: FakeImap, **extra) -> dict:
    return mail.add_mailbox(SAM_WHO, _form(server, **extra))


def _rows(sql: str) -> list[sqlite3.Row]:
    conn = sqlite3.connect(store.DB_PATH)
    conn.row_factory = sqlite3.Row
    try:
        return conn.execute(sql).fetchall()
    finally:
        conn.close()


# --- adding a mailbox -----------------------------------------------------------------------------


async def test_a_person_adds_a_mailbox_and_the_password_is_sealed_and_never_shown(papers, imap, caplog):
    _box, server = imap
    caplog.set_level(logging.DEBUG)
    assert (await api.list_mailboxes(principal=SAM))["mailboxes"] == []
    assert not Path(store.DB_PATH).exists()  # off until a mailbox is added: nothing is made

    folders = await api.try_mailbox(api.MailboxTryIn(**_form(server)), principal=SAM)
    assert {"folder": "Entw&APw-rfe", "name": "Entwürfe"} in folders["folders"]
    assert folders["folders"][0]["folder"] == "INBOX"
    assert all(f["folder"] != "[Gmail]" for f in folders["folders"])  # \Noselect

    added = await api.add_mailbox(api.MailboxIn(**_form(server, every_min=30, max_mb=10)), principal=SAM)
    box = added["mailbox"]
    assert box["has_password"] is True and box["every_min"] == 30 and box["max_mb"] == 10
    assert box["after"] == "read" and box["paused"] is False
    assert PASSWORD not in repr(added)
    listed = await api.list_mailboxes(principal=SAM)
    assert listed["allowed"] is True and listed["max_mailboxes"] == 3 and PASSWORD not in repr(listed)
    sealed = _rows("SELECT sealed FROM papers_mailboxes")[0]["sealed"]
    assert secret_box.is_sealed(sealed) and PASSWORD not in sealed
    assert secret_box.unseal(sealed) == PASSWORD
    assert PASSWORD not in caplog.text and "sam@example.com" not in caplog.text

    # another person sees none of it
    assert (await api.list_mailboxes(principal=_person("alex")))["mailboxes"] == []
    with pytest.raises(ApiError) as other:
        await api.change_mailbox(box["id"], api.MailboxIn(every_min=5), principal=_person("alex"))
    assert other.value.status_code == 404


async def test_kids_and_guests_add_no_mailbox(papers, imap):
    _box, server = imap
    kid = _person("kim", role="kid")
    assert (await api.list_mailboxes(principal=kid))["allowed"] is False
    with pytest.raises(ApiError) as refused:
        await api.add_mailbox(api.MailboxIn(**_form(server)), principal=kid)
    assert refused.value.status_code == 403 and refused.value.error == "mail_not_for_you"
    with pytest.raises(ApiError):
        await api.check_mailbox("x", principal=kid)
    with pytest.raises(HTTPException) as guest:
        await api.list_mailboxes(principal=_person("g", role="guest"))
    assert guest.value.status_code == 403


async def test_a_wrong_password_or_folder_says_why_and_saves_nothing(papers, imap, caplog):
    _box, server = imap
    with pytest.raises(ApiError) as wrong:
        await api.add_mailbox(api.MailboxIn(**_form(server, password="not-it-9")), principal=SAM)
    assert wrong.value.status_code == 400 and wrong.value.error == "mail_signin"
    assert "not-it-9" not in str(wrong.value.detail) and "not-it-9" not in caplog.text
    with pytest.raises(ApiError) as folder:
        await api.add_mailbox(api.MailboxIn(**_form(server, folder="Nowhere")), principal=SAM)
    assert folder.value.error == "mail_folder"
    assert mail.mailboxes(SAM_WHO) == []


@pytest.mark.parametrize(
    ("change", "code"),
    [
        ({"host": "http://example.com/x"}, "mail_host"),
        ({"username": ""}, "mail_user"),
        ({"password": ""}, "mail_password"),
        ({"password": "a\r\nb"}, "mail_password"),
        ({"every_min": 7}, "mail_every"),
        ({"max_mb": 26}, "mail_size"),
        ({"after": "delete"}, "mail_after"),
        ({"security": "none"}, "mail_security"),
        ({"port": 0}, "mail_port"),
        ({"folder": "a\nb"}, "mail_folder"),
    ],
)
def test_what_a_mailbox_takes_is_checked(papers, imap, change, code):
    _box, server = imap
    with pytest.raises(mail.MailRefused) as refused:
        _add(server, **change)
    assert refused.value.code == code


def test_a_mail_server_on_this_machine_is_refused(papers):
    with pytest.raises(mail.MailRefused) as refused:
        mail.add_mailbox(SAM_WHO, {"host": "localhost", "username": "sam", "password": "x"})
    assert refused.value.code == "mail_host"
    with pytest.raises(mail.MailProblem) as problem:
        mail._sign_in({"host": "127.0.0.1", "port": 993, "security": "tls", "username": "u", "password": "p"})
    assert problem.value.code == "host"


def test_at_most_three_mailboxes_a_person(papers, imap):
    _box, server = imap
    for _ in range(3):
        _add(server)
    with pytest.raises(mail.MailRefused) as refused:
        _add(server)
    assert refused.value.status == 409 and refused.value.code == "mail_too_many"


# --- a look -----------------------------------------------------------------------------------------


def test_a_look_takes_pdf_and_picture_attachments_into_the_inbox(papers, imap):
    box, server = imap
    store.update_settings(SAM_WHO, auto_file_enabled=True, auto_file_threshold=0.5)  # still stays in the Inbox
    with_files = box.deliver(
        a_mail(
            "Your December bill",
            [
                ("bill.pdf", "application/pdf", PDF),
                ("scan.png", "image/png", _png()),
                ("tool.exe", "application/octet-stream", b"MZ"),
            ],
        )
    )
    plain = box.deliver(a_mail("Hello", []))
    too_big = box.deliver(a_mail("Huge", [("huge.pdf", "application/pdf", PDF + b"0" * (6 * 1024 * 1024))]))
    already_read = box.deliver(a_mail("Old", [("old.pdf", "application/pdf", PDF + b"old")]), seen=True)
    added = _add(server, max_mb=5)

    result = mail.check(added["id"], SAM_WHO)
    got = result["mailbox"]
    assert got["last_taken"] == 2 and got["taken"] == 2 and got["last_skipped"] == 1
    assert got["problem"] == "" and got["fails"] == 0 and got["last_ok_at"] > 0
    listed = store.list_papers(SAM_WHO, view="inbox")["items"]
    assert sorted(p["original_filename"] for p in listed) == ["bill.pdf", "scan.png"]
    assert all(p["status"] == "inbox" for p in listed)
    one = next(p for p in listed if p["original_filename"] == "bill.pdf")
    assert one["sender"] == "Harbour Insurance" and one["doc_date"] == "2026-12-01"
    assert mail.source_of(SAM_WHO, one["id"]) == {
        "from": "Harbour Insurance <bills@example.com>",
        "subject": "Your December bill",
        "date": "2026-12-01",
    }
    assert mail.source_of(cs.Who("alex"), one["id"]) is None

    assert box.flags(with_files) == {"\\Seen"}  # taken: marked read
    assert box.flags(plain) == set()  # no attachment: never touched
    assert box.flags(too_big) == set()  # nothing taken: left as it was
    assert box.flags(already_read) == {"\\Seen"}
    assert not any(c.split()[0] in ("EXPUNGE", "DELETE") or c == "UID EXPUNGE" for c in box.commands)

    fetched = box.commands.count("UID FETCH")
    again = mail.check(added["id"], SAM_WHO)["mailbox"]  # nothing new: no mail fetched twice
    assert again["last_taken"] == 0 and again["taken"] == 2
    assert box.commands.count("UID FETCH") == fetched
    box.deliver(a_mail("Next", [("next.jpg", "image/jpeg", b"\xff\xd8\xff\xe0" + b"j" * 40)]))
    assert mail.check(added["id"], SAM_WHO)["mailbox"]["last_taken"] == 1


async def test_a_paper_from_e_mail_says_which_mail_and_the_list_counts_paused_mailboxes(papers, imap):
    box, server = imap
    box.deliver(a_mail("Car insurance", [("policy.pdf", "application/pdf", PDF)]))
    added = _add(server)
    mail.check(added["id"], SAM_WHO)
    paper_id = store.list_papers(SAM_WHO, view="inbox")["items"][0]["id"]
    shown = await papers_api.get_paper(paper_id, principal=SAM)
    assert shown["paper"]["mail"]["subject"] == "Car insurance"
    listed = await papers_api.list_papers(principal=SAM)
    assert listed["mail_paused"] == 0
    with mail._writing() as conn:
        conn.execute("UPDATE papers_mailboxes SET paused = 1")
    assert (await papers_api.list_papers(principal=SAM))["mail_paused"] == 1


def test_the_same_file_twice_is_taken_once_and_both_mails_are_marked_read(papers, imap):
    box, server = imap
    first = box.deliver(a_mail("Bill", [("bill.pdf", "application/pdf", PDF)]))
    second = box.deliver(a_mail("Bill again", [("bill-copy.pdf", "application/pdf", PDF)]))
    added = _add(server)
    got = mail.check(added["id"], SAM_WHO)["mailbox"]
    assert got["last_taken"] == 1 and got["last_skipped"] == 0
    assert box.flags(first) == {"\\Seen"} and box.flags(second) == {"\\Seen"}


@pytest.mark.parametrize("can_move", [True, False])
def test_move_puts_the_mail_in_a_kiboto_folder_and_never_deletes(papers, imap, can_move):
    box, server = imap
    box.move = can_move
    uid = box.deliver(a_mail("Receipt", [("r.pdf", "application/pdf", PDF)]))
    added = _add(server, after="move")
    assert mail.check(added["id"], SAM_WHO)["mailbox"]["last_taken"] == 1
    assert [m[0] for m in box.folders["Kiboto"]] == [uid]
    if can_move:
        assert box.flags(uid) is None and "UID MOVE" in box.commands
    else:  # copied, and the original marked read: still there
        assert box.flags(uid) == {"\\Seen"} and "UID COPY" in box.commands
    assert not any(c.split()[0] in ("EXPUNGE", "DELETE") for c in box.commands)


def test_starttls_and_a_password_with_umlauts(papers, tmp_path, monkeypatch):
    cert = make_cert(tmp_path)
    box = Box(users={"sam@example.com": "Grüße-1234"})
    server = FakeImap(box, cert, tls=False)
    monkeypatch.setattr(mail, "_tls", lambda: client_context(cert[0]))
    monkeypatch.setattr(ssrf_guard, "validate_mail_host", lambda host: (True, ""))
    monkeypatch.setattr(ssrf_guard, "resolve_away_from_here", lambda host: (["127.0.0.1"], ""))
    try:
        box.deliver(a_mail("Bill", [("bill.pdf", "application/pdf", PDF)]))
        added = mail.add_mailbox(SAM_WHO, {**_form(server), "security": "starttls", "password": "Grüße-1234"})
        assert mail.check(added["id"], SAM_WHO)["mailbox"]["last_taken"] == 1
        assert "STARTTLS" in box.commands and "AUTHENTICATE" in box.commands
    finally:
        server.close()


def test_five_failed_looks_pause_the_mailbox_and_tell_its_person_once(papers, imap):
    box, server = imap
    added = _add(server)
    box.users["sam@example.com"] = "changed-on-the-server"
    told = papers
    for n in range(1, 7):
        got = mail.check(added["id"], SAM_WHO)["mailbox"]
        assert got["fails"] == n and got["problem"] == "signin"
    assert got["paused"] is True and told == [("sam", "sam@example.com")]
    assert mail.due(10**12) == []  # a paused mailbox is not looked at
    box.users["sam@example.com"] = PASSWORD
    resumed = mail.check(added["id"], SAM_WHO)["mailbox"]  # Check now resumes it
    assert resumed["paused"] is False and resumed["fails"] == 0 and resumed["problem"] == ""
    assert mail.due(10**12) == [added["id"]]


def test_a_server_that_does_not_answer_counts_as_a_failure(papers, imap):
    _box, server = imap
    added = _add(server)
    server.close()
    got = mail.check(added["id"], SAM_WHO)["mailbox"]
    assert got["problem"] == "connect" and got["fails"] == 1


def test_a_full_papers_stops_the_look(papers, imap, monkeypatch):
    box, server = imap
    box.deliver(a_mail("Bill", [("bill.pdf", "application/pdf", PDF)]))
    added = _add(server)
    monkeypatch.setattr(store, "MAX_PAPERS_PER_USER", 0)
    got = mail.check(added["id"], SAM_WHO)["mailbox"]
    assert got["problem"] == "full" and box.flags(1) == set()


def test_the_scheduler_looks_at_due_mailboxes_once_a_minute(papers, imap, monkeypatch):
    box, server = imap
    added = _add(server, every_min=15)
    box.deliver(a_mail("Bill", [("bill.pdf", "application/pdf", PDF)]))
    assert mail.tick(1000.0) == 1
    assert mail.due(1000.0 + 14 * 60) == [] and mail.due(1000.0 + 15 * 60) == [added["id"]]
    assert len(store.list_papers(SAM_WHO, view="inbox")["items"]) == 1

    ran: list[str] = []
    monkeypatch.setattr(scheduler, "on_its_own", lambda name, fn, *a: ran.append(name) or True)
    monkeypatch.setattr(scheduler, "_PAPERS_MAIL", {"at": 0.0})
    scheduler._maybe_papers_mail(5000.0)
    scheduler._maybe_papers_mail(5030.0)
    assert ran == ["papers mail"]
    scheduler._run_papers_mail(1000.0 + 15 * 60)  # what on_its_own runs
    assert mail.mailboxes(SAM_WHO)[0]["last_check_at"] == 1000.0 + 15 * 60


def test_nothing_is_read_while_nobody_added_a_mailbox(papers):
    assert mail.tick(1000.0) == 0 and mail.due(1000.0) == [] and mail.paused_count("sam") == 0
    assert not Path(store.DB_PATH).exists()
    store.get_settings(SAM_WHO)  # papers.db there, the mailbox tables not yet
    assert mail.mailboxes(SAM_WHO) == [] and mail.source_of(SAM_WHO, "p") is None


def test_a_busy_mailbox_is_not_looked_at_twice(papers, imap):
    _box, server = imap
    added = _add(server)
    mail._BUSY.add(added["id"])
    assert mail.check(added["id"], SAM_WHO) == {"busy": True}


def test_a_deleted_account_takes_its_mailboxes_with_it(papers, imap, monkeypatch):
    _box, server = imap
    added = _add(server)
    monkeypatch.setattr(mail, "_person", lambda uid: (None, "", True))
    assert mail.check(added["id"]) == {"busy": False}
    assert mail.mailboxes(SAM_WHO) == []


def test_whose_mailbox_may_be_looked_at(monkeypatch):
    from backend import helper_access, users_db

    people = {
        "a": {"status": "active", "role_id": "share_user", "scopes": ["shares:read"], "username": "sam"},
        "b": {"status": "active", "role_id": "admin", "scopes": ["*"], "username": "den"},
        "c": {"status": "disabled", "role_id": "share_user", "scopes": [], "username": "jo"},
        "d": {"status": "active", "role_id": "kid", "scopes": [], "username": "kim"},
        "e": {"status": "active", "role_id": helper_access.ROLE, "scopes": [], "username": "h"},
    }
    monkeypatch.setattr(users_db, "get_user_by_id", lambda uid: people.get(uid))
    assert mail._person("a") == (cs.Who("a", "adult", False), "sam", False)
    assert mail._person("b") == (cs.Who("b", "admin", True), "den", False)
    for uid in ("c", "d", "e"):
        assert mail._person(uid) == (None, "", False)
    assert mail._person("zz") == (None, "", True)


async def test_changing_and_removing_a_mailbox(papers, imap):
    box, server = imap
    box.deliver(a_mail("Bill", [("bill.pdf", "application/pdf", PDF)]))
    added = _add(server)
    mail.check(added["id"], SAM_WHO)
    changed = await api.change_mailbox(added["id"], api.MailboxIn(every_min=60, after="move"), principal=SAM)
    assert changed["mailbox"]["every_min"] == 60 and changed["mailbox"]["after"] == "move"
    assert _rows("SELECT last_uid FROM papers_mailboxes")[0]["last_uid"] == 1  # same folder: keeps its place
    moved = await api.change_mailbox(added["id"], api.MailboxIn(folder="Entw&APw-rfe"), principal=SAM)
    assert moved["mailbox"]["folder_name"] == "Entwürfe"
    assert _rows("SELECT last_uid FROM papers_mailboxes")[0]["last_uid"] == 0
    with pytest.raises(ApiError) as wrong:
        await api.change_mailbox(added["id"], api.MailboxIn(password="nope-nope"), principal=SAM)
    assert wrong.value.error == "mail_signin"
    tried = await api.try_mailbox(api.MailboxTryIn(mailbox_id=added["id"], **{"host": "localhost"}), principal=SAM)
    assert tried["folders"]  # the saved password signs in
    checked = await api.check_mailbox(added["id"], principal=SAM)
    assert checked["mailbox"]["id"] == added["id"]

    paper_id = store.list_papers(SAM_WHO, view="inbox")["items"][0]["id"]
    assert (await api.remove_mailbox(added["id"], principal=SAM)) == {"ok": True}
    assert mail.mailboxes(SAM_WHO) == [] and mail.source_of(SAM_WHO, paper_id) is None
    assert store.get_paper(SAM_WHO, paper_id)["id"] == paper_id  # the paper stays
    with pytest.raises(ApiError) as gone:
        await api.check_mailbox(added["id"], principal=SAM)
    assert gone.value.status_code == 404
    with pytest.raises(ApiError):
        await api.remove_mailbox(added["id"], principal=SAM)


def test_a_new_secret_key_reseals_the_passwords(papers, imap, monkeypatch):
    _box, server = imap
    added = _add(server)
    old = _rows("SELECT sealed FROM papers_mailboxes")[0]["sealed"]
    monkeypatch.setattr(secret_box, "_previous_secret", lambda: "old-key")
    monkeypatch.setattr(config, "SECRET_KEY", "old-key")
    with mail._writing() as conn:
        conn.execute("UPDATE papers_mailboxes SET sealed = ?", (secret_box.seal(PASSWORD),))
    monkeypatch.setattr(config, "SECRET_KEY", "new-key")
    assert mail.reseal() == 1
    monkeypatch.setattr(secret_box, "_previous_secret", lambda: "")
    now = _rows("SELECT sealed FROM papers_mailboxes")[0]["sealed"]
    assert now != old and secret_box.unseal(now) == PASSWORD
    assert mail.check(added["id"], SAM_WHO)["mailbox"]["problem"] == ""


def test_a_paused_mailbox_tells_its_person_in_their_language(monkeypatch):
    from backend.services import notifications, web_push

    pushed, mailed = [], []
    monkeypatch.setattr(notifications, "person_language", lambda u: "en")
    monkeypatch.setattr(web_push, "notify", lambda *a, **k: pushed.append((a, k)) or {"x": 201})
    monkeypatch.setattr(notifications, "notify_person", lambda *a, **k: mailed.append((a, k)) or False)
    assert mail.tell_paused("sam", "sam@example.com") is True
    assert pushed[0][1]["users"] == ["sam"] and "sam@example.com" in pushed[0][0][1]
    assert mailed[0][1]["text"]["title_key"] == "alert.papers_mail.paused_title"
    assert mail.tell_paused("", "x") is False


def test_folder_names_and_mail_notes():
    assert mail.folder_name("INBOX") == "INBOX"
    assert mail.folder_name("Entw&APw-rfe") == "Entwürfe"
    assert mail.folder_name("A&-B") == "A&B"
    assert mail.folder_name("&Ti1lhw-") == "中文"
    assert mail.folder_name("broken&") == "broken&"
    counts = mail.take_mail(SAM_WHO, "b", b"not a mail at all", 1024)
    assert counts == {"taken": 0, "skipped": 0, "found": 0}


def test_upload_hints_fill_only_what_the_file_does_not_say(papers):
    paper, filed = store.upload_paper(
        SAM_WHO,
        filename="note.txt",
        content=b"Northgrid Electric Utility GmbH\nInvoice date: 15 Jan 2026\nTotal 12.00 EUR",
        hints={"sender": "Mail Sender", "doc_date": "2026-12-01"},
        auto_file=False,
    )
    assert filed is False and paper["doc_date"] == "2026-01-15" and "Northgrid" in paper["sender"]
    bare, _ = store.upload_paper(SAM_WHO, filename="x.txt", content=b"hello there", hints={"sender": "Den"})
    assert bare["sender"] == "Den"


def test_ssrf_blocks_own_ip_container_subnets_host_gateway_and_mixed_dns(papers, monkeypatch):
    import ipaddress

    monkeypatch.setattr(ssrf_guard, "own_addresses", lambda: {"192.168.50.10"})
    monkeypatch.setattr(ssrf_guard, "_host_addresses", lambda: {"172.18.0.1"})
    monkeypatch.setattr(ssrf_guard, "container_networks", lambda: [ipaddress.ip_network("172.17.0.0/16")])
    for bad in ("192.168.50.10", "172.18.0.1", "172.17.0.5", "169.254.169.254", "127.0.0.1"):
        with pytest.raises(mail.MailRefused) as refused:
            mail.add_mailbox(SAM_WHO, {"host": bad, "username": "sam", "password": "x"})
        assert refused.value.code == "mail_host"
        with pytest.raises(mail.MailProblem) as prob:
            mail._resolve_host(bad)
        assert prob.value.code == "host"

    # Mixed DNS (public IP + loopback) must be refused
    monkeypatch.setattr(
        ssrf_guard,
        "_resolve_host_ips",
        lambda host: [ipaddress.ip_address("93.184.216.34"), ipaddress.ip_address("127.0.0.1")],
    )
    with pytest.raises(mail.MailProblem) as mixed:
        mail._resolve_host("rebind.example")
    assert mixed.value.code == "host"

    # A separate LAN mail server not on this machine or container bridge is allowed and pinned
    monkeypatch.setattr(ssrf_guard, "_resolve_host_ips", lambda host: [ipaddress.ip_address("192.168.50.99")])
    assert mail._resolve_host("mail.lan.example") == ["192.168.50.99"]


def test_dns_pinning_connects_to_pinned_ip_and_verifies_tls_for_original_hostname(papers, tmp_path, monkeypatch):
    import socket

    cert = make_cert(tmp_path)
    box = Box()
    server = FakeImap(box, cert, tls=True)
    monkeypatch.setattr(mail, "_tls", lambda: client_context(cert[0]))
    monkeypatch.setattr(ssrf_guard, "validate_mail_host", lambda host: (True, ""))
    monkeypatch.setattr(ssrf_guard, "resolve_away_from_here", lambda host: (["127.0.0.1"], ""))
    seen_addrs: list[tuple[str, int]] = []
    real_create = socket.create_connection

    def spy_create(address, *args, **kwargs):
        seen_addrs.append(address)
        return real_create(address, *args, **kwargs)

    monkeypatch.setattr(socket, "create_connection", spy_create)
    try:
        # Original hostname "localhost" matches cert SAN; socket connects directly to pinned "127.0.0.1"
        conn = mail._sign_in(_form(server, host="localhost"))
        mail._close(conn)
        assert seen_addrs == [("127.0.0.1", server.port)]
        # Original hostname "wrong-host.example" does NOT match cert SAN even though pinned to 127.0.0.1
        with pytest.raises(mail.MailProblem) as tls_err:
            mail._sign_in(_form(server, host="wrong-host.example"))
        assert tls_err.value.code == "tls"
    finally:
        server.close()


def test_lying_size_bounded_partial_fetch_and_attachment_cap(papers, imap, monkeypatch):
    box, server = imap
    added = _add(server)

    # 1. Server reports RFC822.SIZE = 0 -> rejected without fetching
    box.size_override = 0
    box.deliver(a_mail("ZeroSize", [("a.pdf", "application/pdf", PDF)]))
    got = mail.check(added["id"], SAM_WHO)["mailbox"]
    assert got["last_taken"] == 0 and got["last_skipped"] == 1

    # 2. Server lies with small RFC822.SIZE on a message exceeding MAX_MESSAGE_BYTES -> bounded partial fetch rejects it
    box.size_override = 50
    monkeypatch.setattr(mail, "MAX_MESSAGE_BYTES", 500)
    box.deliver(a_mail("BigLie", [("big.pdf", "application/pdf", PDF + b"x" * 1000)]))
    got2 = mail.check(added["id"], SAM_WHO)["mailbox"]
    assert got2["last_taken"] == 0 and got2["last_skipped"] == 1
    assert store.list_papers(SAM_WHO, view="inbox")["items"] == []

    # 3. Attachment cap: 25 distinct PDFs -> only MAX_ATTACHMENTS_PER_MAIL (20) ingested, 5 skipped, mail marked read
    box.size_override = None
    monkeypatch.setattr(mail, "MAX_MESSAGE_BYTES", 60 * 1024 * 1024)
    many = [(f"doc-{i}.pdf", "application/pdf", PDF + f"% {i}\n".encode()) for i in range(25)]
    uid = box.deliver(a_mail("Many", many))
    got3 = mail.check(added["id"], SAM_WHO)["mailbox"]
    assert got3["last_taken"] == mail.MAX_ATTACHMENTS_PER_MAIL == 20
    assert got3["last_skipped"] == 5
    assert box.flags(uid) == {r"\Seen"}


def test_papers_mail_routes_are_rate_limited(papers, imap, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from backend import rate_limit
    from backend.auth import get_current_principal

    _box, server = imap
    rate_limit.reset()
    app = FastAPI()
    app.include_router(api.router, prefix="/api")
    app.dependency_overrides[get_current_principal] = lambda: SAM
    monkeypatch.setattr(mail, "try_mailbox", lambda who, data, box_id="": {"folders": []})
    monkeypatch.setattr(mail, "add_mailbox", lambda who, data: {"id": "b1"})
    monkeypatch.setattr(mail, "check", lambda box_id, who: {"busy": False, "mailbox": {"id": box_id}})
    tc = TestClient(app)

    for _ in range(15):
        assert tc.post("/api/papers/mail/folders", json=_form(server)).status_code == 200
    assert tc.post("/api/papers/mail/folders", json=_form(server)).status_code == 429

    for _ in range(10):
        assert tc.post("/api/papers/mail/accounts", json=_form(server)).status_code == 201
    assert tc.post("/api/papers/mail/accounts", json=_form(server)).status_code == 429

    for _ in range(10):
        assert tc.post("/api/papers/mail/accounts/b1/check").status_code == 200
    assert tc.post("/api/papers/mail/accounts/b1/check").status_code == 429
    rate_limit.reset()


def test_remove_mailbox_mid_check_and_delete_paper_cleans_mail_items(papers, monkeypatch):
    monkeypatch.setattr(mail, "_resolve_host", lambda host: ["93.184.216.34"])
    monkeypatch.setattr(mail, "_check_sign_in", lambda cfg: None)
    who = cs.Who("u-race", "adult", False)
    box = mail.add_mailbox(
        who,
        {
            "username": "race@example.com",
            "host": "imap.example.com",
            "port": 993,
            "security": "tls",
            "password": "pw",
            "folder": "INBOX",
        },
    )
    box_id = box["id"]
    monkeypatch.setattr(mail, "_person", lambda uid: (who, "race", False))

    def _look_and_delete(owner, row):
        # Simulate mailbox removed while _look is running
        mail.remove_mailbox(owner, box_id)
        mail._remember(owner, box_id, "orphan-paper", {"from": "a@b.c", "subject": "hi", "date": "2026-01-01"})
        return {"taken": 1, "skipped": 0}

    monkeypatch.setattr(mail, "_look", _look_and_delete)
    res = mail.check(box_id, who=who, now=1000.0)
    assert res == {"busy": False, "mailbox": None}
    assert mail._read("SELECT * FROM papers_mail_items WHERE mailbox_id = ?", (box_id,)) == []

    # Now add a mailbox + paper + mail item and verify papers_store.delete_paper cleans papers_mail_items
    box2 = mail.add_mailbox(
        who,
        {
            "username": "race2@example.com",
            "host": "imap.example.com",
            "port": 993,
            "security": "tls",
            "password": "pw",
            "folder": "INBOX",
        },
    )
    paper, _ = store.upload_paper(who, filename="mail_doc.txt", content=b"mail text", scope="personal", auto_file=False)
    mail._remember(who, box2["id"], paper["id"], {"from": "a@b.c", "subject": "bill", "date": "2026-02-01"})
    assert mail._read("SELECT * FROM papers_mail_items WHERE paper_id = ?", (paper["id"],))
    store.delete_paper(who, paper["id"])
    assert mail._read("SELECT * FROM papers_mail_items WHERE paper_id = ?", (paper["id"],)) == []
