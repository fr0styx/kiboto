"""The public ISO smoke test only boots bytes verified against the chosen release."""

import hashlib
import io
import json
import subprocess
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

import pytest
import yaml

from scripts import public_iso_check as smoke

TAG = "v2.1.3"
NAME = f"kiboto-{TAG}-install.iso"
ISO = b"the exact public install image"
SHA = hashlib.sha256(ISO).hexdigest()


@pytest.fixture
def public(monkeypatch):
    asset = {"id": 7, "name": NAME, "state": "uploaded", "size": len(ISO), "digest": f"sha256:{SHA}"}
    release = {"id": 23, "tag_name": TAG, "draft": False, "assets": [asset]}
    files = {"SHA256SUMS": f"{SHA}  {NAME}\n".encode(), "SHA256SUMS.sigstore.json": b"signature", NAME: ISO}
    calls = []
    booted = []

    def metadata(command, **kwargs):
        calls.append(command)
        return json.dumps(release)

    def run(command, **kwargs):
        assert kwargs["check"]
        calls.append(command)
        if command[0] == "curl":
            path = Path(command[command.index("-o") + 1])
            assert command[-1] == f"https://github.com/fr0styx/kiboto/releases/download/{TAG}/{path.name}"
            path.write_bytes(files[path.name])
        else:
            assert command[:2] == ["cosign", "verify-blob"]
            if files["SHA256SUMS.sigstore.json"] != b"signature":
                raise subprocess.CalledProcessError(1, command)

    monkeypatch.setattr(smoke.subprocess, "check_output", metadata)
    monkeypatch.setattr(smoke.subprocess, "run", run)
    monkeypatch.setattr(smoke, "boot", lambda path, evidence: booted.append(path.read_bytes()))
    return SimpleNamespace(asset=asset, release=release, calls=calls, booted=booted, files=files)


@pytest.mark.parametrize("request_tag,endpoint", [("latest", "latest"), (TAG, f"tags/{TAG}")])
def test_resolves_once_and_boots_only_the_exact_verified_bytes(tmp_path, public, request_tag, endpoint):
    evidence = tmp_path / "evidence"
    smoke.check(request_tag, evidence)
    assert public.calls[0] == ["gh", "api", f"repos/fr0styx/kiboto/releases/{endpoint}"]
    verify = public.calls[3]
    assert verify[verify.index("--certificate-identity") + 1] == (
        f"https://github.com/fr0styx/kiboto/.github/workflows/ci.yml@refs/tags/{TAG}"
    )
    assert verify[verify.index("--certificate-oidc-issuer") + 1] == "https://token.actions.githubusercontent.com"
    assert public.booted == [ISO]
    report = json.loads((evidence / "result.json").read_text())
    assert report["passed"] and report["tag"] == TAG and report["asset_id"] == 7 and report["sha256"] == SHA
    assert not list(evidence.glob("*.iso"))


@pytest.mark.parametrize(
    "problem", ["wrong_tag", "draft", "missing", "signature", "wrong_name", "duplicate", "api_digest", "corrupt"]
)
def test_rejects_unverified_images_before_boot_and_leaves_a_report(tmp_path, public, problem):
    if problem == "wrong_tag":
        public.release["tag_name"] = "v2.1.30"
    elif problem == "draft":
        public.release["draft"] = True
    elif problem == "missing":
        public.release["assets"] = []
    elif problem == "signature":
        public.files["SHA256SUMS.sigstore.json"] = b"invalid"
    elif problem == "wrong_name":
        public.files["SHA256SUMS"] = f"{SHA}  {NAME}.bak\n".encode()
    elif problem == "duplicate":
        public.files["SHA256SUMS"] *= 2
    elif problem == "api_digest":
        public.asset["digest"] = "sha256:" + "0" * 64
    elif problem == "corrupt":
        public.files[NAME] = b"?" + ISO[1:]
    evidence = tmp_path / "evidence"
    with pytest.raises((ValueError, subprocess.CalledProcessError)):
        smoke.check(TAG, evidence)
    assert not public.booted
    assert not json.loads((evidence / "result.json").read_text())["passed"]


def test_invalid_request_never_reaches_github(public):
    with pytest.raises(ValueError):
        smoke.release("v2.1.3/other")
    assert not public.calls


def test_vm_is_diskless_and_is_stopped_even_when_the_screen_check_fails(tmp_path, monkeypatch):
    iso = tmp_path / NAME
    start = MagicMock()
    vm = start.return_value.__enter__.return_value
    monkeypatch.setattr(smoke.subprocess, "Popen", start)
    monkeypatch.setattr(smoke, "wait_for_installer", Mock(side_effect=TimeoutError))
    with pytest.raises(TimeoutError):
        smoke.boot(iso, tmp_path)
    command = start.call_args.args[0]
    assert (
        command.count("-drive") == 1
        and command[command.index("-drive") + 1] == f"file={iso},media=cdrom,format=raw,readonly=on"
    )
    assert command[command.index("-nic") + 1] == "none" and "-kernel" not in command
    vm.kill.assert_called_once()


def test_boot_menu_is_not_a_pass_and_installer_evidence_survives(tmp_path, monkeypatch):
    monitor = Mock()
    monitor.readline = io.BytesIO(
        b'{"QMP":{}}\n{"return":{}}\n{"event":"RESET"}\n{"return":{}}\n{"return":{}}\n'
    ).readline
    # Actual v2.1.5 OCR omits the highlighted American English row.
    text = "kiboto\n\nConfigure the keyboard\n\nKeymap to use:\n\nAlbanian\n\nArabic"
    assert not smoke.keyboard_prompt("Configure the keyboard")
    read = Mock(side_effect=["Install Kiboto\nMore options", text])
    monkeypatch.setattr(smoke.subprocess, "check_output", read)
    monkeypatch.setattr(smoke.time, "sleep", lambda _: None)
    smoke.wait_for_installer(monitor, tmp_path)
    assert read.call_count == 2 and (tmp_path / "screen.txt").read_text() == text
    assert json.loads(monitor.write.call_args.args[0])["arguments"]["filename"] == str(tmp_path / "screen.png")


def test_workflow_only_runs_manually_and_retains_evidence_on_failure():
    path = Path(__file__).resolve().parents[1] / ".github/workflows/public-iso.yml"
    workflow = yaml.load(path.read_text(), Loader=yaml.BaseLoader)
    assert list(workflow["on"]) == ["workflow_dispatch"]
    assert workflow["permissions"] == {"contents": "read"}
    steps = workflow["jobs"]["public-iso"]["steps"]
    script = "\n".join(step.get("run", "") for step in steps)
    assert "scripts/public_iso_check.py" in script and "build_release_image" not in script
    upload = next(step for step in steps if step.get("uses", "").startswith("actions/upload-artifact@"))
    assert upload["if"] == "always()" and upload["with"]["retention-days"] == "30"
