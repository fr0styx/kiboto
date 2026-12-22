"""OPS-07: version tags publish :beta, promoted to :latest/:stable at once after their checks. The app's
Beta channel became Preview (tests/test_update_preview.py); :beta stays for installs from before it."""

from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import yaml

from backend.api import system

ROOT = Path(__file__).resolve().parent.parent


def _resp(status, payload):
    r = MagicMock()
    r.status_code = status
    r.json.return_value = payload
    return r


def _fresh():
    for v in system._last_update_check.values():
        v["data"], v["ts"] = None, 0.0


def test_stable_never_falls_back_to_an_unpromoted_tag(client, auth_headers):
    _fresh()
    with (
        patch(
            "httpx.AsyncClient.get", new_callable=AsyncMock, return_value=_resp(404, {"message": "Not Found"})
        ) as get,
        patch("backend.api.system._registry_digest", new_callable=AsyncMock, return_value=None),
    ):
        data = client.get("/api/system/updates?channel=stable&force=true", headers=auth_headers).json()
    assert data["channel"] == "stable"
    assert data["update_available"] is False
    assert get.await_count == 1  # no second request for /tags


def test_updating_on_preview_installs_the_offered_preview_build(client, auth_headers):
    """An install asking for Beta (from before Preview) gets Preview: the build its check offered, by
    digest, whatever Docker this machine has (the pulled image's version label is stubbed)."""
    digest = "sha256:" + "5" * 64
    offer = dict(channel="preview", latest_version="9b3d0f2", registry_digest=digest, update_available=True)
    with (
        patch("backend.api.system.check_system_updates", new_callable=AsyncMock, return_value=offer),
        patch(
            "backend.api.system._image_with_tag", new_callable=AsyncMock, return_value=system._IMAGE_REPO + ":preview"
        ),
        patch("backend.services.container_mutator.pull_container_image") as pull,
        patch("backend.services.self_updater.spawn_self_updater", return_value=True),
        patch("backend.api.system._local_repo_digests", return_value=[digest]),
        patch("backend.api.system._image_version_label", return_value="edge"),
        patch("backend.services.lxc_host.companion_records", return_value=[]),  # macOS: temporary folders under a link
        patch("backend.api.system._check_update_signature", new_callable=AsyncMock, return_value={"checked": True}),
        patch("backend.runtime.managed_host", return_value=False),
        patch("os.path.exists", return_value=True),
    ):
        body = {"channel": "beta", "confirmed_version": "9b3d0f2", "confirmed_digest": digest, "anyway": True}
        r = client.post("/api/system/updates/apply", json=body, headers=auth_headers)
    assert r.status_code == 200, r.text
    assert r.json()["channel"] == "preview"
    assert pull.call_args[0][0] == f"{system._IMAGE_REPO}@{digest}"


def test_version_tags_publish_beta_not_latest():
    ci = (ROOT / ".github" / "workflows" / "ci.yml").read_text()
    meta = ci[ci.index("Extract Docker metadata") : ci.index("Build and push the image for one architecture")]
    assert "value=beta,enable=${{ startsWith(github.ref, 'refs/tags/v') }}" in meta
    assert "value=latest" not in meta and "value=stable" not in meta and "{{major}}.{{minor}}" not in meta
    assert "prerelease: true" in ci


def test_every_release_is_promoted_at_once_after_its_checks():
    wf = yaml.safe_load((ROOT / ".github" / "workflows" / "promote.yml").read_text())
    on = wf.get("on") or wf.get(True)
    assert "schedule" in on and "skip_soak" in on["workflow_dispatch"]["inputs"]
    assert wf["env"]["SOAK_DAYS"] == "0"  # no soak since 1 Dec 2026: every release is the latest
    ci = (ROOT / ".github" / "workflows" / "ci.yml").read_text()
    release = ci[ci.index("create-release:") :]
    assert (
        'gh workflow run promote.yml --repo "$GITHUB_REPOSITORY" -f version="$GITHUB_REF_NAME" -f skip_soak=true'
        in release
    )
    assert "actions: write" in release[: release.index("steps:")]
    pick_steps = "\n".join(str(s.get("run", "")) for s in wf["jobs"]["pick"]["steps"])
    steps = "\n".join(str(s.get("run", "")) for s in wf["jobs"]["promote"]["steps"])
    assert "HOLD" in pick_steps and "pick" in wf["jobs"]["promote"]["needs"]
    assert "cosign verify" in steps
    assert ':latest${suffix}" -t "$image:stable${suffix}' in steps
    assert 'for image in "$IMAGE" "$OLD_IMAGE"' in steps  # the old name too, until 2.2
    assert "prerelease=false" in steps
