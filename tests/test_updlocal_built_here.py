"""Apps whose image was built or loaded on this machine have no registry that could answer: when the
registry check finds nothing, "Check now" counts them as local, not as "could not be checked". Registry
images, and every app whose registry answers, are checked exactly as before."""

from backend.services import docker_updates


def _docker(images: dict, asked: list):
    def fake(method, path, **_kw):
        asked.append(path)
        if path.startswith("/images/"):
            ref = path[len("/images/") : -len("/json")]
            return (200, images[ref]) if ref in images else (404, {})
        return 500, {}  # the registry, through Docker: no answer

    return fake


def _check(monkeypatch, container, images):
    asked: list = []
    monkeypatch.setattr(docker_updates, "get_container_update_policy", lambda _n: "manual")
    monkeypatch.setattr(docker_updates, "_docker_request", _docker(images, asked))
    monkeypatch.setattr(docker_updates, "query_remote_registry_v2_manifest", lambda _img: None)
    return docker_updates._check_image_of(container), asked


def test_an_image_built_here_is_local(monkeypatch):
    res, _ = _check(
        monkeypatch,
        {"Names": ["/crm-web-1"], "Id": "c" * 64, "Image": "crm/web:local", "ImageID": "sha256:" + "1" * 64},
        {"sha256:" + "1" * 64: {"RepoDigests": [], "Config": {}}},
    )
    assert res["status"] == "local" and res["has_update"] is False
    assert res["status"] not in docker_updates._NO_ANSWER and res["error"] is None


def test_a_container_started_from_a_bare_image_id_is_local(monkeypatch):
    res, _ = _check(monkeypatch, {"Names": ["/model-server"], "Id": "d" * 64, "Image": "sha256:" + "2" * 64}, {})
    assert res["status"] == "local"


def test_the_image_it_really_runs_decides_even_after_its_tag_moved(monkeypatch):
    # the tag now points elsewhere (or nowhere); the running image has no registry digest
    res, _ = _check(
        monkeypatch,
        {"Names": ["/runner"], "Id": "e" * 64, "Image": "runner", "ImageID": "sha256:" + "3" * 64},
        {"sha256:" + "3" * 64: {"RepoDigests": []}},
    )
    assert res["status"] == "local"


def test_a_registry_image_whose_registry_does_not_answer_is_still_unchecked(monkeypatch):
    img = "ghcr.io/example/app:1.2"
    res, asked = _check(
        monkeypatch,
        {"Names": ["/app"], "Id": "f" * 64, "Image": img, "ImageID": "sha256:" + "4" * 64},
        {"sha256:" + "4" * 64: {"RepoDigests": ["ghcr.io/example/app@sha256:" + "5" * 64]}},
    )
    assert res["status"] in docker_updates._NO_ANSWER
    assert any(p.startswith("/distribution/") for p in asked)


def test_when_docker_does_not_answer_about_the_image_the_check_runs_as_before(monkeypatch):
    res, asked = _check(
        monkeypatch,
        {"Names": ["/app2"], "Id": "a" * 64, "Image": "example/app2:3", "ImageID": "sha256:" + "6" * 64},
        {},
    )
    assert res["status"] != "local"
    assert any(p.startswith("/distribution/") for p in asked)
