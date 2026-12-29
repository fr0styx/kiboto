"""What Kiboto put on the install stick, checked by Kiboto's own code (ADR 0027): installer.sh runs this in
the finished system, opened read-only from the stick after its checksum was found right.

    python3 -I stick.py <the stick> <v2.1.7, or own> <the system's sha256> <its list's sha256>

kiboto/stick.sums names the files with their checksums. For a release, Kiboto's build service must have
signed it for exactly that version (backend.services.native_bundle.verify_sums, the check of every
update). Then each file of the stick's kiboto and live folders must be on the list and be as the list
says, and none may be missing. The list's other lines (the start menu and what it starts, Debian's
packages and lists) are for a check from another computer: some programs that write sticks change those
files.

The last line it prints says what it found. Exit status 0: all is well; 11: the stick is not as it was
made; 12: not signed for this version; anything else: the check could not be made. An image somebody built
themselves ("own") has no signature, and installer.sh asks about it."""

import hashlib
import os
import re
import stat
import sys

DAMAGED, NOT_SIGNED = 11, 12
KIBOTO = "/var/cache/kiboto/image-bundle"  # where scripts/os_image_root.sh put Kiboto's files
LIST = "kiboto/stick.sums"
SIGNATURE = "kiboto/stick.sums.sigstore.json"
FOLDERS = ("kiboto", "live")
MOST = 1 << 20  # bytes: neither the list nor its signature comes near it
LINE = re.compile(r"([0-9a-f]{64})  ([^/\\\x00-\x1f][^\\\x00-\x1f]*)")


class Refused(Exception):
    def __init__(self, status: int, why: str) -> None:
        super().__init__(why)
        self.status = status


def small(stick: str, name: str) -> bytes:
    with open(os.path.join(stick, name), "rb") as f:
        data = f.read(MOST + 1)
    if len(data) > MOST:
        raise Refused(DAMAGED, f"{name} is larger than such a file can be")
    return data


def listed(text: bytes) -> dict[str, str]:
    """{path: checksum}. A line that is none, or a file named twice, is a damaged list."""
    out: dict[str, str] = {}
    try:
        lines = text.decode("utf-8").splitlines()
    except UnicodeDecodeError:
        raise Refused(DAMAGED, "the list of the stick's files cannot be read") from None
    for line in lines:
        m = LINE.fullmatch(line)
        if not m or m[2] in out or ".." in m[2].split("/"):
            raise Refused(DAMAGED, "the list of the stick's files is not in order")
        out[m[2]] = m[1]
    return out


def on_the_stick(stick: str) -> set[str]:
    """Every file of the two folders; only plain files and folders belong there."""

    def stop(error: OSError) -> None:
        raise error

    found = set()
    for folder in FOLDERS:
        # os.walk follows a link it is started with: what counts would then lie somewhere else
        if not os.path.lexists(os.path.join(stick, folder)):
            raise Refused(DAMAGED, f"missing on the install stick: {folder!r}")
        if not stat.S_ISDIR(os.lstat(os.path.join(stick, folder)).st_mode):
            raise Refused(DAMAGED, f"{folder!r} on the install stick is not a folder")
        for at, folders, files in os.walk(os.path.join(stick, folder), onerror=stop):
            for name in files + [d for d in folders if os.path.islink(os.path.join(at, d))]:
                path = os.path.join(at, name)
                short = os.path.relpath(path, stick)
                if not stat.S_ISREG(os.lstat(path).st_mode):
                    raise Refused(DAMAGED, f"{short!r} on the install stick is not a plain file")
                found.add(short)
    return found


def sha256(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(1 << 20):
            digest.update(chunk)
    return digest.hexdigest()


def compare(stick: str, names: dict[str, str], known: dict[str, str]) -> int:
    """The stick's files against the list; `known` are those whose checksum was worked out already."""
    for name, want in known.items():
        if names.get(name) != want:
            raise Refused(DAMAGED, f"the list of the stick's files is not of this install image ({name})")
    ours = {n for n in names if n.split("/", 1)[0] in FOLDERS}
    found = on_the_stick(stick) - {LIST, SIGNATURE}
    if ours - found:
        raise Refused(DAMAGED, f"missing on the install stick: {min(ours - found)!r}")
    if found - ours:
        raise Refused(DAMAGED, f"on the install stick, and not of this install image: {min(found - ours)!r}")
    for name in sorted(ours - known.keys()):
        if sha256(os.path.join(stick, name)) != names[name]:
            raise Refused(DAMAGED, f"changed on the install stick: {name!r}")
    return len(ours)


def signer(stick: str, sums: bytes, release: str) -> str:
    """Who signed the list: Kiboto's build service for this very version, or it is refused."""
    sys.path[:0] = [KIBOTO, f"{KIBOTO}/site-packages"]
    from sigstore.verify import Verifier

    from backend.services import native_bundle

    if not release or native_bundle.tag_of(release) != release:
        raise ValueError(f"not a version: {release!r}")
    # With the keys this Kiboto carries: no network is asked. Made first, by itself: when it cannot be made
    # (a clock before the keys' time), that says nothing about the signature
    verifier = Verifier.production(offline=True)
    try:
        signature = small(stick, SIGNATURE)
    except FileNotFoundError:
        raise Refused(
            NOT_SIGNED, f"the list of the stick's files has no signature, and must have one for {release}"
        ) from None
    try:
        return native_bundle.verify_sums(sums, signature, release, verifier)
    except native_bundle.Refused as e:
        raise Refused(NOT_SIGNED, " ".join(str(e).split())) from None


def main(stick: str, release: str, system: str, system_list: str) -> str:
    try:
        sums = small(stick, LIST)
    except FileNotFoundError:
        raise Refused(DAMAGED, f"missing on the install stick: {LIST!r}") from None
    by = "" if release == "own" else signer(stick, sums, release)
    count = compare(stick, listed(sums), {"live/filesystem.squashfs": system, "live/filesystem.sums": system_list})
    said = f"every file of Kiboto on the install stick is as it was made ({count} files)"
    return f"signed for {release}: {said}, by {by}" if by else f"whole: {said}"


if __name__ == "__main__":
    sys.dont_write_bytecode = True
    # the only place that can be written to is where this file lies: the installer's HOME is /, the system
    # it runs in is read-only, and sigstore keeps a copy of its keys in the home folder
    here = os.path.dirname(os.path.abspath(__file__))
    for name in [n for n in os.environ if n.startswith("XDG_")]:
        del os.environ[name]
    os.environ.update(HOME=here, DATA_DIR=f"{here}/data")
    try:
        print(main(*sys.argv[1:]), flush=True)
    except Refused as e:
        print(e, flush=True)
        sys.exit(e.status)
