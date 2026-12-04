"""Resolves every built-in catalog image to the digest its tag points at today and writes
backend/services/catalog_digests.json. Run at release time: apps then install the exact image
that shipped (and soaked) with that Kiboto version; updates still follow the tag.

    python scripts/pin_catalog_images.py            # refresh every entry
    python scripts/pin_catalog_images.py --missing  # only images without an entry
    python scripts/pin_catalog_images.py --check    # no lookups: fails when an image has no entry

Helper images Kiboto runs on its own are pinned here too. The app image scanner (Trivy) is pinned only
after its signature checks out with cosign (installed on the releasing machine): its project signs
every release from its own CI, and a scanner gets to read every app's image.
"""

import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from backend.services.catalog_templates import CURATED_APP_CATALOG  # noqa: E402
from backend.services.image_ref import split_ref  # noqa: E402

LOCK = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "backend", "services", "catalog_digests.json"
)
ACCEPT = ", ".join(
    [
        "application/vnd.oci.image.index.v1+json",
        "application/vnd.docker.distribution.manifest.list.v2+json",
        "application/vnd.oci.image.manifest.v1+json",
        "application/vnd.docker.distribution.manifest.v2+json",
    ]
)


# images whose pin waits for a good signature: image -> (certificate issuer, signer identity pattern)
SIGNED = {
    "aquasec/trivy": (
        "https://token.actions.githubusercontent.com",
        r"^https://github\.com/aquasecurity/trivy/\.github/workflows/.+",
    ),
}


def check_signature(image: str, digest: str) -> None:
    """For an image in SIGNED: cosign verifies its signature for exactly this digest, or RuntimeError."""
    name = image.rsplit(":", 1)[0] if ":" in image.rsplit("/", 1)[-1] else image
    if name not in SIGNED:
        return
    issuer, identity = SIGNED[name]
    cmd = ["cosign", "verify", "--certificate-oidc-issuer", issuer, "--certificate-identity-regexp", identity]
    try:
        done = subprocess.run([*cmd, f"{name}@{digest}"], capture_output=True, text=True, timeout=120, check=False)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise RuntimeError(f"cosign could not run ({e}); not pinned") from None
    if done.returncode != 0:
        raise RuntimeError("the signature did not verify: " + (done.stderr or done.stdout).strip()[-300:])


def catalog_images() -> list[str]:
    from backend.services import ai_pack, app_scan_trivy, malware_scan, vm_desktop

    # the AI pack's model servers are pulled through pinned() too (ai_pack.stream_install), and so are
    # the app image scanner (app_scan_trivy.image_ref) and Kiboto's helpers: the remote desktop relay
    # (vm_desktop.desired) and ClamAV (malware_scan.desired)
    out = {ai_pack.IMAGE, app_scan_trivy.IMAGE, vm_desktop.IMAGE, malware_scan.IMAGE} | {
        str(v["image_hint"]) for v in ai_pack.VENDOR_BACKENDS.values() if ":" in str(v.get("image_hint") or "")
    }
    for app in CURATED_APP_CATALOG:
        if app.get("image"):
            out.add(app["image"])
        for svc in (app.get("stack_services") or {}).values():
            if isinstance(svc, dict) and svc.get("image"):
                out.add(svc["image"])
    return sorted(out)


def _token(challenge: str) -> str | None:
    """Anonymous bearer token from a registry's WWW-Authenticate challenge."""
    fields = dict(re.findall(r'(\w+)="([^"]*)"', challenge))
    if "realm" not in fields:
        return None
    query = "&".join(f"{k}={urllib.request.quote(v)}" for k, v in fields.items() if k in ("service", "scope"))
    with urllib.request.urlopen(f"{fields['realm']}?{query}", timeout=20) as r:
        data = json.loads(r.read())
    return data.get("token") or data.get("access_token")


def resolve(image: str) -> str:
    registry, repo, tag, _ = split_ref(image)
    host = "registry-1.docker.io" if registry == "docker.io" else registry
    url = f"https://{host}/v2/{repo}/manifests/{tag}"
    headers = {"Accept": ACCEPT}
    for _ in range(2):
        req = urllib.request.Request(url, method="HEAD", headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                digest = r.headers.get("Docker-Content-Digest")
                if not digest:
                    raise RuntimeError("no digest header")
                return digest
        except urllib.error.HTTPError as e:
            if e.code != 401 or "Authorization" in headers:
                raise
            tok = _token(e.headers.get("WWW-Authenticate", ""))
            if not tok:
                raise
            headers["Authorization"] = f"Bearer {tok}"
    raise RuntimeError("unreachable")


def unpinned(lock: dict[str, str], images: list[str]) -> list[str]:
    """The images pulled through pinned() that the lock has no digest for (they would follow the tag)."""
    return [img for img in images if img not in lock]


def check(lock: dict[str, str], images: list[str]) -> int:
    """The release step after pinning: 1 (and the images named) when one is still unpinned."""
    missing = unpinned(lock, images)
    for img in missing:
        print(f"UNPINNED {img}")
    print(f"{len(images) - len(missing)} of {len(images)} images pinned")
    return 1 if missing else 0


def main() -> int:
    only_missing = "--missing" in sys.argv
    try:
        with open(LOCK, encoding="utf-8") as f:
            lock = json.load(f)
    except (OSError, ValueError):
        lock = {}
    images = catalog_images()
    if "--check" in sys.argv:
        return check(lock, images)
    failed = []
    for img in images:
        if only_missing and img in lock:
            continue
        try:
            digest = resolve(img)
            check_signature(img, digest)
            lock[img] = digest
            print(f"ok   {img} {lock[img][:19]}")
        except Exception as e:  # noqa: BLE001 - report and carry on
            failed.append(img)
            print(f"FAIL {img}: {e}")
    lock = {k: lock[k] for k in sorted(lock) if k in images}
    with open(LOCK, "w", encoding="utf-8") as f:
        json.dump(lock, f, indent=2)
        f.write("\n")
    print(f"{len(lock)} of {len(images)} images pinned; {len(failed)} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
