"""R5-SECSTORE-2: a face reader that stops (a timeout, a crash, the memory killer) never marks the
photos it did not read as "read, no faces"; the worker loads it again, and only a picture that stops
it twice counts as unreadable."""

import textwrap

import pytest

from backend.services import face_fetch, face_model, face_yunet, photo_faces
from tests.test_photos_app import ColourModel, lib, places  # noqa: F401 (the fixtures)


class DyingModel(ColourModel):
    """Reads `alive` pictures, then its reader is gone for every later one."""

    def __init__(self, alive):
        super().__init__()
        self.alive = alive

    def faces(self, image):
        if self.read >= self.alive:
            raise face_model.ReaderGone("the face reader did not answer in time")
        return super().faces(image)


@pytest.fixture
def on(lib, monkeypatch):  # noqa: F811
    monkeypatch.setattr(photo_faces, "start", lambda: False)
    monkeypatch.setattr(photo_faces, "kids", lambda: [])
    monkeypatch.setattr(photo_faces, "PAUSE", 0)
    monkeypatch.setattr(face_fetch, "model_name", lambda: ColourModel.name)  # as if downloaded
    photo_faces._STRIKES.clear()
    photo_faces.save_settings(True, None)
    return lib


def test_photos_after_the_reader_stopped_stay_to_be_read(on):
    dying = DyingModel(alive=1)
    dying.name = ColourModel.name
    with pytest.raises(face_model.ReaderGone) as stopped:
        photo_faces.run_batch(dying, limit=5)
    assert stopped.value.stored == 1
    assert photo_faces.status(admin=True)["scanned"] == 1  # only the photo really read
    good = ColourModel()
    assert photo_faces.run_batch(good, limit=10) == 4 and good.read == 4  # the other four, read now
    assert photo_faces.status(admin=True)["faces"] == 5


def test_a_picture_that_stops_the_reader_twice_counts_as_unreadable(on):
    for _ in range(2):
        with pytest.raises(face_model.ReaderGone) as stopped:
            photo_faces.run_batch(DyingModel(alive=0), limit=5)
    assert stopped.value.stored == 1  # the second time it is kept, with no faces
    st = photo_faces.status(admin=True)
    assert st["scanned"] == 1 and st["faces"] == 0


def test_the_worker_loads_a_stopped_reader_again_and_reads_everything(on, monkeypatch):
    models = [DyingModel(alive=2), DyingModel(alive=0), ColourModel()]
    loaded, unloaded = [], []

    def load():
        m = models[len(loaded)]
        m.name = ColourModel.name
        loaded.append(m)
        face_model.register(m)
        return m

    monkeypatch.setattr(face_fetch, "load", load)
    monkeypatch.setattr(face_fetch, "unload", lambda: unloaded.append(1) or face_model.register(None))
    photo_faces._RUN["faces"] = object()
    photo_faces._worker("faces")
    assert len(loaded) == 3 and len(unloaded) >= 2
    assert photo_faces.status(admin=True)["scanned"] == 5 and "faces" not in photo_faces._RUN


def test_a_reader_that_keeps_stopping_ends_the_worker_without_marking_photos(on, monkeypatch):
    def load():
        m = DyingModel(alive=0)
        face_model.register(m)
        return m

    monkeypatch.setattr(face_fetch, "load", load)
    monkeypatch.setattr(face_fetch, "unload", lambda: face_model.register(None))
    monkeypatch.setattr(photo_faces, "STRIKES", 99)
    photo_faces._worker("faces")
    assert photo_faces.status(admin=True)["scanned"] == 0  # all five still to be read


# ---- the reader process itself ----


def _reader(tmp_path, monkeypatch, body):
    script = tmp_path / "reader.py"
    script.write_text(textwrap.dedent(body))
    monkeypatch.setattr(face_yunet, "READER", str(script))
    detector = tmp_path / "d.onnx"
    detector.write_bytes(b"")
    return face_yunet.YuNetSFace(str(detector), str(detector))


def test_a_reader_that_dies_or_hangs_is_gone_not_a_bad_picture(tmp_path, monkeypatch):
    dies = _reader(
        tmp_path,
        monkeypatch,
        """
        import sys
        print('{"ready": true}', flush=True)
        sys.stdin.readline()
        sys.exit(3)
        """,
    )
    with pytest.raises(face_model.ReaderGone):
        dies.faces(b"x")
    dies.close()
    monkeypatch.setattr(face_yunet, "READ_SECS", 0.3)
    hangs = _reader(
        tmp_path,
        monkeypatch,
        """
        import sys, time
        print('{"ready": true}', flush=True)
        sys.stdin.readline()
        time.sleep(30)
        """,
    )
    with pytest.raises(face_model.ReaderGone):
        hangs.faces(b"x")
    assert not hangs.alive()
    with pytest.raises(face_model.ReaderGone):
        hangs.faces(b"x")  # and stays gone


def test_a_picture_the_reader_turns_down_is_a_value_error(tmp_path, monkeypatch):
    model = _reader(
        tmp_path,
        monkeypatch,
        """
        import sys
        print('{"ready": true}', flush=True)
        for line in sys.stdin:
            print('{"error": "value", "detail": "not a picture"}', flush=True)
        """,
    )
    with pytest.raises(ValueError):
        model.faces(b"x")
    assert model.alive()
    model.close()
