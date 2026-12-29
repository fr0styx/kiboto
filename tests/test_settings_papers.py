"""Round-trip a scan collection without consuming the settings file budget."""

import io
import stat
import zipfile

import pytest

from backend.services import backup_engine as engine


@pytest.fixture
def folder(tmp_path, monkeypatch):
    monkeypatch.setattr(engine, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(engine, "_copy_headscale", lambda: None)
    return tmp_path


def test_local_scans_in_both_locations_and_no_generic_art(folder, monkeypatch):
    docs = ["papers_inbox/copy.png", "papers_inbox/page.jpg", "papers_filed/2026/a.JPEG", "papers_filed/tax/return.png"]
    for rel in [*docs, "camera.jpg", "images/demo.png", "papers_inbox/.tmp-scan.jpg", "papers_inbox/unrelated/art.jpg"]:
        target = folder / rel
        target.parent.mkdir(exist_ok=True, parents=True)
        target.write_bytes(rel.encode())
    stream = engine.generate_backup_zip_stream(passphrase="disposable test")
    new = folder / "restored"
    monkeypatch.setattr(engine, "DATA_DIR", str(new))
    engine.restore_backup_archive(stream, passphrase="disposable test", snapshot=False)
    for rel in docs:
        assert (new / rel).read_bytes() == rel.encode()
        assert stat.S_IMODE((new / rel).stat().st_mode) == 0o600
    assert not (new / "camera.jpg").exists()
    assert not (new / "images").exists()
    assert not (new / "papers_inbox/unrelated").exists()
    assert not (new / "papers_inbox/.tmp-scan.jpg").exists()


def test_many_scans_round_trip_alongside_settings(folder, monkeypatch):
    scans = folder / "papers_inbox"
    scans.mkdir()
    (folder / "prefs.json").write_bytes(b"{}")
    for i in range(1001):
        (scans / f"scan-{i}.pdf").write_bytes(str(i).encode())
    stream = engine.generate_backup_zip_stream()
    new = folder / "new"
    monkeypatch.setattr(engine, "DATA_DIR", str(new))
    engine.restore_backup_archive(stream, snapshot=False, staged=True)
    engine.apply_staged_restore(str(new))
    assert (new / "prefs.json").read_bytes() == b"{}"
    for i in range(1001):
        assert (new / "papers_inbox" / f"scan-{i}.pdf").read_bytes() == str(i).encode()


def test_archive_caps_apply_separately_and_together(folder, monkeypatch):
    monkeypatch.setattr(engine, "MAX_PAPER_COUNT", 2)
    monkeypatch.setattr(engine, "MAX_MEMBER_COUNT", 2)
    for names in (
        ["papers_inbox/a.pdf", "papers_inbox/b.png", "papers_inbox/c.jpg"],
        ["a.txt", "b.txt", "c.txt"],
        ["a.txt", "b.txt", "papers_inbox/.a.jpg"],
        [str(i) for i in range(5)],
    ):
        data = io.BytesIO()
        with zipfile.ZipFile(data, "w") as z:
            for name in names:
                z.writestr(name, b"test")
        data.seek(0)
        with pytest.raises(ValueError, match="file count"):
            engine.restore_backup_archive(data, snapshot=False)
    monkeypatch.setattr(engine, "MAX_RESTORE_BYTES", 20)
    scans = folder / "papers_inbox"
    scans.mkdir()
    (scans / "photo.jpg").write_bytes(b"0" * 21)
    with pytest.raises(engine.BackupTooLarge):
        engine.generate_backup_zip_stream()


def test_category_named_like_system_cache_survives_but_unrelated_files_do_not(folder, monkeypatch):
    category = "papers_filed/Papers/2026/backups"
    saved = folder / category
    saved.mkdir(parents=True)
    (saved / "return.jpg").write_bytes(b"keep")
    (saved / "draft.tmp").write_bytes(b"skip")
    (saved / "stray.json").write_bytes(b"skip")
    (saved / "linked.pdf").symlink_to(saved / "return.jpg")
    (folder / "backups").mkdir()
    (folder / "backups/skip.pdf").write_bytes(b"skip")
    stream = engine.generate_backup_zip_stream(passphrase="test only")
    restored = folder / "restored"
    monkeypatch.setattr(engine, "DATA_DIR", str(restored))
    engine.restore_backup_archive(stream, passphrase="test only", snapshot=False, staged=True)
    assert engine.apply_staged_restore(str(restored))
    assert (restored / category / "return.jpg").read_bytes() == b"keep"
    assert [p.name for p in (restored / category).iterdir()] == ["return.jpg"]
    assert not (restored / "backups/skip.pdf").exists()


@pytest.mark.parametrize("nested", [False, True])
@pytest.mark.parametrize("existing", [False, True])
def test_staged_papers_refuse_linked_destination_and_undo_prior_replacements(folder, tmp_path, nested, existing):
    src = io.BytesIO()
    with zipfile.ZipFile(src, "w") as z:
        z.writestr("papers_inbox/good.jpg", b"next")
        z.writestr("papers_filed/Papers/return.png", b"paper")
    src.seek(0)
    engine.restore_backup_archive(src, staged=True, snapshot=False)
    earlier = folder / "papers_inbox/good.jpg"
    earlier.parent.mkdir()
    earlier.write_bytes(b"previous")
    outside = tmp_path.parent / (tmp_path.name + "-outside")
    outside.mkdir()
    link = folder / "papers_filed"
    if nested:
        link.mkdir()
        link = link / "Papers"
    link.symlink_to(outside, target_is_directory=True)
    destination = folder / "papers_filed/Papers/return.png"
    if existing:
        destination.parent.mkdir(exist_ok=True)
        destination.write_bytes(b"preserved")
    with pytest.raises(engine.RestoreNotApplied):
        engine.apply_staged_restore(str(folder))
    assert earlier.read_bytes() == b"previous"
    if existing:
        assert destination.read_bytes() == b"preserved"
    else:
        assert not destination.exists()
    link.unlink()
    engine.apply_staged_restore(str(folder))
    assert earlier.read_bytes() == b"next"
    assert destination.read_bytes() == b"paper"
