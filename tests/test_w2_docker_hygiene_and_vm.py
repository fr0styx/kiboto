"""Tests for Wave 2 backend additions: Selective Docker Hygiene & VM PCI/Snapshot metadata."""

from __future__ import annotations

from unittest.mock import patch

import pytest


@pytest.fixture()
def admin_headers(auth_headers):
    return auth_headers


@pytest.fixture()
def viewer_headers(client, auth_headers):
    r = client.post(
        "/api/tokens",
        json={"name": "hygiene-viewer-test", "scopes": ["containers:read", "vms:read"]},
        headers=auth_headers,
    )
    assert r.status_code == 200, r.text
    raw_token = r.json().get("token") or r.json().get("raw_token")
    assert raw_token
    return {"Authorization": f"Bearer {raw_token}"}


def _sample_df():
    return {
        "Images": [
            {
                "Id": "sha256:" + "a" * 64,
                "RepoTags": ["unused-app:1.0"],
                "Containers": 0,
                "Size": 50_000_000,
                "Created": 1700000000,
            },
            {
                "Id": "sha256:" + "b" * 64,
                "RepoTags": ["<none>:<none>"],
                "Containers": 0,
                "Size": 10_000_000,
                "Created": 1700000100,
            },
            {
                "Id": "sha256:" + "c" * 64,
                "RepoTags": ["running-app:latest"],
                "Containers": 1,
                "Size": 90_000_000,
                "Created": 1700000200,
            },
            {
                "Id": "sha256:" + "d" * 64,
                "RepoTags": ["kiboto-rollback:old"],
                "Containers": 0,
                "Size": 80_000_000,
                "Created": 1700000300,
            },
        ],
        "Containers": [
            {
                "Id": "1" * 64,
                "Image": "running-app:latest",
                "ImageID": "sha256:" + "c" * 64,
                "State": "running",
                "Mounts": [{"Type": "volume", "Name": "active_vol"}],
            }
        ],
        "Volumes": [
            {
                "Name": "active_vol",
                "Driver": "local",
                "CreatedAt": "2026-01-01T00:00:00Z",
                "UsageData": {"RefCount": 1, "Size": 100_000},
            },
            {
                "Name": "orphan_data_vol",
                "Driver": "local",
                "CreatedAt": "2026-01-02T00:00:00Z",
                "UsageData": {"RefCount": 0, "Size": 25_000_000},
            },
            {
                "Name": "f" * 64,
                "Driver": "local",
                "CreatedAt": "2026-01-03T00:00:00Z",
                "UsageData": {"RefCount": 0, "Size": 5_000_000},
            },
        ],
        "BuildCache": [
            {
                "ID": "bc-unused",
                "Type": "regular",
                "Description": "RUN pip install",
                "InUse": False,
                "Size": 12_000_000,
                "LastUsedAt": "2026-01-04T00:00:00Z",
            },
            {
                "ID": "bc-inuse",
                "Type": "regular",
                "Description": "active layer",
                "InUse": True,
                "Size": 99_000_000,
                "LastUsedAt": "2026-01-05T00:00:00Z",
            },
        ],
    }


def test_docker_hygiene_rbac_and_inspection(client, admin_headers, viewer_headers):
    # Viewer lacks containers:manage -> 403
    r_denied = client.get("/api/docker/hygiene", headers=viewer_headers)
    assert r_denied.status_code == 403

    df = _sample_df()
    containers = df["Containers"]

    def fake_req(method: str, path: str, timeout: float = 20.0):
        if method == "GET" and path == "/system/df":
            return 200, df
        if method == "GET" and path.startswith("/containers/json"):
            return 200, containers
        raise AssertionError(f"Unexpected Docker call: {method} {path}")

    with (
        patch("backend.services.docker_cleanup._docker_request", side_effect=fake_req),
        patch("backend.services.docker_cleanup._protect_volumes", return_value=(0, "")),
    ):
        resp = client.get("/api/docker/hygiene", headers=admin_headers)

    assert resp.status_code == 200
    body = resp.json()
    img_ids = [i["id"] for i in body["images"]]
    assert "sha256:" + "a" * 64 in img_ids
    assert "sha256:" + "b" * 64 in img_ids
    assert "sha256:" + "c" * 64 not in img_ids  # active image excluded
    assert "sha256:" + "d" * 64 not in img_ids  # rollback image excluded
    dangling_map = {i["id"]: i["dangling"] for i in body["images"]}
    assert dangling_map["sha256:" + "b" * 64] is True
    assert dangling_map["sha256:" + "a" * 64] is False

    vol_names = [v["name"] for v in body["volumes"]]
    assert vol_names == ["orphan_data_vol", "f" * 64]
    assert "active_vol" not in vol_names
    assert body["volumes_protected"] is False
    assert "bind-mounted" in body["safety_warning"]
    assert body["build_cache"]["reclaimable_count"] == 1
    assert body["build_cache"]["reclaimable_bytes"] == 12_000_000
    assert body["totals"]["total_reclaimable_bytes"] == 50_000_000 + 10_000_000 + 25_000_000 + 5_000_000 + 12_000_000


def test_docker_hygiene_prune_validation_safety_and_execution(client, admin_headers, viewer_headers):
    # RBAC check
    assert (
        client.post("/api/docker/hygiene/prune", json={"prune_build_cache": True}, headers=viewer_headers).status_code
        == 403
    )

    # Rejects malformed/injection IDs with 400
    r_bad_img = client.post(
        "/api/docker/hygiene/prune",
        json={"image_ids": ["sha256:abc;rm -rf /"]},
        headers=admin_headers,
    )
    assert r_bad_img.status_code == 400

    r_bad_vol = client.post(
        "/api/docker/hygiene/prune",
        json={"volume_names": ["../etc/passwd"]},
        headers={**admin_headers, "X-Kiboto-Confirm": "docker.prune.volumes"},
    )
    assert r_bad_vol.status_code in (400, 409, 428)

    # Pruning volumes requires confirmation token when confirmation enforcement is active
    df = _sample_df()
    deleted_calls: list[tuple[str, str]] = []

    def fake_req(method: str, path: str, timeout: float = 60.0):
        if method == "GET" and path.startswith("/containers/json"):
            return 200, df["Containers"]
        if method == "GET" and path == "/images/json":
            return 200, df["Images"]
        if method == "DELETE":
            deleted_calls.append((method, path))
            return 200, {}
        if method == "POST" and path == "/build/prune?all=true":
            deleted_calls.append((method, path))
            return 200, {"SpaceReclaimed": 12_000_000}
        raise AssertionError(f"Unexpected call: {method} {path}")

    with (
        patch("backend.services.docker_cleanup._docker_request", side_effect=fake_req),
        patch("backend.services.docker_cleanup._protect_volumes", return_value=(0, "")),
        patch("backend.api.docker.confirm_or_raise") as mock_confirm,
    ):
        resp = client.post(
            "/api/docker/hygiene/prune",
            json={
                "image_ids": [
                    "sha256:" + "a" * 64,  # unused -> deleted
                    "sha256:" + "c" * 64,  # in-use -> skipped
                    "sha256:" + "d" * 64,  # rollback -> skipped
                ],
                "volume_names": [
                    "orphan_data_vol",  # unused -> deleted
                    "active_vol",  # mounted -> skipped
                ],
                "prune_build_cache": True,
            },
            headers=admin_headers,
        )

    assert resp.status_code == 200
    mock_confirm.assert_called_once()
    body = resp.json()
    assert body["removed_images"] == ["sha256:" + "a" * 64]
    assert len(body["skipped_images"]) == 2
    assert body["removed_volumes"] == ["orphan_data_vol"]
    assert body["skipped_volumes"] == [{"name": "active_vol", "reason": "Volume is mounted by a container."}]
    assert body["build_cache_reclaimed_bytes"] == 12_000_000
    assert body["reclaimed_bytes"] == 62_000_000
    assert ("DELETE", "/volumes/orphan_data_vol") in deleted_calls
    assert ("POST", "/build/prune?all=true") in deleted_calls


def test_docker_hygiene_prune_blocks_protected_volumes(client, admin_headers):
    with (
        patch("backend.services.docker_cleanup._protect_volumes", return_value=(409, "Reset kept volumes")),
        patch("backend.api.docker.confirm_or_raise"),
    ):
        resp = client.post(
            "/api/docker/hygiene/prune",
            json={"volume_names": ["orphan_data_vol"]},
            headers=admin_headers,
        )
    assert resp.status_code == 409
    assert "Reset kept volumes" in resp.json()["detail"]


def test_vm_pci_detects_primary_render_gpu(tmp_path):
    from backend.services import vm_pci

    dev_dir = tmp_path / "bus" / "pci" / "devices" / "0000:00:02.0"
    (dev_dir / "drm" / "renderD128").mkdir(parents=True)
    (dev_dir / "vendor").write_text("0x8086\n")
    (dev_dir / "device").write_text("0x7d55\n")
    (dev_dir / "class").write_text("0x030000\n")
    (dev_dir / "boot_vga").write_text("1\n")

    info = vm_pci._device("0000:00:02.0", str(tmp_path))
    assert info["render_nodes"] == ["renderD128"]
    assert info["is_primary_render_gpu"] is True

    secondary = tmp_path / "bus" / "pci" / "devices" / "0000:01:00.0"
    (secondary / "drm" / "renderD129").mkdir(parents=True)
    (secondary / "vendor").write_text("0x10de\n")
    (secondary / "device").write_text("0x2504\n")
    (secondary / "class").write_text("0x030000\n")
    (secondary / "boot_vga").write_text("0\n")

    info2 = vm_pci._device("0000:01:00.0", str(tmp_path))
    assert info2["render_nodes"] == ["renderD129"]
    assert info2["is_primary_render_gpu"] is False


def test_vm_snapshot_parent_and_current_tracking(client, tmp_path, admin_headers):
    disk = tmp_path / "disk.qcow2"
    disk.write_bytes(b"qcow2")
    meta_store: dict[str, dict] = {}
    vm_rec = {"id": "vm-tree", "name": "TreeVM", "state": "stopped", "disk_path": str(disk)}

    def fake_get_meta(_vm_id):
        return {k: dict(v) for k, v in meta_store.items()}

    def fake_save_meta(_vm_id, m):
        meta_store.clear()
        meta_store.update({k: dict(v) for k, v in m.items()})

    async def fake_qemu_img(*_args, **_kwargs):
        return None

    with (
        patch("backend.services.vm_qemu._load_vms", return_value=[vm_rec]),
        patch("backend.services.vm_qemu._is_qemu_process_alive", return_value=False),
        patch("backend.services.vm_qemu.save_fields"),
        patch("backend.api.vms._qemu_img_snapshot", side_effect=fake_qemu_img),
        patch("backend.api.vms._list_qcow2_snapshots", return_value=[]),
        patch("backend.api.vms._get_vm_snapshots_metadata", side_effect=fake_get_meta),
        patch("backend.api.vms._save_vm_snapshots_metadata", side_effect=fake_save_meta),
        patch("backend.api.vms.child_path", return_value=str(tmp_path)),
    ):
        assert (
            client.post("/api/vms/vm-tree/snapshots", json={"name": "base"}, headers=admin_headers).status_code == 200
        )
        assert (
            client.post("/api/vms/vm-tree/snapshots", json={"name": "child-a"}, headers=admin_headers).status_code
            == 200
        )
        assert client.post("/api/vms/vm-tree/snapshots/base/revert", json={}, headers=admin_headers).status_code == 200
        assert (
            client.post("/api/vms/vm-tree/snapshots", json={"name": "child-b"}, headers=admin_headers).status_code
            == 200
        )

        listed = client.get("/api/vms/vm-tree/snapshots", headers=admin_headers)
        assert listed.status_code == 200
        by_name = {s["name"]: s for s in listed.json()}
        assert by_name["base"]["parent"] == ""
        assert by_name["base"]["is_current"] is False
        assert by_name["child-a"]["parent"] == "base"
        assert by_name["child-a"]["is_current"] is False
        assert by_name["child-b"]["parent"] == "base"
        assert by_name["child-b"]["is_current"] is True


def test_docker_hygiene_prune_blocks_unresolved_ambiguous_rollback_and_list_failure(client, admin_headers):
    images = [
        {"Id": "sha256:" + "d" * 64, "RepoTags": ["kiboto-rollback:old"], "Size": 80_000_000},
        {"Id": "sha256:1234567890ab" + "1" * 52, "RepoTags": ["dup-a:1"], "Size": 10_000_000},
        {"Id": "sha256:1234567890ab" + "2" * 52, "RepoTags": ["dup-b:1"], "Size": 10_000_000},
    ]
    deleted: list[str] = []

    def fake_req(method: str, path: str, timeout: float = 60.0):
        if method == "GET" and path.startswith("/containers/json"):
            return 200, []
        if method == "GET" and path == "/images/json":
            return 200, images
        if method == "DELETE":
            deleted.append(path)
            return 200, {}
        raise AssertionError(f"Unexpected call: {method} {path}")

    with patch("backend.services.docker_cleanup._docker_request", side_effect=fake_req):
        resp = client.post(
            "/api/docker/hygiene/prune",
            json={
                "image_ids": [
                    "d" * 16,  # 16-char prefix of rollback image -> must be resolved and blocked
                    "e" * 16,  # unknown/unresolved ID -> must be skipped, NEVER forwarded to DELETE
                    "1234567890ab",  # ambiguous 12-char prefix matching 2 images -> must be skipped
                ]
            },
            headers=admin_headers,
        )
    assert resp.status_code == 200
    body = resp.json()
    assert body["removed_images"] == []
    assert deleted == []
    reasons = {item["id"]: item["reason"] for item in body["skipped_images"]}
    assert "Rollback" in reasons["d" * 16]
    assert "not found" in reasons["e" * 16].lower()
    assert "ambiguous" in reasons["1234567890ab"].lower()

    # If GET /images/json fails, prune must fail closed (500) rather than deleting blindly
    def fail_images(method: str, path: str, timeout: float = 60.0):
        if method == "GET" and path.startswith("/containers/json"):
            return 200, []
        if method == "GET" and path == "/images/json":
            return 503, {"message": "daemon busy"}
        raise AssertionError(f"Unexpected call: {method} {path}")

    with patch("backend.services.docker_cleanup._docker_request", side_effect=fail_images):
        r_fail = client.post(
            "/api/docker/hygiene/prune",
            json={"image_ids": ["d" * 16]},
            headers=admin_headers,
        )
    assert r_fail.status_code == 500
