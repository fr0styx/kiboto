"""The e2e jobs keep Playwright's browser and system packages between runs. A cache that only ever matched one
fixed key went stale once Ubuntu updated some of those packages, and every run then downloaded them again (one
waited 18 minutes on a mirror that timed out on each file). These tests run the job's own install script with
stand-in commands: the kept set is used when it still fits, refreshed and kept again when it does not, never
kept twice under the same name, and a download that takes too long falls back to the browser alone."""

import shutil
import stat
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
pytestmark = pytest.mark.skipif(shutil.which("bash") is None, reason="needs bash")


def _steps():
    wf = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text())
    return wf["jobs"]["e2e-integration"]["steps"]


def _step(name):
    return next(s for s in _steps() if s.get("name") == name)


def _stub(bin_dir: Path, name: str, body: str) -> None:
    p = bin_dir / name
    p.write_text("#!/bin/bash\n" + body + "\n")
    p.chmod(p.stat().st_mode | stat.S_IXUSR)


def _run(tmp_path: Path, *, cached, archives, installed, fast_ok, deps_ok, matched=""):
    home, bin_dir, arch, etc = tmp_path / "home", tmp_path / "bin", tmp_path / "archives", tmp_path / "etc"
    for d in (home, bin_dir, arch, etc):
        d.mkdir()
    debs = home / ".cache" / "kb-playwright-debs"
    if cached:
        debs.mkdir(parents=True)
        for f in cached:
            (debs / f).write_text(f)
    for f in archives:
        (arch / f).write_text(f)
    (tmp_path / "installed").write_text("".join(f"{p} {v}\n" for p, v in installed.items()))
    log = tmp_path / "log"
    _stub(bin_dir, "pip", "exit 0")
    _stub(
        bin_dir,
        "python",
        f'echo "python $*" >> {log}\n'
        f'if [ "$*" = "-m playwright install --with-deps chromium" ]; then exit {0 if deps_ok else 124}; fi\nexit 0',
    )
    _stub(bin_dir, "sudo", f'echo "sudo $*" >> {log}\n"$@"')
    _stub(bin_dir, "apt-get", f'echo "apt-get $*" >> {log}\nexit {0 if fast_ok else 100}')
    _stub(bin_dir, "timeout", 'shift; "$@"')
    # file names are pkg_version_arch.deb
    _stub(
        bin_dir,
        "dpkg-deb",
        'b=$(basename "$2" .deb); [ "$3" = Package ] && echo "${b%%_*}" || { r=${b#*_}; echo "${r%%_*}"; }',
    )
    _stub(bin_dir, "dpkg-query", f'awk -v p="${{@: -1}}" \'$1==p{{printf "%s",$2}}\' {tmp_path / "installed"}')
    if shutil.which("sha256sum") is None:
        _stub(bin_dir, "sha256sum", "shasum -a 256")
    script = _step("Install Python dependencies & Playwright")["run"]
    script = script.replace("/var/cache/apt/archives", str(arch)).replace("/etc/apt/apt.conf.d", str(etc))
    out, env_file = tmp_path / "out", tmp_path / "envf"
    out.touch()
    env_file.touch()
    env = {
        "PATH": f"{bin_dir}:/usr/bin:/bin",
        "HOME": str(home),
        "GITHUB_OUTPUT": str(out),
        "GITHUB_ENV": str(env_file),
        "PW_KEY": "playwright-ubuntu26-playwright==1.0",
        "PW_MATCHED": matched,
    }
    res = subprocess.run(["bash", "-e", "-c", script], cwd=tmp_path, env=env, capture_output=True, text=True)
    assert res.returncode == 0, res.stderr
    saved = sorted(p.name for p in debs.iterdir()) if debs.exists() else []
    return log.read_text(), out.read_text(), saved, res.stdout, (etc / "99kb-keep-debs").read_text()


def test_a_kept_set_that_still_fits_is_used_and_not_kept_again(tmp_path):
    log, out, saved, _, conf = _run(
        tmp_path,
        cached=["libfoo_1.0_amd64.deb"],
        archives=[],
        installed={"libfoo": "1.0"},
        fast_ok=True,
        deps_ok=True,
    )
    assert "python -m playwright install chromium" in log
    assert "--with-deps" not in log
    assert "save=" not in out
    assert saved == ["libfoo_1.0_amd64.deb"]
    # a mirror that stops answering is left after 10 s, not 30
    assert 'Acquire::http::Timeout "10";' in conf and 'Acquire::https::Timeout "10";' in conf


def test_a_stale_set_is_refreshed_and_kept_again_with_only_what_is_installed(tmp_path):
    log, out, saved, _, _ = _run(
        tmp_path,
        cached=["libfoo_1.0_amd64.deb"],
        # apt's archive: the kept old file, the new version it fetched, and one it did not install
        archives=["libfoo_1.0_amd64.deb", "libfoo_1.1_amd64.deb", "unused_2.0_amd64.deb"],
        installed={"libfoo": "1.1"},
        fast_ok=False,
        deps_ok=True,
        matched="playwright-ubuntu26-playwright==1.0",
    )
    assert "python -m playwright install --with-deps chromium" in log
    # the kept files were offered to apt first, so only changed ones are fetched
    assert f"sudo cp {tmp_path}/home/.cache/kb-playwright-debs/libfoo_1.0_amd64.deb {tmp_path}/archives/" in log
    assert saved == ["libfoo_1.1_amd64.deb"]
    line = [x for x in out.splitlines() if x.startswith("save=")]
    assert len(line) == 1 and line[0].startswith("save=playwright-ubuntu26-playwright==1.0-")


def test_the_same_set_is_not_kept_twice(tmp_path):
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    args = dict(archives=["libfoo_1.1_amd64.deb"], installed={"libfoo": "1.1"}, fast_ok=False, deps_ok=True)
    _, out_a, _, _, _ = _run(tmp_path / "a", cached=[], **args)
    key = out_a.strip().split("save=", 1)[1]
    _, out_b, _, _, _ = _run(tmp_path / "b", cached=["libfoo_1.1_amd64.deb"], matched=key, **args)
    assert "save=" not in out_b


def test_a_download_that_takes_too_long_falls_back_to_the_browser_alone(tmp_path):
    log, out, _, stdout, _ = _run(
        tmp_path,
        cached=[],
        archives=[],
        installed={},
        fast_ok=False,
        deps_ok=False,
    )
    assert "did not install in 5 minutes" in stdout
    assert log.strip().splitlines()[-1] == "python -m playwright install chromium"
    assert "save=" not in out


def test_the_kept_set_is_restored_by_prefix_and_saved_only_when_it_changed():
    restore = _step("Restore the Playwright browser and its packages")
    assert restore["uses"].startswith("actions/cache/restore@")
    assert restore["with"]["restore-keys"] == "playwright-${{ steps.pw.outputs.key }}"
    assert restore["with"]["key"] != restore["with"]["restore-keys"]
    save = _step("Keep the Playwright browser and its packages for the next run")
    assert save["uses"].startswith("actions/cache/save@")
    assert save["if"] == "steps.pwinstall.outputs.save != ''"
    assert save["with"]["path"] == restore["with"]["path"]
    names = [s.get("name") for s in _steps()]
    assert names.index(save["name"]) == names.index("Install Python dependencies & Playwright") + 1
