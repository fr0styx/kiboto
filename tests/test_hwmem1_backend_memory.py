"""The backend's memory at start and at rest (hardware budget backend-memory).

What only some requests need is loaded or built when the first of them comes.
"""

import json
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _loaded_after_start(*names: str) -> dict[str, bool]:
    """Which of `names` a fresh interpreter holds once backend.main is imported."""
    code = (
        "import json, sys\n"
        "import backend.main  # noqa: F401\n"
        f"print(json.dumps({{n: n in sys.modules for n in {list(names)!r}}}))\n"
    )
    env = {**os.environ, "PYTHONPATH": ROOT, "TESTING": "1"}
    out = subprocess.run(
        [sys.executable, "-c", code], cwd=ROOT, env=env, capture_output=True, text=True, timeout=240, check=True
    )
    return json.loads(out.stdout.strip().splitlines()[-1])


def test_the_response_schemas_wait_for_the_api_document():
    """About 1,000 documentation-only models (some 15 MB) are not loaded by a start."""
    assert _loaded_after_start("backend.models.responses") == {"backend.models.responses": False}


def test_the_api_document_still_has_the_response_schemas():
    from backend.api_docs import iter_routes
    from backend.main import app

    doc = app.openapi()
    assert "backend.models.responses" in sys.modules
    op = doc["paths"]["/api/v1/auth/passkeys/{pk_id}"]["delete"]
    schema = op["responses"]["200"]["content"]["application/json"]["schema"]
    assert schema == {"$ref": "#/components/schemas/PasskeyDeleteResponse"}
    documented = [r for _, r in iter_routes() if r.response_model is None and r.responses]
    assert documented and all(r.response_field is None for r in documented)


def _two_prefix_app():
    from fastapi import APIRouter, FastAPI

    from backend.route_prefix import ask_only_under_prefix

    inner = APIRouter(prefix="/things")

    @inner.get("")
    def things():
        return "all"

    @inner.get("/{name}")
    def thing(name: str):
        return name

    api = APIRouter()
    api.include_router(inner)
    app = FastAPI()
    app.include_router(api, prefix="/api", include_in_schema=False)
    app.include_router(api, prefix="/api/v1")

    @app.get("/")
    def page():
        return "page"

    assert ask_only_under_prefix(app.router) == 2
    old, new = (r for r in app.router.routes if hasattr(r, "original_router"))
    return app, old, new


def test_a_router_builds_its_routes_only_for_its_own_paths():
    """Before, the first page load built the whole API's request state twice (/api and /api/v1)."""
    from fastapi.testclient import TestClient

    app, old, new = _two_prefix_app()
    client = TestClient(app)
    assert client.get("/").json() == "page"
    assert old._effective_candidates == [] and new._effective_candidates == []
    assert client.get("/api/things/lamp").json() == "lamp"
    assert old._effective_candidates and new._effective_candidates == []
    assert client.get("/api/v1/things").json() == "all"
    assert new._effective_candidates
    assert client.get("/api/v1/things/").json() == "all"  # the slash redirect still finds it
    assert client.post("/api/v1/things").status_code == 405
    assert client.get("/api/v1").status_code == client.get("/apis").status_code == 404
    assert TestClient(app, root_path="/box").get("/box/api/things/lamp").json() == "lamp"


def test_the_prefix_check_changes_no_answer():
    """The real app: with and without the check, the same routers answer the same paths."""
    from starlette.routing import Match

    from backend.api_docs import iter_routes
    from backend.main import app

    branches = [r for r in app.router.routes if getattr(getattr(r, "include_context", None), "prefix", "")]
    assert [b.include_context.prefix for b in branches] == ["/redfish/v1", "/redfish", "/api", "/api/v1"]
    assert all("matches" in vars(b) for b in branches)
    paths = sorted({p.replace("{", "").replace("}", "").replace(":path", "") for p, _ in iter_routes(app.router)})
    odd = ["/", "/index.html", "/api", "/api/", "/api/v1", "/api/v1/", "/apis", "/api/v1x", "/api/no/such", "/redfish"]
    hits = 0
    for path in paths[::60] + odd:
        for method in ("GET", "POST"):
            for b in branches:
                scopes = [{"type": "http", "path": path, "method": method, "headers": []} for _ in range(2)]
                with_check, without = b.matches(scopes[0])[0], type(b).matches(b, scopes[1])[0]
                assert with_check == without, (path, method, b.include_context.prefix)
                hits += with_check != Match.NONE
    assert hits > 20


def test_optional_libraries_wait_for_their_first_use():
    """fido2 (passkeys), apprise (messages), exifread (photo dates), pillow_heif and PIL wait for
    the step that needs them."""
    names = ("fido2", "apprise", "exifread", "pillow_heif", "PIL")
    assert _loaded_after_start(*names) == dict.fromkeys(names, False)


def test_a_message_still_goes_through_apprise(monkeypatch):
    import types

    from backend.services import notifications

    sent = []

    class _Apprise:
        def __init__(self):
            self.urls = []

        def add(self, url):
            self.urls.append(url)

        def __len__(self):
            return len(self.urls)

        def notify(self, **kw):
            sent.append((self.urls, kw))
            return True

    fake = types.SimpleNamespace(
        Apprise=_Apprise, NotifyType=types.SimpleNamespace(INFO="info", WARNING="warning", FAILURE="failure")
    )
    monkeypatch.setitem(sys.modules, "apprise", fake)
    cfg = {"apprise_enabled": True, "apprise_urls": ["json://192.0.2.1/hook"]}
    assert notifications._dispatch_apprise(cfg, "Title", "Body", "warning") is True
    ((urls, kw),) = sent
    assert urls == ["json://192.0.2.1/hook"] and kw["notify_type"] == "warning" and kw["title"] == "Title"


def test_a_photo_copy_still_reads_the_date_taken(tmp_path):
    from PIL import Image

    from backend.services import copy_engine

    p = tmp_path / "holiday.jpg"
    exif = Image.Exif()
    exif[306] = "2019:07:14 10:11:12"  # DateTime
    Image.new("RGB", (8, 8)).save(p, exif=exif)
    assert copy_engine._get_exif_date(str(p)) == "2019/07/14"
