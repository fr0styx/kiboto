"""People in photos: the face model fetched when an administrator turns it on (face_fetch.py),
checked against fixed fingerprints, unpacked into its own folder and loaded only in the worker.

No test touches the network: the opener is replaced by fakes that serve files made here, and the
pins are replaced by pins of those files. One test reads the real model when OpenCV and the real
files are on the machine (it is skipped otherwise)."""

import base64
import hashlib
import importlib.util
import io
import os
import subprocess
import sys
import zipfile

import pytest

from backend.services import face_fetch, face_model, face_yunet, photo_faces
from backend.services.jobs import job_manager

FAKE_CV2 = b"""
IMREAD_COLOR = 1
error = RuntimeError


class _Img:
    def __init__(self, data):
        self.data = data
        self.shape = (200, 100, 3)


def imdecode(buf, flag):
    data = bytes(buf)
    return None if data == b"bad" else _Img(data)


class _Det:
    def setInputSize(self, size):
        self.size = size

    def detect(self, img):
        if img.data == b"boom":
            raise error("broken network")
        if img.data == b"none":
            return 0, None
        return 1, [[10.0, 20.0, 50.0, 60.0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0.93]]


class FaceDetectorYN:
    @staticmethod
    def create(*args):
        return _Det()


class _Vec(list):
    def flatten(self):
        return self


class _Rec:
    def alignCrop(self, img, row):
        return img

    def feature(self, crop):
        return _Vec([0.25] * 128)


class FaceRecognizerSF:
    @staticmethod
    def create(*args):
        return _Rec()
"""
FAKE_NUMPY = b"uint8 = 'uint8'\n\n\ndef frombuffer(data, dtype=None):\n    return data\n"


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode()


def _wheel(dist: str, files: dict[str, bytes], record: bool = True) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        rows = []
        for name, data in files.items():
            z.writestr(name, data)
            rows.append(f"{name},sha256={_b64(data)},{len(data)}")
        if record:
            rec = f"{dist}-1.0.dist-info/RECORD"
            z.writestr(rec, "\n".join([*rows, f"{rec},,"]) + "\n")
    return buf.getvalue()


def _pin(name: str, data: bytes, wheel: bool = False, host: str = "files.pythonhosted.org") -> face_fetch.Pin:
    return face_fetch.Pin(
        name, f"https://{host}/x/{name}", hashlib.sha256(data).hexdigest(), len(data), name, "MIT", wheel
    )


class Resp:
    def __init__(self, body: bytes, status: int = 200, url: str = "https://files.pythonhosted.org/x", on_read=None):
        self.body, self.status, self.url, self.pos, self.on_read, self.reads = body, status, url, 0, on_read, 0
        self.closed = False

    def read(self, n: int) -> bytes:
        self.reads += 1
        if self.on_read:
            self.on_read(self)
        out = self.body[self.pos : self.pos + 4]  # small pieces, so a download takes several reads
        self.pos += len(out)
        return out

    def close(self) -> None:
        self.closed = True


@pytest.fixture
def served(tmp_path, monkeypatch):
    """Fake pins for this machine and a fake server for them; yields (files by name, requests)."""
    for t in list(photo_faces._RUN.values()):  # a reader left by another test would load these files
        t.join(30)
    monkeypatch.setattr(photo_faces, "settings", lambda: {"enabled": False, "kids_allowed": []})
    monkeypatch.setattr(face_fetch, "folder", lambda: str(tmp_path / "data" / "models" / "faces"))
    monkeypatch.setattr(face_fetch, "_system", lambda: "linux")
    monkeypatch.setattr(face_fetch, "_python", lambda: (3, 13))
    monkeypatch.setattr(face_fetch, "_machine", lambda: "x86_64")
    files = {
        "det.onnx": b"detector-model-bytes",
        "rec.onnx": b"recogniser-model-bytes",
        "cv.whl": _wheel("fakecv", {"cv2/__init__.py": FAKE_CV2, "cv2/data.txt": b"x"}),
        "np.whl": _wheel("fakenp", {"numpy/__init__.py": FAKE_NUMPY}),
    }
    models = (_pin("det.onnx", files["det.onnx"]), _pin("rec.onnx", files["rec.onnx"]))
    wheels = (_pin("cv.whl", files["cv.whl"], True), _pin("np.whl", files["np.whl"], True))
    monkeypatch.setattr(face_fetch, "MODELS", models)
    monkeypatch.setattr(face_fetch, "WHEELS", {"x86_64": wheels, "aarch64": wheels})
    requests: list[tuple[str, dict]] = []
    serve = {"body": dict(files), "status": {}, "on_read": {}}

    def fake_open(url, context="public", headers=None, timeout=0):
        name = url.rsplit("/", 1)[-1]
        requests.append((name, dict(headers or {})))
        body = serve["body"][name]
        status = serve["status"].get(name, 200)
        rng = (headers or {}).get("Range")
        if rng and status == 206:
            body = body[int(rng.split("=")[1].rstrip("-")) :]
        return Resp(body, status, url, serve["on_read"].get(name))

    monkeypatch.setattr(face_fetch.safe_fetch, "safe_open", fake_open)
    yield serve, requests
    face_fetch.delete_files()
    face_model.register(None)
    _forget_fake_modules()


def _forget_fake_modules():
    for name in ("cv2", "numpy"):
        mod = sys.modules.get(name)
        if mod is not None and "models" in str(getattr(mod, "__file__", "")):
            del sys.modules[name]


def _wait():
    t = face_fetch._STATE["thread"]
    if t is not None:
        t.join(30)


def _last_job():
    """The newest face model download in the Jobs centre's history (other tests' jobs are there too)."""
    return next(j for j in job_manager.list(everyone=True)["history"] if j["kind"] == "face_model")


def test_the_pins_are_fixed_https_addresses_for_both_machines():
    for key in ("x86_64", "aarch64"):
        pins = face_fetch.MODELS + face_fetch.WHEELS[key]
        assert len(pins) == 4 and sum(p.wheel for p in pins) == 2
        for p in pins:
            assert p.url.startswith("https://") and face_fetch.urlsplit(p.url).hostname in face_fetch.HOSTS
            assert len(p.sha256) == 64 and int(p.sha256, 16) >= 0 and p.size > 1000
            assert p.url.endswith("/" + p.name)
            if p.wheel:
                assert key in p.name and "manylinux" in p.name
        names = [p.name for p in pins]
        assert any(n.startswith("opencv_python_headless-4.14.0.94-") for n in names)
        assert any(n.startswith("numpy-2.5.5-cp313-cp313-") for n in names)
    assert face_fetch.MODELS[0].licence == "MIT" and face_fetch.MODELS[1].licence == "Apache-2.0"
    assert "48b10fa505aeb51fbd127fc60a5c660040e823b7" in face_fetch.MODELS[0].url


@pytest.mark.parametrize(
    "system,machine,python",
    [("darwin", "arm64", (3, 13)), ("linux", "riscv64", (3, 13)), ("linux", "x86_64", (3, 12))],
)
def test_a_machine_the_wheels_do_not_fit_is_refused(monkeypatch, tmp_path, system, machine, python):
    monkeypatch.setattr(face_fetch, "folder", lambda: str(tmp_path / "faces"))
    monkeypatch.setattr(face_fetch, "_system", lambda: system)
    monkeypatch.setattr(face_fetch, "_machine", lambda: machine)
    monkeypatch.setattr(face_fetch, "_python", lambda: python)
    assert face_fetch.platform_key() is None and not face_fetch.ready()
    with pytest.raises(face_fetch.FetchError) as e:
        face_fetch.start()
    assert e.value.code == "face_model_platform" and machine in str(e.value)
    st = face_fetch.state()
    assert st["state"] == "unsupported" and st["error"]["code"] == "face_model_platform"
    assert face_fetch.load() is None and face_fetch.model_name() is None
    assert not os.path.exists(face_fetch.folder())


def test_arm64_and_amd64_names_pick_their_wheels(monkeypatch):
    monkeypatch.setattr(face_fetch, "_system", lambda: "linux")
    monkeypatch.setattr(face_fetch, "_python", lambda: (3, 13))
    monkeypatch.setattr(face_fetch, "_machine", lambda: "arm64")
    assert face_fetch.platform_key() == "aarch64"
    assert "aarch64" in face_fetch.pins()[-1].name
    monkeypatch.setattr(face_fetch, "_machine", lambda: "amd64")
    assert face_fetch.platform_key() == "x86_64"


def test_nothing_is_fetched_or_loaded_before_an_administrator_asks(served):
    _serve, requests = served
    st = face_fetch.state()
    assert st["state"] == "absent" and st["download_bytes"] == sum(p.size for p in face_fetch.pins())
    assert {s["licence"] for s in st["sources"]} == {"MIT"} and st["sources"][0]["host"] == "files.pythonhosted.org"
    assert face_fetch.load() is None and requests == []
    assert photo_faces.status(True)["fetch"]["state"] == "absent"


@pytest.mark.skipif(importlib.util.find_spec("cv2") is not None, reason="a real OpenCV would shadow the fake one")
def test_download_check_unpack_and_load_in_the_worker(served):
    _serve, requests = served
    ready = []
    assert "cv2" not in sys.modules
    assert face_fetch.start(on_ready=lambda: ready.append(1))
    _wait()
    assert ready == [1] and [r[0] for r in requests] == ["det.onnx", "rec.onnx", "cv.whl", "np.whl"]
    st = face_fetch.state()
    assert st["state"] == "ready" and st["error"] is None
    assert _last_job()["status"] == "done" and _last_job()["title_id"] == "jobs.t.face_model"
    site = os.path.join(face_fetch.folder(), "site")
    assert os.path.isfile(os.path.join(site, "cv2", "__init__.py"))
    assert site not in sys.path and "cv2" not in sys.modules  # nothing is loaded by the download itself
    assert face_fetch.model_name() == face_yunet.NAME
    assert photo_faces.status(False)["model"] == face_yunet.NAME

    model = face_fetch.load()
    assert face_model.current() is model and model.alive()
    # the model runs in a process of its own: OpenCV and its folder never come into this one
    assert site not in sys.path and "cv2" not in sys.modules and "numpy" not in sys.modules
    assert model.name == face_yunet.NAME and model.threshold == pytest.approx(0.363)
    (face,) = model.faces(b"photo")
    assert [round(v, 6) for v in face.box] == [0.1, 0.1, 0.5, 0.3] and round(face.score, 6) == 0.93
    assert len(face.vector) == 128
    assert model.faces(b"none") == []
    with pytest.raises(ValueError):
        model.faces(b"bad")
    with pytest.raises(RuntimeError):
        model.faces(b"boom")
    assert model.alive()  # a picture it cannot read leaves the reader running
    face_fetch.unload()
    assert face_model.current() is None and not model.alive()
    with pytest.raises(RuntimeError):
        model.faces(b"photo")
    # a second download finds every file in place and fetches nothing
    requests.clear()
    assert face_fetch.start()
    _wait()
    assert requests == [] and face_fetch.state()["state"] == "ready"


def test_a_file_that_does_not_match_its_pin_is_deleted_and_said(served):
    serve, _requests = served
    serve["body"]["rec.onnx"] = b"recogniser-model-bytez"  # same size, other bytes
    face_fetch.start()
    _wait()
    st = face_fetch.state()
    assert st["state"] == "failed" and st["error"]["code"] == "face_model_mismatch"
    assert st["error"]["params"]["name"] == "rec.onnx" and "deleted" in st["error"]["message"]
    left = sorted(os.listdir(face_fetch.folder()))
    assert left == ["det.onnx"]  # the good file stays for the next try; the bad one and its part are gone
    assert _last_job()["status"] == "error"


def test_a_file_larger_than_its_pin_is_refused(served):
    serve, _requests = served
    serve["body"]["det.onnx"] = b"detector-model-bytes-and-more"
    face_fetch.start()
    _wait()
    assert face_fetch.state()["error"]["code"] == "face_model_mismatch"
    assert not os.path.exists(os.path.join(face_fetch.folder(), "det.onnx.part"))


def test_cancel_stops_and_leaves_nothing_half_done(served):
    serve, _requests = served

    def press_cancel(resp):
        if resp.reads == 2:
            assert face_fetch.cancel()

    serve["on_read"]["rec.onnx"] = press_cancel
    face_fetch.start()
    _wait()
    assert face_fetch.state()["state"] == "absent"
    assert not os.path.exists(os.path.join(face_fetch.folder(), "rec.onnx.part"))
    assert not os.path.exists(os.path.join(face_fetch.folder(), "rec.onnx"))
    assert _last_job()["status"] == "cancelled"
    assert not face_fetch.cancel()  # nothing left to cancel


def test_a_restart_carries_on_from_the_part_already_fetched(served):
    serve, requests = served
    os.makedirs(face_fetch.folder())
    whole = serve["body"]["rec.onnx"]
    with open(os.path.join(face_fetch.folder(), "rec.onnx.part"), "wb") as f:
        f.write(whole[:9])
    serve["status"]["rec.onnx"] = 206
    face_fetch.start()
    _wait()
    assert dict(requests)["rec.onnx"] == {"Range": "bytes=9-"}
    assert face_fetch.state()["state"] == "ready"
    with open(os.path.join(face_fetch.folder(), "rec.onnx"), "rb") as f:
        assert f.read() == whole


def test_a_server_that_ignores_the_range_starts_the_file_again(served):
    serve, requests = served
    os.makedirs(face_fetch.folder())
    with open(os.path.join(face_fetch.folder(), "det.onnx.part"), "wb") as f:
        f.write(b"junk-from-before")
    face_fetch.start()
    _wait()
    assert dict(requests)["det.onnx"] == {"Range": "bytes=16-"}
    assert face_fetch.state()["state"] == "ready"


def test_a_part_as_long_as_the_file_is_fetched_again(served):
    serve, requests = served
    os.makedirs(face_fetch.folder())
    with open(os.path.join(face_fetch.folder(), "det.onnx.part"), "wb") as f:
        f.write(b"x" * 64)
    face_fetch.start()
    _wait()
    assert dict(requests)["det.onnx"] == {} and face_fetch.state()["state"] == "ready"


def test_network_errors_and_refusals_are_said_plainly(served, monkeypatch):
    serve, _requests = served
    serve["status"]["det.onnx"] = 404
    face_fetch.start()
    _wait()
    assert face_fetch.state()["error"]["code"] == "face_model_network"

    def down(*a, **k):
        raise OSError("no route to host")

    monkeypatch.setattr(face_fetch.safe_fetch, "safe_open", down)
    face_fetch.start()
    _wait()
    err = face_fetch.state()["error"]
    assert err["code"] == "face_model_network" and "no route to host" in err["message"]
    assert [n for n in os.listdir(face_fetch.folder()) if n.endswith(".part")] == []


def test_a_read_that_breaks_midway_is_a_network_error(served):
    serve, _requests = served

    def broken(resp):
        if resp.reads == 2:
            raise face_fetch.http.client.IncompleteRead(b"")

    serve["on_read"]["det.onnx"] = broken
    face_fetch.start()
    _wait()
    assert face_fetch.state()["error"]["code"] == "face_model_network"


def test_only_the_fixed_https_addresses_are_opened(served, monkeypatch):
    for url in ("http://files.pythonhosted.org/x.whl", "https://example.org/x.whl"):
        with pytest.raises(face_fetch.FetchError) as e:
            face_fetch._open(url, {})
        assert e.value.code == "face_model_address"
    monkeypatch.setattr(face_fetch.safe_fetch, "safe_open", lambda *a, **k: Resp(b"", url="http://files/x"))
    with pytest.raises(face_fetch.FetchError):
        face_fetch._open("https://files.pythonhosted.org/x.whl", {})


def test_not_enough_space_is_said_before_anything_is_fetched(served, monkeypatch):
    _serve, requests = served
    monkeypatch.setattr(face_fetch.shutil, "disk_usage", lambda p: type("U", (), {"free": 10})())
    face_fetch.start()
    _wait()
    err = face_fetch.state()["error"]
    assert err["code"] == "face_model_space" and err["params"]["mb"] >= 1 and requests == []


def test_a_wheel_that_reaches_outside_its_folder_is_deleted(served, monkeypatch):
    serve, _requests = served
    evil = _wheel("fakecv", {"../escape.py": b"x"})
    serve["body"]["cv.whl"] = evil
    pins = face_fetch.WHEELS["x86_64"]
    bad = (_pin("cv.whl", evil, True), pins[1])
    monkeypatch.setattr(face_fetch, "WHEELS", {"x86_64": bad})
    face_fetch.start()
    _wait()
    assert face_fetch.state()["error"]["code"] == "face_model_package"
    assert not os.path.exists(os.path.join(face_fetch.folder(), "cv.whl"))
    assert not os.path.exists(os.path.join(os.path.dirname(face_fetch.folder()), "escape.py"))


def test_a_disk_error_is_said(served, monkeypatch):
    def full(*a, **k):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(face_fetch, "unpack", full)
    face_fetch.start()
    _wait()
    assert face_fetch.state()["error"]["code"] == "face_model_disk"


def _download(served):
    face_fetch.start()
    _wait()
    assert face_fetch.state()["state"] == "ready"


def test_each_load_checks_the_downloads_again(served):
    _download(served)
    path = os.path.join(face_fetch.folder(), "det.onnx")
    with open(path, "wb") as f:
        f.write(b"detector-model-bytez")
    assert face_fetch.load() is None and face_model.current() is None
    st = face_fetch.state()
    assert not os.path.exists(path) and st["state"] == "failed" and st["error"]["code"] == "face_model_mismatch"


@pytest.mark.skipif(importlib.util.find_spec("cv2") is not None, reason="a real OpenCV would shadow the fake one")
def test_a_changed_or_added_unpacked_file_is_unpacked_again(served):
    _download(served)
    site = os.path.join(face_fetch.folder(), "site")
    with open(os.path.join(site, "cv2", "data.txt"), "wb") as f:
        f.write(b"changed")
    with open(os.path.join(site, "sitecustomize.py"), "wb") as f:
        f.write(b"raise SystemExit")
    os.makedirs(os.path.join(site, "cv2", "__pycache__"))
    problems = face_fetch.site_problems(face_fetch.pins())
    assert "cv2/data.txt" in problems and "sitecustomize.py" in problems
    assert not os.path.exists(os.path.join(site, "cv2", "__pycache__"))  # Python's caches are dropped, not refused
    assert face_fetch.load() is not None
    assert not os.path.exists(os.path.join(site, "sitecustomize.py"))
    assert face_fetch.site_problems(face_fetch.pins()) == []


def test_a_model_that_cannot_start_is_said(served, monkeypatch):
    _download(served)

    def broken(*a):
        raise ImportError("libGL.so.1: cannot open shared object file")

    monkeypatch.setattr(face_yunet, "YuNetSFace", broken)
    assert face_fetch.load() is None
    st = face_fetch.state()
    # "failed": the administrator gets the error with "Try the download again", not a dead end
    assert st["state"] == "failed" and st["error"]["code"] == "face_model_load" and "libGL" in st["error"]["message"]
    assert face_fetch.model_name() is None  # so People says the model is missing, not that it reads
    tried = []
    monkeypatch.setattr(face_fetch, "_load_checked", lambda want: tried.append(1))
    assert face_fetch.load() is None and tried == []  # not checked and tried again on every visit
    face_fetch.start()  # a new download (which finds the files in place) lets it try again
    _wait()
    face_fetch.load()
    assert tried == [1]


def test_cancel_during_the_unpack_stops_it_and_leaves_no_folder(served, monkeypatch):
    real = face_fetch.unpack
    ready = []

    def press_cancel_then_unpack(want, cancelled=None):
        assert face_fetch.cancel()  # pressed while the bar sits near 100 %
        return real(want, cancelled)

    monkeypatch.setattr(face_fetch, "unpack", press_cancel_then_unpack)
    face_fetch.start(on_ready=lambda: ready.append(1))
    _wait()
    assert _last_job()["status"] == "cancelled" and ready == []
    assert face_fetch.state()["state"] == "absent"
    assert not os.path.exists(os.path.join(face_fetch.folder(), "site.new"))
    assert not os.path.exists(os.path.join(face_fetch.folder(), "site"))


def test_delete_waits_for_a_download_that_will_not_stop(served, monkeypatch):
    class Stuck:
        def is_alive(self):
            return True

        def join(self, timeout=None):
            self.waited = timeout

    os.makedirs(face_fetch.folder(), exist_ok=True)
    stuck = Stuck()
    monkeypatch.setitem(face_fetch._STATE, "thread", stuck)
    monkeypatch.setitem(face_fetch._STATE, "cancel", None)
    with pytest.raises(face_fetch.FetchError) as e:
        face_fetch.delete_files()
    assert e.value.code == "face_model_busy" and stuck.waited == face_fetch.TIMEOUT + 5
    assert os.path.isdir(face_fetch.folder())  # nothing deleted while it may still write
    monkeypatch.setitem(face_fetch._STATE, "thread", None)  # it stopped: the fixture's delete goes through


def test_the_delete_routes_say_busy(client, auth_headers, monkeypatch):
    def busy(*a, **k):
        raise face_fetch.FetchError("face_model_busy", "still stopping")

    monkeypatch.setattr(face_fetch, "delete_files", busy)
    res = client.delete("/api/photos/faces/model", headers=auth_headers)
    assert res.status_code == 409 and res.json()["error"] == "face_model_busy"
    monkeypatch.setattr(photo_faces, "forget_all", busy)
    res = client.post("/api/photos/faces/forget", json={"delete_model": True}, headers=auth_headers)
    assert res.status_code == 409 and res.json()["error"] == "face_model_busy"


def test_a_wheel_without_a_record_is_checked_by_its_bytes(served, monkeypatch):
    serve, _requests = served
    plain = _wheel("fakenp", {"numpy/__init__.py": FAKE_NUMPY}, record=False)
    serve["body"]["np.whl"] = plain
    pins = face_fetch.WHEELS["x86_64"]
    monkeypatch.setattr(face_fetch, "WHEELS", {"x86_64": (pins[0], _pin("np.whl", plain, True))})
    _download(served)
    assert face_fetch.site_problems(face_fetch.pins()) == []
    with open(os.path.join(face_fetch.folder(), "site", "numpy", "__init__.py"), "ab") as f:
        f.write(b"# changed")
    assert face_fetch.site_problems(face_fetch.pins()) == ["numpy/__init__.py"]


def test_delete_takes_the_model_away_and_off_keeps_it(served, monkeypatch):
    _download(served)
    monkeypatch.setattr(photo_faces, "kids", lambda: [])
    monkeypatch.setattr(photo_faces, "start", lambda: False)
    monkeypatch.setattr(photo_faces, "_file", lambda: os.path.join(os.path.dirname(face_fetch.folder()), "pf.json"))
    photo_faces.save_settings(True, None)
    photo_faces.save_settings(False, None)
    assert face_fetch.ready()  # turning People off keeps the files
    fake = type("M", (), {"name": face_yunet.NAME, "threshold": 0.4, "faces": lambda self, img: []})()
    face_model.register(fake)
    assert face_fetch.delete_files()
    assert face_model.current() is None and not os.path.exists(face_fetch.folder())
    assert not face_fetch.delete_files()


def test_forget_everything_deletes_the_model_only_when_asked(served, monkeypatch):
    _download(served)
    monkeypatch.setattr(photo_faces, "_engine", lambda: type("E", (), {"db_path": "/nonexistent/rag.db"})())
    monkeypatch.setattr(photo_faces, "_file", lambda: os.path.join(os.path.dirname(face_fetch.folder()), "pf.json"))
    photo_faces.forget_all()
    assert face_fetch.ready()
    photo_faces.forget_all(delete_model=True)
    assert not face_fetch.ready() and not os.path.exists(face_fetch.folder())


def test_the_worker_loads_a_downloaded_model_itself(served, monkeypatch):
    _download(served)
    monkeypatch.setattr(photo_faces, "settings", lambda: {"enabled": True, "kids_allowed": []})
    asked = []
    monkeypatch.setattr(photo_faces, "pending", lambda name: asked.append(name) or True)  # a photo waits
    loaded = []

    def fake_load():
        loaded.append(1)
        return None

    monkeypatch.setattr(face_fetch, "load", fake_load)
    assert face_model.current() is None
    assert photo_faces.start()
    for t in list(photo_faces._RUN.values()):
        t.join(10)
    assert loaded == [1] and set(asked) == {face_fetch.model_name()}


def test_fetch_model_starts_reading_when_the_files_are_here(served, monkeypatch):
    started = []
    monkeypatch.setattr(photo_faces, "start", lambda: started.append(1) or True)
    assert photo_faces.fetch_model()
    _wait()
    assert started == [1]


def test_importing_the_web_side_loads_no_opencv():
    code = (
        "import sys; from backend.services import face_fetch, face_yunet, photo_faces; "
        "print('cv2' in sys.modules, 'numpy' in sys.modules, any('models' in p for p in sys.path))"
    )
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    out = subprocess.run([sys.executable, "-c", code], cwd=root, capture_output=True, text=True, timeout=120)
    assert out.stdout.split() == ["False", "False", "False"], out.stderr


def test_the_routes(client, auth_headers, served, monkeypatch):
    monkeypatch.setattr(photo_faces, "start", lambda: False)
    st = client.get("/api/photos/faces", headers=auth_headers).json()
    assert st["fetch"]["state"] == "absent" and st["model"] is None
    started = client.post("/api/photos/faces/model", headers=auth_headers)
    assert started.status_code == 200 and "fetch" in started.json()
    _wait()
    assert client.get("/api/photos/faces", headers=auth_headers).json()["fetch"]["state"] == "ready"
    assert client.post("/api/photos/faces/model/cancel", headers=auth_headers).status_code == 200
    gone = client.request("DELETE", "/api/photos/faces/model", headers=auth_headers).json()
    assert gone["fetch"]["state"] == "absent"
    _download(served)
    kept = client.post("/api/photos/faces/forget", json={"delete_model": False}, headers=auth_headers).json()
    assert kept["fetch"]["state"] == "ready"
    dropped = client.post("/api/photos/faces/forget", json={"delete_model": True}, headers=auth_headers).json()
    assert dropped["fetch"]["state"] == "absent"

    monkeypatch.setattr(face_fetch, "_machine", lambda: "riscv64")
    refused = client.post("/api/photos/faces/model", headers=auth_headers)
    assert refused.status_code == 409 and refused.json()["error"] == "face_model_platform"


def test_the_routes_are_for_administrators(client, auth_headers):
    from backend.users_db import create_user

    create_user("ffkid", "Kid", "GoodPass123!", role_id="kid")
    tok = client.post("/api/auth/login", json={"username": "ffkid", "password": "GoodPass123!"}).json()["token"]
    kid = {"Authorization": f"Bearer {tok}"}
    assert client.post("/api/photos/faces/model", headers=kid).status_code == 403
    assert client.post("/api/photos/faces/model/cancel", headers=kid).status_code == 403
    assert client.request("DELETE", "/api/photos/faces/model", headers=kid).status_code == 403
    assert "fetch" not in client.get("/api/photos/faces", headers=kid).json()


REAL = os.environ.get("KIBOTO_TEST_FACE_MODELS", "")


@pytest.mark.skipif(importlib.util.find_spec("cv2") is None or not REAL, reason="needs OpenCV and the real model files")
def test_the_real_model_reads_a_picture():  # pragma: no cover - only where OpenCV and the files are
    from PIL import Image

    model = face_yunet.YuNetSFace(
        os.path.join(REAL, face_fetch.MODELS[0].name), os.path.join(REAL, face_fetch.MODELS[1].name)
    )
    for pin in face_fetch.MODELS:
        assert face_fetch.sha256_of(os.path.join(REAL, pin.name)) == pin.sha256
    buf = io.BytesIO()
    Image.new("RGB", (224, 168), (120, 160, 200)).save(buf, "WEBP")
    assert model.faces(buf.getvalue()) == []  # a plain picture has no face, and WebP is read
    model.close()
    import numpy

    from backend.services import face_reader

    reader = face_reader.Reader(*(os.path.join(REAL, p.name) for p in face_fetch.MODELS))
    crop = numpy.full((112, 112, 3), 128, dtype=numpy.uint8)
    vec = reader.recogniser.feature(crop).flatten()
    assert len(vec) == 128


def test_settings_backups_leave_the_downloaded_model_out():
    from backend.services import backup_engine

    assert not backup_engine._wanted(os.path.join("models", "faces", "site", "cv2", "__init__.py"), 10)
    assert not backup_engine._wanted(os.path.join("models", "faces", "det.onnx"), 10)
    assert backup_engine._wanted(os.path.join("stacks", "app", "models", "settings.json"), 10)
    assert backup_engine._wanted("photo_faces.json", 10)
