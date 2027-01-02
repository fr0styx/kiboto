"""The release qualification must run real jobs for a pinned build every scheduled night."""

import json
import os
import re
import shutil
import subprocess
from datetime import date
from pathlib import Path

import pytest
import yaml

from scripts.os_release_check import clean_week

PATH = Path(__file__).resolve().parents[1] / ".github/workflows/os-candidate.yml"
WORKFLOW = yaml.safe_load(PATH.read_text())
JOBS = WORKFLOW["jobs"]
CHECK = JOBS["pin"]["steps"][-1]["run"]
EVIDENCE = JOBS["evidence"]["steps"][-1]
ISO = "a" * 64
REV = "b" * 40
FULL = "sha256:" + "c" * 64
BASE = "sha256:" + "d" * 64
IMAGE = WORKFLOW["env"]["IMAGE"]
PIN = f"v2.1.10 {REV} {ISO} {FULL} v2.1.9 {BASE}"
CHECKS = ["install", "upgrade", "secure-boot", "published"]

STUBS = r"""
gh() {
  case "$2" in
    --paginate)
      [ "$4" = --jq ] || return 1
      if [ -n "$RELEASES" ]; then jq -r "$5" <<< "$RELEASES"; else echo v2.1.9; fi
      [ "$FAULT" != releases ] || return 1
      ;;
    */commits/v2.1.10) echo "$REVISION" ;;
    */actions/runs/*) echo "$CREATED" ;;
    download)
      mkdir "$3"
      local ref=$CANDIDATE
      if [ "$3" != v2.1.10 ]; then ref=$BASE; fi
      printf 'KIBOTO_IMAGE="%s"\n' "$ref" > "$3/install.sh"
      (cd "$3" && sha256sum install.sh > SHA256SUMS)
      echo "$ISO  kiboto-$3-install.iso" >> "$3/SHA256SUMS"
      if [ "$FAULT" = corrupt ]; then echo x >> "$3/install.sh"; fi
      if [ "$FAULT" = duplicate ]; then echo "$ISO  kiboto-$3-install.iso" >> "$3/SHA256SUMS"; fi
      ;;
    *) return 1 ;;
  esac
}
docker() {
  [ "${!#}" = "$CANDIDATE" ] || return 1
  case "$1" in
    pull) return 0 ;;
    image)
      echo "BUILD_COMMIT=$BUILT"
      echo "KIBOTO_CHANNEL=release"
      echo "KIBOTO_IMAGE_VARIANT=$VARIANT"
      ;;
    *) return 1 ;;
  esac
}
cosign() {
  echo "$*" >> calls
  [ "$FAULT" != "$1" ]
}
"""


def run(tmp_path, script, **overrides):
    env = dict(
        os.environ,
        PIN=PIN,
        REVISION=REV,
        BUILT=REV,
        VARIANT="full",
        ISO=ISO,
        IMAGE=IMAGE,
        CANDIDATE=f"{IMAGE}@{FULL}",
        BASE=f"{IMAGE}@{BASE}",
        GITHUB_REPOSITORY="fr0styx/kiboto",
        GITHUB_RUN_ID="12345",
        CREATED="2026-03-07T02:40:00Z",
        GITHUB_RUN_ATTEMPT="1",
        GITHUB_EVENT_NAME="schedule",
        GITHUB_OUTPUT="outputs",
        GITHUB_STEP_SUMMARY="summary",
        RESULTS="success success success success success",
        FAULT="",
        RELEASES="",
    )
    return subprocess.run(
        ["bash", "-c", STUBS + script], cwd=tmp_path, env=env | overrides, capture_output=True, text=True
    )


def test_read_only_schedule_runs_every_check_at_the_pinned_revision():
    assert WORKFLOW[True] == {"schedule": [{"cron": "40 2 * * *"}]}
    assert WORKFLOW["permissions"] == {"contents": "read", "packages": "read"}
    for job in JOBS.values():
        assert set(job.get("permissions", {}).values()) <= {"read"}
    assert "github.sha" not in PATH.read_text()
    assert "os-nightly" not in PATH.read_text()
    assert JOBS["evidence"]["needs"] == ["pin", *CHECKS]
    assert JOBS["pin"]["if"] == "vars.OS_QUALIFICATION_PIN != ''"
    assert JOBS["evidence"]["if"] == "always() && vars.OS_QUALIFICATION_PIN != ''"
    assert EVIDENCE["env"]["RESULTS"] == " ".join("${{ needs." + job + ".result }}" for job in ["pin", *CHECKS])
    for job in CHECKS:
        assert JOBS[job]["needs"] == ["pin"]
        assert "if" not in JOBS[job]
        steps = JOBS[job]["steps"]
        assert steps[0]["with"]["persist-credentials"] is False
        if job == "published":
            checker = steps[0]["with"]["ref"]
            assert re.fullmatch("[a-f0-9]{40}", checker)
            assert steps[1]["env"]["CHECKER"] == checker
        else:
            assert steps[0]["with"]["ref"] == "${{ needs.pin.outputs.revision }}"
        assert all("if" not in step and "continue-on-error" not in step for step in steps)
        assert steps[-1]["env"]["IMAGE_REF"] == "${{ needs.pin.outputs.image }}"
        assert 'install_check.sh "$IMAGE_REF"' in steps[-1]["run"]
    assert JOBS["install"]["steps"][-1]["env"]["KB_OS_UPDATE"] == "1"
    assert JOBS["upgrade"]["steps"][-1]["env"]["KB_OS_FROM"] == "${{ needs.pin.outputs.base }}"
    assert JOBS["upgrade"]["steps"][-1]["env"]["KB_OS_SIGNED"] == "1"
    assert JOBS["secure-boot"]["steps"][-1]["env"]["KB_OS_SECURE_BOOT"] == "1"
    assert JOBS["published"]["steps"][-1]["env"]["KB_ISO_FILE"] == "${{ runner.temp }}/candidate.iso"
    assert "sha256sum -c --strict" in JOBS["published"]["steps"][-2]["run"]


def test_pins_verified_release_installers_and_signatures(tmp_path):
    result = run(tmp_path, CHECK)
    assert result.returncode == 0, result.stderr
    assert dict(line.split("=") for line in (tmp_path / "outputs").read_text().splitlines()) == {
        "tag": "v2.1.10",
        "revision": REV,
        "image": f"{IMAGE}@{FULL}",
        "base": f"{IMAGE}@{BASE}",
        "iso": ISO,
    }
    calls = (tmp_path / "calls").read_text().splitlines()
    assert len(calls) == 4
    for line, tag in zip(calls, ["v2.1.10"] * 2 + ["v2.1.9"] * 2, strict=True):
        assert (
            "--certificate-identity https://github.com/fr0styx/kiboto/.github/workflows/ci.yml@refs/tags/" + tag in line
        )
        assert "--certificate-oidc-issuer https://token.actions.githubusercontent.com" in line


@pytest.mark.parametrize(
    "change",
    [
        {"PIN": ""},
        {"PIN": PIN + "\nextra=1"},
        {"PIN": PIN.replace(REV, "main")},
        {"PIN": PIN.replace(BASE, FULL)},
        {"PIN": PIN.replace("v2.1.9", "v2.1.7")},
        {"FAULT": "releases"},
        {"PIN": PIN.replace("v2.1.9", "v2.1.11")},
        {"PIN": PIN.replace("v2.1.9", "v2.1.10")},
        {"REVISION": "e" * 40},
        {"BUILT": "f" * 40},
        {"VARIANT": "core"},
        {"ISO": "e" * 64},
        {"CANDIDATE": f"{IMAGE}@{BASE}"},
        {"BASE": f"{IMAGE}@{FULL}"},
        {"FAULT": "corrupt"},
        {"FAULT": "duplicate"},
        {"FAULT": "verify"},
        {"FAULT": "verify-blob"},
        {"GITHUB_EVENT_NAME": "workflow_dispatch"},
        {"GITHUB_RUN_ATTEMPT": "2"},
    ],
)
def test_invalid_or_changed_pin_never_reaches_a_vm(tmp_path, change):
    result = run(tmp_path, CHECK, **change)
    assert result.returncode != 0
    assert not (tmp_path / "outputs").exists()


@pytest.mark.parametrize(
    "change",
    [
        {"RESULTS": "success success skipped success success"},
        {"RESULTS": "success failure success success success"},
        {"RESULTS": "success success success success cancelled"},
        {"GITHUB_RUN_ATTEMPT": "2"},
        {"GITHUB_RUN_ID": "not-a-run"},
        {"GITHUB_RUN_ID": "01234"},
        {"CREATED": "2026-03-07T02:39:59Z"},
        {"CREATED": "2026-02-30T05:59:00Z"},
    ],
)
def test_skips_or_replays_cannot_leave_a_passing_record(tmp_path, change):
    result = run(tmp_path, EVIDENCE["run"], **change)
    assert result.returncode != 0
    assert not (tmp_path / "summary").exists()


@pytest.mark.skipif(not shutil.which("jq"), reason="requires jq like the Actions runner")
def test_complete_night_produces_the_release_review_format(tmp_path):
    result = run(tmp_path, EVIDENCE["run"])
    assert result.returncode == 0, result.stderr
    row = json.loads((tmp_path / "summary").read_text().split("~~~json")[1].split("~~~")[0])
    assert row["record"] == "12345" and row["day"] == "2026-03-07"
    week = [dict(row, day=f"2026-03-0{i}", record=str(i)) for i in range(1, 7)] + [row]
    assert clean_week(week, REV, ISO, date(2026, 3, 7))


def test_iso_checker_without_published_file_support_is_rejected(tmp_path):
    scripts = tmp_path / "scripts"
    scripts.mkdir()
    (scripts / "iso_start_files.sh").write_text("echo start")
    (scripts / "iso_install_check.sh").write_text("echo rebuilt")
    step = JOBS["published"]["steps"][1]
    script = 'git() { echo "$CHECKER"; }\n' + step["run"]
    result = run(tmp_path, script, **step["env"])
    assert result.returncode != 0 and "does not support published install images" in result.stdout


@pytest.mark.parametrize("reported,passed", [("rebuilt", False), ("b" * 64, False), (ISO, True)])
def test_published_install_must_identify_the_actual_file(tmp_path, reported, passed):
    scripts = tmp_path / "scripts"
    scripts.mkdir()
    (scripts / "iso_install_check.sh").write_text(
        'test -s "$KB_ISO_FILE" || exit 1\necho "candidate.iso, sha256 $REPORTED, which installs bundle"\n'
    )
    iso = tmp_path / "candidate.iso"
    iso.write_bytes(b"installer")
    result = run(
        tmp_path,
        JOBS["published"]["steps"][-1]["run"],
        KB_ISO_FILE=str(iso),
        RUNNER_TEMP=str(tmp_path),
        IMAGE_REF=f"{IMAGE}@{FULL}",
        REPORTED=reported,
    )
    assert (result.returncode == 0) is passed, result.stderr


@pytest.mark.skipif(not shutil.which("jq"), reason="exercises the Actions release filter")
@pytest.mark.parametrize("stable", ["v2.1.9", "v2.1.10", "v2.1.11", None])
def test_candidate_requires_current_published_stable_across_pages(tmp_path, stable):
    def release(tag, **overrides):
        return dict(tag_name=tag, published_at="2026-03-01", draft=False, prerelease=False) | overrides

    first = [
        release("v2.1.12", draft=True),
        release("v2.1.13", published_at=None),
        release("v2.1.14", prerelease=True),
    ]
    second = [release(stable), release("v2.1.7")] if stable else []
    result = run(tmp_path, CHECK, RELEASES=json.dumps(first) + "\n" + json.dumps(second))
    assert (result.returncode == 0) is (stable == "v2.1.9"), result.stderr
    assert (tmp_path / "outputs").exists() is (stable == "v2.1.9")
