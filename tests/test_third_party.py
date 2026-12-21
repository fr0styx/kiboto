"""The list of third-party packages in the image, with their licences (scripts/third_party.py)."""

import importlib.util
import json
import pathlib

ROOT = pathlib.Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("third_party", ROOT / "scripts" / "third_party.py")
tp = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tp)


class Meta(dict):
    def __init__(self, classifiers=(), **kw):
        super().__init__(**kw)
        self.classifiers = list(classifiers)

    def get_all(self, key):
        return self.classifiers if key == "Classifier" else None


def test_a_licence_is_read_from_what_the_package_says():
    assert tp._python_licence(Meta(**{"License-Expression": "Apache-2.0"})) == "Apache-2.0"
    assert tp._python_licence(Meta(["License :: OSI Approved :: MIT License"])) == "MIT License"
    assert tp._python_licence(Meta(License="BSD")) == "BSD"
    assert tp._python_licence(Meta(License="a very long licence text\nwith lines")) == tp.UNKNOWN
    assert tp._python_licence(Meta()) == tp.UNKNOWN


def test_the_installed_python_packages_are_listed():
    rows = tp.python_packages()
    names = {n.lower() for n, _, _ in rows}
    assert {"fastapi", "pydantic"} <= names and len(names) == len(rows)


def test_only_the_frontend_packages_the_pages_use_are_listed(tmp_path):
    lock = tmp_path / "package-lock.json"
    lock.write_text(
        json.dumps(
            {
                "packages": {
                    "": {"name": "kiboto"},
                    "node_modules/chart.js": {"version": "4.6.1", "license": "MIT"},
                    "node_modules/a/node_modules/b": {"version": "1.0.0"},
                    "node_modules/vite": {"version": "7.0.0", "license": "MIT", "dev": True},
                    "node_modules/opt": {"version": "1.0.0", "license": "MIT", "devOptional": True},
                }
            }
        )
    )
    assert tp.frontend_packages(str(lock)) == [("b", "1.0.0", tp.UNKNOWN), ("chart.js", "4.6.1", "MIT")]
    text = tp.render([("fastapi", "0.165.0", "MIT")], tp.frontend_packages(str(lock)))
    assert "fastapi 0.165.0: MIT" in text and "Frontend packages (2)" in text and "MIT licence" in text


def test_it_writes_the_list(tmp_path, capsys):
    lock = tmp_path / "package-lock.json"
    lock.write_text(json.dumps({"packages": {"node_modules/qrcode": {"version": "1.5.4", "license": "MIT"}}}))
    assert tp.main(["third_party.py", str(lock)]) == 0
    assert "qrcode 1.5.4: MIT" in capsys.readouterr().out
    assert tp.main(["third_party.py"]) == 0 and "Frontend packages (0)" in capsys.readouterr().out


def test_the_os_packages_their_source_and_the_written_offer_are_named():
    text = tp.render([], [], [("bash", "5.2.37-2+b5"), ("zfsutils-linux", "2.4.4-1~bpo13+1")])
    assert "Debian packages (2)" in text and "bash 5.2.37-2+b5" in text and "zfsutils-linux 2.4.4-1~bpo13+1" in text
    assert "https://snapshot.debian.org/" in text and "/usr/share/doc/<package>/copyright" in text
    assert "Written offer" in text and '"Source request"' in text  # as the USB image's NOTICE.txt
    assert "intel-media-va-driver-non-free" in text and "CDDL" in text


def test_the_debian_packages_are_read_from_dpkg(monkeypatch):
    monkeypatch.setattr(tp.shutil, "which", lambda name: "/usr/bin/dpkg-query")
    done = type("Done", (), {"stdout": "zlib1g:amd64 1:1.3.dfsg-3\nbash 5.2.37-2+b5\nbroken\n"})()
    monkeypatch.setattr(tp.subprocess, "run", lambda *a, **k: done)
    assert tp.debian_packages() == [("bash", "5.2.37-2+b5"), ("zlib1g:amd64", "1:1.3.dfsg-3")]
    monkeypatch.setattr(tp.shutil, "which", lambda name: None)
    assert tp.debian_packages() == []


def test_the_written_offer_is_the_one_the_usb_image_makes():
    notice = (ROOT / "packaging" / "image" / "NOTICE.txt").read_text(encoding="utf-8")
    offer = " ".join(notice[notice.index("Written offer") : notice.index("Kiboto adds no change")].split())
    ours = " ".join("\n".join(tp.OS_NOTICE).split())
    assert offer in ours


def test_vendored_code_is_listed_with_its_licence_and_matches_its_digest():
    import hashlib

    text = tp.render([], [])
    for name, version, licence, _source, path, digest in tp.VENDORED:
        assert f"{name} {version}: {licence}" in text and digest in text
        assert hashlib.sha256((ROOT / path).read_bytes()).hexdigest() == digest
        if path.startswith("frontend/vendor/spice-html5-"):  # kept whole as published: its licences at its top
            top = ROOT / "/".join(path.split("/")[:3])
            assert (top / "COPYING").is_file() and (top / "COPYING.LESSER").is_file()
            continue
        assert (ROOT / path).with_name("LICENSE").is_file() and (ROOT / path).with_name("NOTICE").is_file()
    assert "The Apache Software Foundation" in text


def test_the_programs_fetched_or_built_for_the_image_are_listed_at_their_pinned_versions(tmp_path, capsys):
    pin_path = ROOT / "packaging" / "media" / "pin.env"
    pin = tp.read_pin(str(pin_path))
    rows = tp.programs(pin)
    assert [r[0] for r in rows] == ["fpcalc (Chromaprint)", "ultrahdr_app (libultrahdr)"]
    fpcalc, ultrahdr = rows
    assert fpcalc[1] == pin["FPCALC_VERSION"].removeprefix("v") and "LGPL-2.1-or-later" in fpcalc[2]
    assert f"chromaprint/releases/tag/v{fpcalc[1]}" in fpcalc[3]
    assert ultrahdr[1] == pin["ULTRAHDR_VERSION"].removeprefix("v") and "Apache-2.0" in ultrahdr[2]
    assert f"libultrahdr/releases/tag/v{ultrahdr[1]}" in ultrahdr[3]
    assert tp.programs({}) == []

    text = tp.render([], [], [], rows)
    assert "Programs fetched or built for this image (2)" in text
    assert f"fpcalc (Chromaprint) {fpcalc[1]}: LGPL-2.1-or-later" in text
    assert "Gain Map technology under license by Adobe" in text and "Independent JPEG Group" in text
    assert "Programs fetched or built for this image (0)" in tp.render([], [])
    assert "Adobe" not in tp.render([], [])

    lock = tmp_path / "package-lock.json"
    lock.write_text(json.dumps({"packages": {}}))
    assert tp.main(["third_party.py", str(lock), str(pin_path)]) == 0
    assert f"ultrahdr_app (libultrahdr) {ultrahdr[1]}" in capsys.readouterr().out


def test_the_amd64_ffmpeg_and_pyav_are_listed_with_the_gpl_their_build_is_under(tmp_path, capsys):
    pyav_pin = ROOT / "packaging" / "pyav" / "pin.env"
    pin = tp.read_pin(str(pyav_pin))
    rows = {r[0]: r for r in tp.programs(pin)}
    ffmpeg, pyav = rows["FFmpeg (amd64, in the av package's av.libs)"], rows["PyAV (amd64)"]
    assert ffmpeg[1] == pin["FFMPEG_VERSION"] and ffmpeg[2].startswith("GPL-3.0-or-later")
    assert f"ffmpeg-{ffmpeg[1]}.tar.xz" in ffmpeg[3]
    assert pyav[1] == pin["PYAV_VERSION"] and pyav[2] == "BSD-3-Clause" and "buffersrc-hw-frames.patch" in pyav[3]
    text = tp.render([], [], [], tp.programs(pin))
    assert "licences/pyav-ffmpeg" in text and "Programs fetched or built for this image (2)" in text

    lock = tmp_path / "package-lock.json"
    lock.write_text(json.dumps({"packages": {}}))
    media = ROOT / "packaging" / "media" / "pin.env"
    assert tp.main(["third_party.py", str(lock), str(media), str(pyav_pin)]) == 0
    out = capsys.readouterr().out
    assert "Programs fetched or built for this image (4)" in out and f"PyAV (amd64) {pyav[1]}" in out
    assert tp.main(["third_party.py", str(lock), str(media)]) == 0  # arm64: the wheel's, nothing built
    assert "PyAV (amd64)" not in capsys.readouterr().out
