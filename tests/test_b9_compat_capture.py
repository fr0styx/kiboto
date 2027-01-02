"""Compatibility evidence. Synthetic rows stay in temporary directories."""

import json
import shutil
from pathlib import Path

import pytest

from backend.hardware.pal import truenas_api as api
from scripts import compat_capture as capture
from scripts import compat_trains as trains


def _answers(path):
    return {
        "/system/info": {"version": "TrueNAS-27.0.1"},
        "/pool": [{"name": "private", "healthy": True, "size": 42, "status": "ONLINE"}],
        "/pool/dataset?limit=500": [{"type": "FILESYSTEM", "pool": "private", "id": "private/secret"}],
        "/sharing/smb": [{"name": "secret", "path": "/mnt/private/secret"}],
        "/sharing/nfs": [{"paths": ["/mnt/private/secret"]}],
        "/zfs/snapshot?limit=5000": [
            {
                "id": "private/secret@auto-private",
                "properties": {"creation": {"rawvalue": "1712345678", "source": "private"}},
            },
            {"dataset": "private/secret", "snapshot_name": "next", "properties": {"creation": {"value": 1712345778}}},
        ],
    }[path]


def test_replay_recordings():
    for folder in (trains.ROOT / "truenas").glob("*/"):
        assert trains.replay_truenas(folder)


def test_strict_qualification_requires_real_parser_outputs(tmp_path, monkeypatch):
    monkeypatch.setattr(trains, "ROOT", tmp_path)
    monkeypatch.setattr(
        trains, "_get", lambda url: [{"version": "7.4.0"}] if url == trains.UNRAID_FEED else [{"name": "TS-27.0.1"}]
    )
    unraid = tmp_path / "unraid" / "7.4.0" / "emhttp"
    unraid.mkdir(parents=True)
    for name in ("var.ini", "disks.ini", "shares.ini"):
        (unraid / name).write_text('version="7.4.0"' if name == "var.ini" else "sample")
    folder = Path(capture.capture_truenas("https://example.org", "test", str(tmp_path / "truenas"), get=_answers))
    assert trains.main(["--require-truenas"]) == 0
    for name in capture.TRUENAS_PATHS:
        path = folder / name
        saved = path.read_text()
        path.write_text('[{"placeholder":true}]')
        assert trains.main(["--require-truenas"]) == 1
        path.write_text(saved)
    monkeypatch.setattr(api, "list_snapshots", lambda: [])
    assert trains.main(["--require-truenas"]) == 1


def test_partial_or_malformed_recordings_do_not_count(tmp_path, monkeypatch):
    monkeypatch.setattr(trains, "ROOT", tmp_path)
    root = tmp_path / "truenas"
    folder = Path(capture.capture_truenas("https://example.org", "test", str(root), get=_answers))
    assert trains.recorded("truenas") == {"27.0"}
    assert "private" not in "".join(p.read_text() for p in folder.iterdir())
    recorded = json.loads((folder / "zfs_snapshot.json").read_text())
    assert recorded == [
        {"id": "pool_1/ds_1@snap_1", "properties": {"creation": {"rawvalue": "1700000000"}}},
        {"dataset": "pool_1/ds_1", "snapshot_name": "snap_2", "properties": {"creation": {"value": 1700000000}}},
    ]
    assert trains.replay_truenas(folder) == [
        {"dataset": "pool_1/ds_1", "name": "snap_1", "created": 1700000000.0},
        {"dataset": "pool_1/ds_1", "name": "snap_2", "created": 1700000000.0},
    ]
    (folder / "sharing_smb.json").write_text("[]")
    assert not trains.recorded("truenas")
    for text in ("{}", "broken", "[{}]"):
        (folder / "sharing_smb.json").write_text(text)
        assert not trains.recorded("truenas")
    (folder / "sharing_smb.json").unlink()
    assert not trains.recorded("truenas")


def test_missing_or_unknown_lines_hold_qualification(monkeypatch, tmp_path):
    monkeypatch.setattr(
        trains, "_get", lambda url: [{"version": "7.4.0"}] if url == trains.UNRAID_FEED else [{"name": "TS-27.0.1"}]
    )
    monkeypatch.setattr(trains, "recorded", lambda name: {"7.4"} if name == "unraid" else set())
    report = tmp_path / "status"
    assert trains.main(["--summary", str(report)]) == 0
    assert trains.main(["--require-truenas"]) == 1
    monkeypatch.setattr(trains, "recorded", lambda name: set())
    assert trains.main([]) == 1
    monkeypatch.setattr(trains, "_get", lambda url: [])
    assert trains.main([]) == 1
    assert "unverified" in report.read_text()
    assert trains.report(["7.4"], [], {"7.4"}, set())[1]
    assert not trains.report(["7.4"], ["27.0"], {"7.4"}, {"27.0"})[1]


@pytest.mark.parametrize(
    ("group", "index", "bad"),
    [
        ("pool", 0, {"name": None, "size": None}),
        ("pool", 0, {"name": False}),
        ("pool", 0, {"name": " "}),
        ("pool", 0, {"size": "42"}),
        ("pool", 0, {"size": 0}),
        ("pool", 0, {"size": True}),
        ("pool", 0, {"allocated": None}),
        ("pool", 0, {"free": []}),
        ("pool", 0, {"healthy": "false"}),
        ("pool", 0, {"status": "private-host"}),
        ("pool_dataset", 0, {"pool": None}),
        ("pool_dataset", 0, {"id": []}),
        ("pool_dataset", 0, {"type": None}),
        ("pool_dataset", 0, {"mountpoint": 123}),
        ("sharing_smb", 0, {"name": None}),
        ("sharing_smb", 0, {"path": 42}),
        ("sharing_smb", 0, {"enabled": "true"}),
        ("sharing_nfs", 0, {"paths": None}),
        ("sharing_nfs", 0, {"paths": ["/mnt/private", False]}),
        ("sharing_nfs", 0, {"paths": "/mnt/private"}),
        ("sharing_nfs", 0, {"path": "/mnt/"}),
        ("zfs_snapshot", 0, {"id": None}),
        ("zfs_snapshot", 0, {"id": "private/secret@"}),
        ("zfs_snapshot", 0, {"properties": {"creation": {"rawvalue": False, "value": 100}}}),
        ("zfs_snapshot", 0, {"properties": {"creation": "invalid"}}),
        ("zfs_snapshot", 1, {"dataset": 123}),
        ("zfs_snapshot", 1, {"snapshot_name": ["private"]}),
    ],
)
def test_reject_source_placeholders_before_scrubbing(tmp_path, group, index, bad):
    endpoint = capture.TRUENAS_PATHS[group + ".json"][0]

    def get(path):
        answer = _answers(path)
        if path == endpoint:
            answer[index].update(bad)
        return answer

    with pytest.raises(SystemExit):
        capture.capture_truenas("https://example.org", "test", str(tmp_path), get=get)
    assert not list(tmp_path.iterdir())


def test_legacy_share_and_snapshot_shapes_survive_scrubbing(tmp_path):
    def get(path):
        if path == "/sharing/nfs":
            return [{"path": "/mnt/private/secret", "enabled": False}]
        if path == "/zfs/snapshot?limit=5000":
            return [
                {
                    "name": "private/secret@auto",
                    "dataset": "private/secret",
                    "snapshot_name": "auto",
                    "properties": {"creation": {"rawvalue": "1700001234", "value": "human-readable"}},
                }
            ]
        answer = _answers(path)
        if path == "/pool/dataset?limit=500":
            answer.append({"type": "VOLUME", "pool": "private", "id": "private/vol", "mountpoint": None})
        return answer

    recording = Path(capture.capture_truenas("https://example.org", "test", str(tmp_path), get=get, legacy=True))
    assert trains.replay_truenas(recording) == [{"dataset": "pool_1/ds_1", "name": "snap_1", "created": 1700000000.0}]


def test_capture_requires_tls_and_complete_responses(tmp_path):
    with pytest.raises(SystemExit):
        capture.capture_truenas("http://example.org", "test", str(tmp_path), get=_answers)
    with pytest.raises(SystemExit):
        capture.capture_truenas(
            "https://example.org", "test", str(tmp_path), get=lambda path: [] if path == "/pool" else _answers(path)
        )
    with pytest.raises(SystemExit, match="creation"):
        capture.capture_truenas(
            "https://example.org",
            "test",
            str(tmp_path),
            get=lambda path: [{"id": "pool@snap"}] if "snapshot" in path else _answers(path),
        )
    assert not list(tmp_path.iterdir())


def test_rpc_capture_and_sign_in_failure(tmp_path, monkeypatch):
    from contextlib import nullcontext
    from types import SimpleNamespace

    from websockets.sync import client

    sent = []
    login = {"response_type": "SUCCESS"}

    def answer(timeout):
        request = sent[-1]
        method = request["method"]
        if method == "auth.login_ex":
            result = login
        else:
            result = _answers(next(path for path, call in capture.RPC.items() if call[0] == method))
        return json.dumps({"id": request["id"], "result": result})

    def connect(url, **kwargs):
        assert url == "wss://example.org/api/current"
        return nullcontext(SimpleNamespace(send=lambda text: sent.append(json.loads(text)), recv=answer))

    monkeypatch.setattr(client, "connect", connect)
    monkeypatch.setenv("TRUENAS_USER", "operator")
    monkeypatch.setenv("TRUENAS_API_KEY", "example-key")
    assert capture.main(["truenas", "--url", "https://example.org", "--out", str(tmp_path)]) == 0
    assert trains.replay_truenas(tmp_path / "27.0.1")
    assert len(sent) == 7
    assert sent[-1]["method"] == "pool.snapshot.query"
    assert sent[-1]["params"] == [[], {"limit": 5000, "extra": {"properties": ["creation"]}}]
    login.clear()
    with pytest.raises(SystemExit, match="sign-in"):
        capture.capture_truenas("https://example.org", "example-key", str(tmp_path))
    assert len(sent) == 8


def test_only_the_captured_release_counts(tmp_path, monkeypatch):
    monkeypatch.setattr(trains, "ROOT", tmp_path)
    root = tmp_path / "truenas"
    folder = Path(capture.capture_truenas("https://example.org", "test", str(root), get=_answers))
    (root / "28.0.1").symlink_to(folder, target_is_directory=True)
    shutil.copytree(folder, root / "29.0.1")
    assert trains.recorded("truenas") == {"27.0"}
    assert json.loads((folder / "version.json").read_text()) == {"version": "27.0.1"}
    (folder / "version.json").unlink()
    assert not trains.recorded("truenas")


@pytest.mark.parametrize("name", ["pool.json", "version.json"])
def test_linked_capture_files_do_not_count(tmp_path, monkeypatch, name):
    monkeypatch.setattr(trains, "ROOT", tmp_path)
    folder = Path(capture.capture_truenas("https://example.org", "test", str(tmp_path / "truenas"), get=_answers))
    original = (folder / name).rename(tmp_path / name)
    (folder / name).symlink_to(original)
    assert not trains.recorded("truenas")


def test_unraid_version_and_files_belong_to_the_recording(tmp_path, monkeypatch):
    monkeypatch.setattr(trains, "ROOT", tmp_path)
    root = tmp_path / "unraid"
    files = root / "7.4.0" / "emhttp"
    files.mkdir(parents=True)
    for name in ("var.ini", "disks.ini", "shares.ini"):
        (files / name).write_text('version="7.4.0"' if name == "var.ini" else "sample")
    shutil.copytree(files, root / "7.5.0" / "emhttp")
    assert trains.recorded("unraid") == {"7.4"}
    original = (files / "shares.ini").rename(tmp_path / "shares.ini")
    (files / "shares.ini").symlink_to(original)
    assert not trains.recorded("unraid")
