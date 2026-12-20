"""Exercise the real Gitea API and HTML form on isolated loopback."""

import base64
import hashlib
import json
import re
import sys
import time

import requests

ROOT = "http://127.0.0.1:3000"
USER = "phototest"
REPO = "/repos/phototest/gallery"
# 2 x 2 synthetic RGB image
PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAIAAAACCAIAAAD91JpzAAAAFklEQVR4nGNgZPrP8J+RIUJHjEvDDQAYHwMVA/BIswAAAABJRU5ErkJggg=="
)


def wait_until_ready():
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        try:
            if requests.get(ROOT + "/api/v1/version", timeout=3).ok:
                return
        except requests.ConnectionError:
            # The web server listens after database migrations.
            if time.monotonic() >= deadline:
                raise
        time.sleep(0.5)
    raise RuntimeError("Timed out waiting for Gitea")


def api(identity, method, path, **kwargs):
    response = requests.request(method, ROOT + "/api/v1" + path, auth=identity, timeout=20, **kwargs)
    response.raise_for_status()
    return response.json()


def create_private_release(identity):
    repo = api(
        identity,
        "POST",
        "/user/repos",
        json={"name": "gallery", "auto_init": True, "private": True, "default_branch": "main"},
    )
    assert repo["private"]
    release = api(
        identity,
        "POST",
        REPO + "/releases",
        json={"tag_name": "photo-v1", "name": "Recovery sample", "target_commitish": "main"},
    )
    api(
        identity,
        "POST",
        f"{REPO}/releases/{release['id']}/assets?name=sample.png",
        files={"attachment": ("sample.png", PNG, "image/png")},
    )


def verify(identity):
    assert api(identity, "GET", "/user")["login"] == USER
    release = api(identity, "GET", REPO + "/releases/tags/photo-v1")
    (asset,) = release["assets"]
    assert asset["name"] == "sample.png"
    link = asset["browser_download_url"]
    assert link.startswith(ROOT + "/")
    anonymous = requests.get(link, timeout=10)
    assert anonymous.status_code in (401, 403, 404) or "/user/login" in anonymous.url
    # Separate cookie jar, no API Authorization header or session from before recovery.
    with requests.Session() as session:
        form = session.get(ROOT + "/user/login", timeout=10)
        form.raise_for_status()
        token = re.search(r'name="_csrf"[^>]*value="([^"]+)"', form.text)
        data = {"user_name": identity[0], "password": identity[1]}
        if token:
            data["_csrf"] = token.group(1)
        login = session.post(ROOT + "/user/login", data=data, timeout=15)
        assert login.ok and "/user/login" not in login.url
        result = session.get(link, timeout=10)
        result.raise_for_status()
        assert result.content == PNG, "Private attachment changed"
        return {
            "release": release["id"],
            "attachment": asset["id"],
            "link": link,
            "sha256": hashlib.sha256(result.content).hexdigest(),
        }


if __name__ == "__main__":
    wait_until_ready()
    if sys.argv[1] != "ready":
        auth = (USER, sys.stdin.read())
        if sys.argv[1] == "create":
            create_private_release(auth)
        print(json.dumps(verify(auth)))
