# ADR 0024: People in photos fetches its face model when an administrator turns it on

- **Status:** Accepted, built (4 Dec 2026): the one-time download, the checks, the YuNet + SFace
  model and the Photos app's controls. Tried in tests with stand-in files and a stand-in OpenCV;
  not yet run with the real model on a real machine (see "As built" at the end)
- **Date:** 2026-12-04
- **Decides:** where the face model for People in photos comes from, how Kiboto checks it, where it
  is kept and when it is loaded, without growing Kiboto's image

## Problem

The Photos app groups faces by person (`services/photo_faces.py`), off until an administrator
turns it on. Everything around the model is built against one interface (`services/face_model.py`:
`faces(image)`, `threshold`, `name`, `register()`), but no model ships, so turning People on finds
no faces. A model needs a detector, a recogniser and a library to run them:

- YuNet face detector (MIT, `face_detection_yunet_2023mar.onnx`, 232,589 bytes) and the SFace
  recogniser (Apache-2.0, `face_recognition_sface_2021dec.onnx`, 38,696,353 bytes; 128-number
  vectors, same person from a cosine of about 0.363), both from the OpenCV Zoo repository;
- opencv-python-headless (Apache-2.0) to run them, which needs NumPy (BSD-3-Clause).

Together that is 90 to 112 MB to download and about 300 MB on disk once unpacked. Most households
never turn People on, so putting it in the image would make every install and update larger for a
feature few use.

## Options

| | What it is | For | Against |
| --- | --- | --- | --- |
| **A. In the image** | Add the files and the wheels to the Dockerfile and the OS image | Works offline; nothing to fetch | Every image about 300 MB larger; the CI image-size check |
| **B. Fetched when turned on** | Kiboto downloads fixed files with fixed SHA-256 pins when an administrator agrees | The image does not grow; only households that want it pay | Needs the internet once; Kiboto must check what it fetched |
| **C. An app from the catalog** | A container that answers face requests | Isolated | Another service to run and keep up; pictures leave Kiboto's process |

Chosen: **B**.

## Design

- **What is fetched, from where.** Four files, each with a fixed HTTPS address and a fixed SHA-256
  in `services/face_fetch.py` (nothing a person types changes either): the two ONNX files from
  `media.githubusercontent.com` at OpenCV Zoo commit `48b10fa505aeb51fbd127fc60a5c660040e823b7`,
  and the opencv-python-headless 4.14.0.94 and NumPy 2.5.5 wheels for this machine from
  `files.pythonhosted.org` (the SHA-256 PyPI lists for each wheel). Wheels exist for Linux on
  x86-64 (`manylinux2014_x86_64` for OpenCV, `manylinux_2_28_x86_64` for NumPy) and on ARM64
  (`aarch64`), for CPython 3.13, the Python of the image and of Kiboto OS (Debian 13). Any other
  machine is told plainly that the model is not offered there.
- **How.** Through `safe_fetch.safe_open` (each address resolved and checked, redirects checked,
  timeouts); only the two hosts above and only HTTPS, also after a redirect. Kiboto has no proxy
  setting of its own for outbound requests, so none is used here either.
- **When.** Only after an administrator ticks "Group faces by person" and agrees to the dialog that
  names the size, every file with its licence and source, and that photos are never sent. The
  download runs as a task in the Jobs centre (percent, the file being fetched, Cancel) and in the
  People view (a progress bar and **Cancel the download**). Nothing is fetched before that.
- **Checks.** A file is written as `<name>.part` and kept only when its size and SHA-256 match the
  pin; a file that is larger, or does not match, is deleted and the reason is shown ("… was not the
  file Kiboto expects, so it was deleted"). Cancel and failures delete the parts. A restart in the
  middle of a download carries on from the part when the server answers a range request, and starts
  the file again when it does not. Kiboto checks the free space first (downloads plus three times
  the wheels).
- **Where.** `<DATA_DIR>/models/faces/`: the four files, and `site/` with both wheels unpacked
  (refusing absolute paths, `..`, links and more than 700 MB unpacked). Settings backups leave the
  folder out (`backup_engine.HEAVY_BACKUP_PATHS`); pre-update snapshots never held it.
- **Loading.** The model runs in a process of its own: when the worker that reads faces loads it
  (`photo_faces._worker` calls `face_fetch.load()` when no model is registered), `face_yunet`
  starts `python -I services/face_reader.py <site> <detector> <recogniser>`, which puts `site/`
  first on its own path and imports OpenCV and NumPy there. The web process never imports them and
  `site/` never joins its `sys.path`, so no other `import numpy` in it picks the downloaded copy
  (4 Dec re-audit, SE-9). Each picture goes over the pipe as one JSON line and its faces come back
  as one; a reader that does not answer within a minute is stopped. When the worker has read
  everything it closes the model and the process ends; the next run loads (and checks) again. Each load checks the four files against their pins again (a changed one is deleted), and
  every unpacked file against the RECORD hashes inside its verified wheel; Python's `__pycache__`
  folders are dropped, and any other changed or added file makes Kiboto unpack the verified wheels
  again before loading.
- **The model.** `services/face_reader.py` (in its own process, for `services/face_yunet.py`): YuNet on the index's small picture (at most 224 pixels,
  so no drive wakes), faces from a score of 0.8, at most 20 per picture; SFace aligns each face by
  its landmarks and gives 128 numbers; same person from a cosine of 0.363. It registers itself
  through `face_model.register()` once loaded; its name `yunet-2023mar-sface-2021dec` keeps its
  vectors apart from any other model's.
- **Keeping and deleting.** Turning People off keeps the files. **Forget everything** has a tick
  "Also delete the downloaded face model"; the settings also offer **Delete the face model files**
  (a running download is stopped first, and the model is taken away).

## API

- `GET /api/photos/faces`: for an administrator also `fetch`: `{state: absent | downloading | ready
  | failed | unsupported, download_bytes, disk_bytes, sources: [{title, licence, host, bytes}],
  error: {code, message, params} | null}` and while downloading `done_bytes`, `total_bytes`,
  `percent`, `file`. `model` names the model once its files are here.
- `POST /api/photos/faces/model` starts the download (409 `face_model_platform` on another
  machine); `POST /api/photos/faces/model/cancel` stops it; `DELETE /api/photos/faces/model`
  deletes the files; `POST /api/photos/faces/forget` takes `{delete_model: bool}`. All need
  `system:config`.
- Error codes the app words: `face_model_mismatch`, `face_model_network`, `face_model_space`,
  `face_model_platform`, `face_model_package`, `face_model_load`, `face_model_disk`,
  `face_model_address`.

## Risks

- The opencv-python-headless wheel brings its own shared libraries; a data folder mounted
  `noexec` would stop them from loading. The load error is shown ("could not start on this NAS").
- OpenCV Zoo or PyPI could remove a file; the pins then fail plainly and a Kiboto update changes
  the pins.
- Pinned versions get no security fixes by themselves; they read only Kiboto's own thumbnails.

## As built

- Built as designed above, in `services/face_fetch.py`, `services/face_yunet.py`,
  `services/photo_faces.py`, `api/photos_app.py` and the Photos app
  (`components/photos-app/face-model.js`, `people.js`).
- Tests (`tests/test_face_fetch.py`, `frontend/src/__tests__/photos_face_model.test.js`) use fake
  downloads only: pin mismatch, a file larger than its pin, cancel, a restart that resumes and one
  the server makes start again, network and HTTP errors, a machine the wheels do not fit, a wheel
  that reaches outside its folder, the checks on each load and the load path with a stand-in OpenCV
  unpacked from a stand-in wheel. A test with the real model runs only where OpenCV and the real
  files are present (`KIBOTO_TEST_FACE_MODELS`); it did not run where this was built.
- Still to try on a real machine: the real download on x86-64 and on ARM64, the real model on real
  photos, and the time and memory the first read takes.
- 4 Dec re-audit (SE-9): the model moved out of the web process into the reader process above;
  the tests run the reader process with the stand-in OpenCV.
