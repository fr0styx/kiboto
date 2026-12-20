"""Boot the published installer as a visitor gets it. Never rebuild it or supply install answers."""

import argparse
import hashlib
import json
import re
import socket
import subprocess
import tempfile
import time
from pathlib import Path

REPO = "fr0styx/kiboto"
TAG = re.compile(r"v[0-9]+\.[0-9]+\.[0-9]+")


def release(request):
    if request != "latest" and not TAG.fullmatch(request):
        raise ValueError("Choose latest or a version tag such as v2.1.3")
    endpoint = "latest" if request == "latest" else f"tags/{request}"
    data = json.loads(subprocess.check_output(["gh", "api", f"repos/{REPO}/releases/{endpoint}"], timeout=60))
    tag = data["tag_name"]
    if data["draft"] or not TAG.fullmatch(tag) or (request != "latest" and tag != request):
        raise ValueError("Expected a published Kiboto release matching the requested version")
    return data


def public_file(tag, path):
    # Use the same public link as a visitor, without the token used for release metadata.
    url = f"https://github.com/{REPO}/releases/download/{tag}/{path.name}"
    subprocess.run(["curl", "-fsSL", "--retry", "3", "-o", str(path), url], check=True, timeout=600)


def signed_digest(tag, name, evidence):
    sums = evidence / "SHA256SUMS"
    bundle = evidence / "SHA256SUMS.sigstore.json"
    public_file(tag, sums)
    public_file(tag, bundle)
    identity = f"https://github.com/{REPO}/.github/workflows/ci.yml@refs/tags/{tag}"
    subprocess.run(
        [
            "cosign",
            "verify-blob",
            str(sums),
            "--bundle",
            str(bundle),
            "--certificate-identity",
            identity,
            "--certificate-oidc-issuer",
            "https://token.actions.githubusercontent.com",
        ],
        check=True,
        timeout=120,
    )
    matches = [line.split() for line in sums.read_text().splitlines() if line.split()[-1:] == [name]]
    if len(matches) != 1 or len(matches[0]) != 2 or not re.fullmatch("[0-9a-f]{64}", matches[0][0]):
        raise ValueError(f"Expected exactly one SHA-256 for {name} in the signed manifest")
    return matches[0][0]


def keyboard_prompt(text):
    # Debian's graphical installer, after the boot menu and before any password or disk prompt.
    screen = " ".join(text.lower().split())
    # Tesseract skips the highlighted row on the v2.1.5 screen. Use the title and the
    # question above the list, which stay visible whichever layout is selected.
    return "configure the keyboard" in screen and ("keymap to use" in screen or "keyboard layout" in screen)


def wait_for_installer(monitor, evidence):
    # QMP emits events between replies. Wait for each screendump to complete before reading it.
    def reply(key):
        while line := monitor.readline():
            message = json.loads(line)
            if "error" in message:
                raise RuntimeError(message["error"])
            if key in message:
                return
        raise RuntimeError("VM stopped before the installer appeared")

    reply("QMP")
    monitor.write(b'{"execute":"qmp_capabilities"}\n')
    reply("return")
    shot = evidence / "screen.png"
    request = {"execute": "screendump", "arguments": {"filename": str(shot), "format": "png"}}
    deadline = time.monotonic() + 300
    while time.monotonic() < deadline:
        monitor.write(json.dumps(request).encode() + b"\n")
        reply("return")
        text = subprocess.check_output(["tesseract", str(shot), "stdout", "--psm", "11"], text=True, timeout=20)
        (evidence / "screen.txt").write_text(text)
        if keyboard_prompt(text):
            return
        time.sleep(2)
    raise TimeoutError("Installer keyboard prompt not seen within five minutes")


def boot(iso, evidence):
    # Emulation needs no host device, writable disk, network or guest login.
    command = [
        "qemu-system-x86_64",
        "-accel",
        "tcg",
        "-m",
        "2048",
        "-nic",
        "none",
        "-display",
        "none",
        "-no-reboot",
        "-boot",
        "order=d",
        "-drive",
        f"file={iso},media=cdrom,format=raw,readonly=on",
        "-qmp",
        "stdio",
    ]
    client, guest = socket.socketpair()
    with client, guest, (evidence / "qemu.log").open("wb") as log:
        client.settimeout(30)
        with subprocess.Popen(command, stdin=guest, stdout=guest, stderr=log) as vm:
            guest.close()
            try:
                with client.makefile("rwb", buffering=0) as monitor:
                    wait_for_installer(monitor, evidence)
            finally:
                vm.kill()


def check(request, evidence):
    evidence.mkdir(parents=True)
    report = {"requested": request, "stage": "release", "passed": False}
    try:
        data = release(request)
        tag = data["tag_name"]
        name = f"kiboto-{tag}-install.iso"
        report.update(tag=tag, release_id=data["id"], asset=name)
        assets = [a for a in data["assets"] if a["name"] == name and a["state"] == "uploaded"]
        if len(assets) != 1 or assets[0]["size"] <= 0:
            raise ValueError(f"Missing or ambiguous public install image for {tag}")
        asset = assets[0]
        report.update(asset_id=asset["id"], size=asset["size"], stage="signed manifest")
        digest = signed_digest(tag, name, evidence)
        report.update(expected_sha256=digest, stage="download")
        if asset.get("digest") and asset["digest"] != f"sha256:{digest}":
            raise ValueError("Release asset digest differs from signed manifest")
        with tempfile.TemporaryDirectory() as folder:
            iso = Path(folder) / name
            public_file(tag, iso)
            with iso.open("rb") as f:
                actual = hashlib.file_digest(f, "sha256").hexdigest()
            report.update(sha256=actual)
            if actual != digest or iso.stat().st_size != asset["size"]:
                raise ValueError("Downloaded ISO differs from the signed release")
            report.update(stage="boot")
            boot(iso, evidence)
            report.update(stage="keyboard prompt", passed=True)
    finally:
        result = json.dumps(report, indent=2)
        (evidence / "result.json").write_text(result + "\n")
        print(result)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("release", help="latest or vX.Y.Z")
    parser.add_argument("evidence", type=Path, help="new directory for the report and installer screen")
    args = parser.parse_args()
    check(args.release, args.evidence.resolve())
