"""Exercise Stable's actual shell steps with a registry that can fail or change tags."""

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

WORKFLOW = yaml.safe_load((Path(__file__).resolve().parents[1] / ".github/workflows/promote.yml").read_text())
JOBS = WORKFLOW["jobs"]
PICK = next(s for s in JOBS["pick"]["steps"] if s.get("id") == "pick")
RESOLVE = next(s for s in JOBS["pick"]["steps"] if s.get("id") == "resolve")
COPY = next(s for s in JOBS["promote"]["steps"] if s["name"].startswith("Verify and retag"))
FULL = "sha256:" + "a" * 64
CORE = "sha256:" + "b" * 64
BASE = "sha256:" + "c" * 64

STUBS = r"""
gh() {
  if [ "$1" = api ]; then
    if [ "$2" = repos/test/repo/releases/765 ]; then
      echo "$CURRENT_CANDIDATE"
      return
    fi
    [ "$2" = --paginate ] || return 1
    if [ "${4:-}" = --jq ]; then
      echo "read current Stable" >> "$LOG"
      if [ -n "$RELEASES" ]; then jq -r "$5" <<< "$RELEASES"; else echo v2.0.9; fi
      [ "$FAULT" != releases ] || return 1
      return
    fi
    printf '%s\n' "$RELEASES"
    return
  fi
  [ "$3" = v2.0.9 ] && [ "$FAULT" != download ] || return 1
  mkdir previous
  printf 'KIBOTO_IMAGE="%s@%s"\n' "$IMAGE" "$INSTALLER" > previous/install.sh
  (cd previous && sha256sum install.sh > SHA256SUMS)
  if [ "$FAULT" = corrupt ]; then echo x >> previous/install.sh; fi
  if [ "$FAULT" = duplicate ]; then (cd previous && sha256sum install.sh >> SHA256SUMS); fi
}
docker() {
  echo "$*" >> calls
  if [ "$3" = create ]; then
    [ "$FAULT" != write ] || return 1
    return 0
  fi
  local value=$DIGEST
  case "$4" in
    *:2.0.9) value=$BASE ;;
    *:stable|*:latest)
      if ! grep -q "imagetools create" calls; then value=$CHANNEL; fi
      ;;
    *-core) value=$CORE_DIGEST ;;
  esac
  if [ "$4" = "$TARGET" ]; then
    case "$FAULT" in
      missing) return 1 ;;
      error) printf '{"digest":"%s"}\n' "$value"; return 1 ;;
      malformed) value=sha256:abc ;;
      changed) value=$BASE ;;
      moved-base) value=$CORE_DIGEST ;;
    esac
  fi
  printf '{"digest":"%s"}\n' "$value"
}
cosign() {
  echo "$*" >> "$LOG"
  [ "$FAULT" != "$1" ] || return 1
  [ "$FAULT" != signature ] || [ "$2" != "$OLD_IMAGE@$CORE_DIGEST" ]
}
# The offline test image lacks jq. CI exercises the real filter.
if ! command -v jq >/dev/null; then
  jq() { python3 -c 'import json, sys; print(json.load(sys.stdin)["digest"])'; }
fi
"""


def run(tmp_path, step, fault="", target="", **overrides):
    env = {
        **os.environ,
        "IMAGE": "primary",
        "OLD_IMAGE": "legacy",
        "VERSION": "2.0.10",
        "MINOR": "2.0",
        "DIGEST": FULL,
        "CORE_DIGEST": CORE,
        "BASE": BASE,
        "LOG": str(tmp_path / "calls"),
        "INSTALLER": BASE,
        "GITHUB_REPOSITORY": "test/repo",
        "PREV": "2.0.9",
        "FROM_DIGEST": BASE,
        "CHANNEL": BASE,
        "CURRENT_CANDIDATE": "v2.0.10",
        "RID": "765",
        "RELEASES": "",
        "GITHUB_OUTPUT": "outputs",
        "GITHUB_STEP_SUMMARY": "summary",
        "FAULT": fault,
        "TARGET": target,
        **overrides,
    }
    script = STUBS + step["run"].replace("${{ github.repository }}", "test/repo")
    result = subprocess.run(["bash", "-c", script], cwd=tmp_path, env=env, capture_output=True, text=True)
    calls = tmp_path / "calls"
    return result, calls.read_text().splitlines() if calls.exists() else []


def test_pick_pins_both_images_and_the_immediate_upgrade_source(tmp_path):
    result, calls = run(tmp_path, RESOLVE)
    assert result.returncode == 0, result.stderr
    assert dict(line.split("=") for line in (tmp_path / "outputs").read_text().splitlines()) == {
        "digest": FULL,
        "core_digest": CORE,
        "prev": "2.0.9",
        "from_digest": BASE,
    }
    for key in ("digest", "core_digest"):
        assert JOBS["pick"]["outputs"][key] == "${{ steps.resolve.outputs." + key + " }}"
        assert COPY["env"][key.upper()] == "${{ needs.pick.outputs." + key + " }}"
    assert "skipped" not in JOBS["promote"]["if"]
    assert RESOLVE["env"]["PREV"] == "${{ steps.pick.outputs.prev }}"
    verified = [line for line in calls if line.startswith("verify")]
    assert len(verified) == 2
    assert all("ci.yml@refs/tags/v2.0.9 " in line for line in verified)
    assert verified[1].startswith(f"verify primary@{BASE} ")


@pytest.mark.parametrize("target", ["primary:2.0.10", "primary:2.0.10-core", "primary:2.0.9"])
@pytest.mark.parametrize("fault", ["malformed", "error"])
def test_no_fallback_when_a_required_digest_is_unavailable(tmp_path, target, fault):
    result, calls = run(tmp_path, RESOLVE, fault, target)
    assert result.returncode != 0
    assert not any("2.0.8" in line for line in calls)
    assert not (tmp_path / "outputs").exists()


@pytest.mark.parametrize("target", ["primary:2.0.10", "primary:2.0.10-core", "legacy:2.0.10", "legacy:2.0.10-core"])
@pytest.mark.parametrize("fault", ["missing", "changed", "error"])
def test_no_tag_moves_on_lookup_failure_or_digest_drift(tmp_path, target, fault):
    result, calls = run(tmp_path, COPY, fault, target)
    assert result.returncode != 0
    assert any(target in line for line in calls)
    assert not any("create" in line for line in calls)


def test_last_signature_failure_still_blocks_every_copy(tmp_path):
    result, calls = run(tmp_path, COPY, "signature")
    assert result.returncode != 0
    assert not any("create" in line for line in calls)


def test_only_the_verified_indexes_move_and_latest_waits_for_readback(tmp_path):
    result, calls = run(tmp_path, COPY)
    assert result.returncode == 0, result.stderr
    writes = [line for line in calls if "create" in line]
    assert len(writes) == 4
    assert calls[calls.index(writes[0]) - 1] == "read current Stable"
    for key in ("prev", "from_digest"):
        assert COPY["env"][key.upper()] == "${{ needs.pick.outputs." + key + " }}"
    assert sum(line.startswith("verify ") for line in calls[: calls.index(writes[0])]) == 4
    for image in ("primary", "legacy"):
        for suffix, digest in (("", FULL), ("-core", CORE)):
            assert any(line.endswith(f" {image}@{digest}") and f"-t {image}:stable{suffix} " in line for line in writes)
    assert JOBS["promote"]["steps"][-2] == COPY
    assert "if" not in JOBS["promote"]["steps"][-1]
    assert "make_latest=true" in JOBS["promote"]["steps"][-1]["run"]


@pytest.mark.parametrize("fault", ["write", "changed"])
def test_incomplete_retag_fails_before_marking_latest(tmp_path, fault):
    result, calls = run(tmp_path, COPY, fault, "legacy:stable-core")
    assert result.returncode != 0
    assert any("create" in line for line in calls)


@pytest.mark.parametrize("fault", ["verify", "verify-blob", "corrupt", "duplicate", "download"])
def test_upgrade_needs_verified_installer_and_image(tmp_path, fault):
    result, _ = run(tmp_path, RESOLVE, fault)
    assert result.returncode != 0
    assert not (tmp_path / "outputs").exists()


@pytest.mark.parametrize("change", [{"INSTALLER": CORE}, {"PREV": ""}, {"PREV": "2.0.11"}])
def test_wrong_digest_or_unusable_baseline_fails_closed(tmp_path, change):
    result, _ = run(tmp_path, RESOLVE, **change)
    assert result.returncode != 0
    assert not (tmp_path / "outputs").exists()


def release(tag, pre=False, **extra):
    date = "2026-06-01T00:00:00Z"
    return dict(tag_name=tag, draft=False, prerelease=pre, published_at=date, created_at=date, id=1, name=tag) | extra


@pytest.mark.skipif(not shutil.which("jq"), reason="needs the Actions runner's jq")
@pytest.mark.parametrize("want", ["", "v2.0.12"])
@pytest.mark.parametrize("newer_stable", [False, True])
def test_both_dispatch_and_schedule_use_the_highest_published_stable(tmp_path, want, newer_stable):
    first = [
        release("v2.0.12", pre=True),
        release("v2.0.11", pre=True),
        release("v2.0.10", draft=True),
        release("v2.0.9", published_at=None),
        release("v2.0.7"),
    ]
    second = [release("v2.0.8"), release("v1.9.30")]
    if newer_stable:
        second.append(release("v2.0.13"))
    result, _ = run(
        tmp_path,
        PICK,
        WANT=want,
        SOAK_DAYS="0",
        SKIP="true",
        RELEASES=json.dumps(first) + "\n" + json.dumps(second),
    )
    assert result.returncode == 0, result.stderr
    outputs = dict(line.split("=", 1) for line in (tmp_path / "outputs").read_text().splitlines())
    if newer_stable:
        assert outputs == {"go": "false"}
    else:
        assert outputs["go"] == "true" and outputs["prev"] == "2.0.8"
        assert outputs["tag"] == "v2.0.12"


@pytest.mark.skipif(not shutil.which("jq"), reason="exercises the Actions release filter")
@pytest.mark.parametrize("current", ["v2.0.8", "v2.0.10", "v2.0.11", None])
def test_retry_rechecks_published_stable_before_any_write(tmp_path, current):
    # The saved run tested 2.0.9 -> 2.0.10. The registry can still look unchanged.
    first = [release("v2.0.10", pre=True), release("v2.0.12", draft=True)]
    second = [release(current)] if current else []
    result, calls = run(tmp_path, COPY, RELEASES=json.dumps(first) + "\n" + json.dumps(second))
    assert result.returncode != 0
    assert not any("create" in line for line in calls)


@pytest.mark.parametrize(
    "change",
    [
        {"fault": "releases"},
        {"fault": "moved-base", "target": "primary:2.0.9"},
        {"CHANNEL": CORE},
        {"CURRENT_CANDIDATE": ""},
        {"CURRENT_CANDIDATE": "v2.0.11"},
    ],
)
def test_stale_promotion_cannot_move_any_tag(tmp_path, change):
    result, calls = run(tmp_path, COPY, **change)
    assert result.returncode != 0
    assert not any("create" in line for line in calls)


def test_retry_can_finish_its_own_partial_write(tmp_path):
    result, calls = run(tmp_path, COPY, CHANNEL=FULL)
    assert result.returncode == 0, result.stderr
    assert sum("create" in line for line in calls) == 4
