"""SFTP-1: Kiboto ships its own rclone, pinned and checked, so wrong SFTP passwords reach its lockout.

Debian's rclone 1.60.1 cached the auth proxy's answer by user name: after one good sign-in, every
wrong password for that name was refused from the cache for 5 minutes without asking Kiboto's auth
proxy, so those guesses were never counted. rclone 1.75.0 keys the cache on the password too (its
changelog: "serve: Fix auth proxy using stale config parameters when making a backend"), and 1.76.0,
the version pinned, adds the kind of credential and asks again after 5 minutes. The real-rclone
test below shows it: a wrong password after a good one is handed to the auth proxy."""

import base64
import hashlib
import json
import os
import pathlib
import re
import shutil
import socket
import subprocess
import sys
import time

import pytest

from backend import rclone_bin
from backend.services import sftp_front

ROOT = pathlib.Path(__file__).resolve().parents[1]
PIN = ROOT / "packaging" / "rclone" / "pin.env"


def _pin() -> dict[str, str]:
    out = {}
    for line in PIN.read_text(encoding="utf-8").splitlines():
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            out[k] = v
    return out


def _fake(tmp_path, said: str, code: int = 0) -> str:
    fake = tmp_path / "rclone"
    fake.write_text(f"#!/bin/sh\necho '{said}'\nexit {code}\n")
    fake.chmod(0o755)
    return str(fake)


# --- which rclone -------------------------------------------------------------------------------
def test_kibotos_own_rclone_comes_first(tmp_path, monkeypatch):
    own = _fake(tmp_path, "rclone v1.76.0")
    monkeypatch.setattr(rclone_bin, "OWN", own)
    assert rclone_bin.path() == own


def test_without_its_own_the_one_on_path_is_used(tmp_path, monkeypatch):
    monkeypatch.setattr(rclone_bin, "OWN", str(tmp_path / "missing"))
    monkeypatch.setattr(rclone_bin.shutil, "which", lambda name, **_kw: "/opt/x/rclone" if name == "rclone" else None)
    assert rclone_bin.path() == "/opt/x/rclone"
    monkeypatch.setattr(rclone_bin.shutil, "which", lambda name, **_kw: None)
    assert rclone_bin.path() == "rclone"


def test_its_own_lives_beside_the_code():
    assert str(ROOT / "packaging" / "bin" / "rclone") == rclone_bin.OWN


def test_the_version_is_read_from_the_program(tmp_path):
    assert rclone_bin.version(_fake(tmp_path, "rclone v1.76.0")) == (1, 76, 0)
    assert rclone_bin.version(_fake(tmp_path, "rclone v1.60.1-DEV")) == (1, 60, 1)
    assert rclone_bin.version(_fake(tmp_path, "something else")) is None
    assert rclone_bin.version(_fake(tmp_path, "rclone v1.76.0", code=3)) is None
    assert rclone_bin.version(str(tmp_path / "nothing-here")) is None


def test_sftp_needs_a_new_enough_rclone(tmp_path):
    assert rclone_bin.why_not_for_sftp(_fake(tmp_path, "rclone v1.76.0")) == ""
    assert rclone_bin.why_not_for_sftp(_fake(tmp_path, "rclone v1.75.0")) == ""
    old = rclone_bin.why_not_for_sftp(_fake(tmp_path, "rclone v1.60.1"))
    assert "1.60.1 is too old" in old and "1.75.0" in old
    assert "could not be run" in rclone_bin.why_not_for_sftp(str(tmp_path / "nothing-here"))


def test_the_sftp_front_refuses_an_old_rclone(monkeypatch, capsys, tmp_path):
    monkeypatch.setattr(rclone_bin, "why_not_for_sftp", lambda binary="", **_kw: "rclone 1.60.1 is too old for SFTP")
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **kw: pytest.fail("rclone was started"))
    assert sftp_front.main(["2222", str(tmp_path / "cache")]) == 1
    assert "too old for SFTP" in capsys.readouterr().err


def test_the_sftp_command_runs_kibotos_own_rclone(monkeypatch):
    monkeypatch.setattr(rclone_bin, "path", lambda **_kw: "/app/packaging/bin/rclone")
    cmd = sftp_front.rclone_command(12222, "/tmp/c")
    assert cmd[:3] == ["/app/packaging/bin/rclone", "serve", "sftp"]


# --- the pin and how the image gets it ----------------------------------------------------------
def test_the_pin_names_one_version_its_hashes_and_its_signer():
    pin = _pin()
    assert re.fullmatch(r"v\d+\.\d+\.\d+", pin["RCLONE_VERSION"])
    major, minor, patch = (int(x) for x in pin["RCLONE_VERSION"][1:].split("."))
    assert (major, minor, patch) >= rclone_bin.SFTP_MINIMUM
    assert re.fullmatch(r"[0-9a-f]{64}", pin["RCLONE_SHA256_AMD64"])
    assert re.fullmatch(r"[0-9a-f]{64}", pin["RCLONE_SHA256_ARM64"])
    assert re.fullmatch(r"[0-9A-F]{40}", pin["RCLONE_SIGNER"])


def _primary_fingerprints(armored: str) -> list[str]:
    """The v4 fingerprints of the primary keys in an armoured key file (SHA-1 of the key packet)."""
    body = armored.split("\n\n", 1)[1]
    data = base64.b64decode("".join(ln for ln in body.splitlines() if ln and not ln.startswith(("=", "-----"))))
    out, i = [], 0
    while i < len(data):
        head = data[i]
        i += 1
        if head & 0x40:  # new format
            tag, n = head & 0x3F, data[i]
            i += 1
            if 192 <= n < 224:
                n, i = ((n - 192) << 8) + data[i] + 192, i + 1
            elif n == 255:
                n, i = int.from_bytes(data[i : i + 4], "big"), i + 4
        else:  # old format
            tag, size = (head >> 2) & 0xF, [1, 2, 4][head & 3]
            n, i = int.from_bytes(data[i : i + size], "big"), i + size
        if tag == 6:
            packet = data[i : i + n]
            out.append(hashlib.sha1(b"\x99" + n.to_bytes(2, "big") + packet).hexdigest().upper())
        i += n
    return out


def test_the_signing_key_kept_is_the_pinned_signer():
    armored = (ROOT / "packaging" / "rclone" / "signing-key.asc").read_text(encoding="utf-8")
    assert _pin()["RCLONE_SIGNER"] in _primary_fingerprints(armored)


def test_fetch_checks_the_signature_and_both_hashes():
    script = (ROOT / "packaging" / "rclone" / "fetch.sh").read_text(encoding="utf-8")
    assert "gpgv" in script and "VALIDSIG" in script and '"$RCLONE_SIGNER"' in script
    assert "sha256sum -c" in script and "BEGIN PGP SIGNED MESSAGE" in script


SUMS = ROOT / "tests" / "fixtures" / "rclone" / "SHA256SUMS-v1.76.1"


def test_the_kept_checksums_list_the_pinned_hashes():
    """The makers' signed SHA256SUMS of the pinned release, kept as it was downloaded."""
    pin = _pin()
    assert pin["RCLONE_VERSION"] == "v1.76.1", "raise the kept SHA256SUMS with the pin"
    text = SUMS.read_text(encoding="utf-8")
    signed = text.split("-----BEGIN PGP SIGNATURE-----")[0]
    for arch in ("AMD64", "ARM64"):
        line = f"{pin['RCLONE_SHA256_' + arch]}  rclone-v1.76.1-linux-{arch.lower()}.zip"
        assert line in signed.splitlines()


def _gpgv(tmp_path, signed_file):
    """gpgv over a file with only rclone's kept release key known to it: (exit code, status lines)."""
    gpgv = shutil.which("gpgv")
    if not gpgv:
        if os.environ.get("KIBOTO_NEEDS_GPGV"):
            pytest.fail("gpgv is needed here and is not installed")
        pytest.skip("no gpgv here")
    armored = (ROOT / "packaging" / "rclone" / "signing-key.asc").read_text(encoding="utf-8")
    body = armored.split("\n\n", 1)[1]
    keyring = tmp_path / "signing-key.gpg"
    keyring.write_bytes(
        base64.b64decode("".join(ln for ln in body.splitlines() if ln and not ln.startswith(("=", "-----"))))
    )
    home = tmp_path / "gnupg"
    home.mkdir(mode=0o700)
    run = subprocess.run(
        [gpgv, "--homedir", str(home), "--keyring", str(keyring), "--status-fd", "1", str(signed_file)],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    return run.returncode, run.stdout + run.stderr


def test_gpgv_takes_the_makers_signature(tmp_path):
    """gpgv (the one the image's build stage installs) accepts the release key's signature on the
    kept checksums and names the pinned key. The key and its signatures are old (DSA, SHA-1); a gpgv
    that ever refuses them stops the image build, so this says so first. CI's Debian 13 job runs it
    with KIBOTO_NEEDS_GPGV set; elsewhere it skips without gpgv."""
    code, said = _gpgv(tmp_path, SUMS)
    assert code == 0, said
    valid = [ln for ln in said.splitlines() if ln.startswith("[GNUPG:] VALIDSIG ")]
    assert valid and valid[0].split()[-1] == _pin()["RCLONE_SIGNER"], said


def test_a_changed_checksums_file_is_refused_by_gpgv(tmp_path):
    changed = tmp_path / "SHA256SUMS"
    changed.write_text(
        SUMS.read_text(encoding="utf-8").replace(_pin()["RCLONE_SHA256_AMD64"], "0" * 64), encoding="utf-8"
    )
    code, said = _gpgv(tmp_path, changed)
    assert code != 0
    assert "VALIDSIG" not in said


def test_the_image_brings_its_own_rclone_and_not_debians():
    dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    assert "sh /fetch/fetch.sh" in dockerfile
    assert "COPY --from=rclone-fetch /out/rclone ./packaging/bin/rclone" in dockerfile
    assert not re.search(r"^\s+rclone \\$", dockerfile, re.M)  # no Debian package
    install = (ROOT / "packaging" / "install.sh").read_text(encoding="utf-8")
    tools = re.search(r'^TOOLS="((?:[^"\\]|\\\n)*)"', install, re.M)
    assert tools and "rclone" not in tools.group(1).split()


# --- the real rclone: a wrong password after a good one goes to the auth proxy ------------------
def _real_rclone() -> str:
    binary = shutil.which(rclone_bin.path()) or ""
    if not binary or rclone_bin.why_not_for_sftp(binary):
        if os.environ.get("KIBOTO_OWN_RCLONE_IN_CI"):  # the CI job that installs it (ci.yml)
            pytest.fail("CI installs Kiboto's own rclone (packaging/rclone/fetch.sh); it is missing or too old")
        pytest.skip("Kiboto's own rclone is not here (it is in the image and in CI)")
    return binary


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


PROXY = """
import json, sys
req = json.loads(sys.stdin.read())
with open(sys.argv[1], "a", encoding="utf-8") as f:
    f.write(json.dumps({"user": req.get("user"), "pass": req.get("pass")}) + "\\n")
if req.get("user") == "sam" and req.get("pass") == "right-horse":
    sys.stdout.write(json.dumps({"type": "local", "_root": sys.argv[2]}))
    sys.exit(0)
sys.exit(1)
"""


def test_a_wrong_password_after_a_good_one_is_asked_of_kibotos_auth(tmp_path):
    binary = _real_rclone()
    files = tmp_path / "files"
    files.mkdir()
    (files / "hello.txt").write_text("hi")
    proxy, asked, conf = tmp_path / "proxy.py", tmp_path / "asked.log", tmp_path / "rclone.conf"
    proxy.write_text(PROXY)
    conf.write_text("")
    port = _free_port()
    server = subprocess.Popen(
        [binary, "serve", "sftp", "--addr", f"127.0.0.1:{port}", "--config", str(conf)]
        + ["--cache-dir", str(tmp_path / "cache"), "--auth-proxy", f"{sys.executable} {proxy} {asked} {files}"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        deadline = time.monotonic() + 60  # until it listens (it makes its host keys first)
        while time.monotonic() < deadline:
            with socket.socket() as s:
                if s.connect_ex(("127.0.0.1", port)) == 0:
                    break
            assert server.poll() is None, "rclone serve sftp ended"
            time.sleep(0.1)
        else:
            pytest.fail("rclone serve sftp never listened")

        def sign_in(password: str) -> subprocess.CompletedProcess:
            hidden = subprocess.run(
                [binary, "obscure", password], capture_output=True, text=True, timeout=60, check=True
            ).stdout.strip()
            return subprocess.run(
                [binary, "lsjson", ":sftp:", "--config", str(conf), "--sftp-host", "127.0.0.1"]
                + ["--sftp-port", str(port), "--sftp-user", "sam", "--sftp-pass", hidden]
                + ["--retries", "1", "--low-level-retries", "1", "--contimeout", "20s"],
                capture_output=True,
                text=True,
                timeout=120,
            )

        def tries() -> list[str]:
            lines = asked.read_text(encoding="utf-8").splitlines() if asked.exists() else []
            return [json.loads(line)["pass"] for line in lines]

        good = sign_in("right-horse")
        assert good.returncode == 0, good.stderr
        assert [e["Name"] for e in json.loads(good.stdout)] == ["hello.txt"]
        assert tries() == ["right-horse"]

        wrong = sign_in("wrong-horse")  # within the 5 minutes the good answer stays cached
        assert wrong.returncode != 0
        assert "wrong-horse" in tries(), "rclone refused the wrong password from its cache, never asking"

        again = sign_in("right-horse")  # the good one still works, from the cache
        assert again.returncode == 0, again.stderr
    finally:
        server.terminate()
        try:
            server.wait(timeout=10)
        except subprocess.TimeoutExpired:
            server.kill()
