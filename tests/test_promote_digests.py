"""Exercise Stable's actual shell steps with a registry that can fail or change tags."""

import hashlib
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
MARK = JOBS["promote"]["steps"][-1]
FULL = "sha256:" + "a" * 64
CORE = "sha256:" + "b" * 64
BASE = "sha256:" + "c" * 64

ISO = "kiboto-v2.0.10-install.iso"
FAST = "kiboto-v2.0.10-install-fast.iso"
NATIVE = "kiboto-v2.0.10-native-amd64.tar.zst"
SIGNATURE = "SHA256SUMS.sigstore.json"


def digest(data):
    return hashlib.sha256(data.encode()).hexdigest()


def fixture_assets(fast=True):
    files = ["install.sh", NATIVE, ISO] + ([FAST] if fast else [])
    sums = "".join(f"{digest(name)}  {name}\n" for name in files)
    pins = {name: [i, "sha256:" + digest(name)] for i, name in enumerate(files, 1)}
    pins["SHA256SUMS"] = [5, "sha256:" + digest(sums)]
    pins[SIGNATURE] = [6, "sha256:" + digest("signature")]
    return sums, pins


def metadata(pins):
    return [
        dict(name=name, id=identity, digest=checksum, state="uploaded") for name, (identity, checksum) in pins.items()
    ]


STUBS = r"""
gh() {
  if [ "$1" = api ]; then
    if [ "$2" = -X ] && [ "$3" = PATCH ]; then
      echo "PATCH $4" >> "$LOG"
      [ "$FAULT" != patch ]
      return
    fi
    if [ "$2" = repos/test/repo/releases/765 ]; then
      echo "read candidate" >> "$LOG"
      echo "$CANDIDATE_JSON"
      [ "$FAULT" != candidate ]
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
    sums, pins = fixture_assets()
    candidate = release(overrides.get("CURRENT_CANDIDATE", "v2.0.10"), pre=True, id=765, assets=metadata(pins))
    env = {
        **os.environ,
        "ASSETS": json.dumps(pins),
        "ISO_MANIFEST": digest(sums),
        "BUNDLE_MANIFEST": digest(sums),
        "CANDIDATE_JSON": json.dumps(candidate),
        "RUNNER_TEMP": str(tmp_path),
        "GITHUB_RUN_ATTEMPT": "1",
        "NAME": "v2.0.10 (beta)",
        "TAG": "v2.0.10",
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
        "GITHUB_OUTPUT": str(tmp_path / "outputs"),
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
    assert "read current Stable" in calls[: calls.index(writes[0])]
    assert calls[calls.index(writes[0]) - 1] == "read candidate"
    for key in ("prev", "from_digest"):
        assert COPY["env"][key.upper()] == "${{ needs.pick.outputs." + key + " }}"
    assert sum(line.startswith("verify ") for line in calls[: calls.index(writes[0])]) == 4
    for image in ("primary", "legacy"):
        for suffix, digest in (("", FULL), ("-core", CORE)):
            assert any(line.endswith(f" {image}@{digest}") and f"-t {image}:stable{suffix} " in line for line in writes)
    assert JOBS["promote"]["steps"][-2] == COPY
    assert "if" not in JOBS["promote"]["steps"][-1]
    assert "make_latest=true" in MARK["run"]
    for key in ("NAME", "RID", "VERSION", "ISO_MANIFEST", "BUNDLE_MANIFEST", "ASSETS", "GH_TOKEN"):
        assert MARK["env"][key] == COPY["env"][key]
    result, calls = run(tmp_path, MARK)
    assert result.returncode == 0, result.stderr
    assert "inspect legacy:2.0-core " in calls[-3]
    assert calls[-2:] == ["read candidate", "PATCH repos/test/repo/releases/765"]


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
def test_promotion_rechecks_published_stable_before_any_write(tmp_path, current):
    # The upgrade tested 2.0.9 -> 2.0.10. The registry can still look unchanged.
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


def test_fresh_run_can_finish_a_partial_write_of_the_same_build(tmp_path):
    result, calls = run(tmp_path, COPY, CHANNEL=FULL)
    assert result.returncode == 0, result.stderr
    assert sum("create" in line for line in calls) == 4


def test_uses_the_repository_hold_at_selection_without_an_extra_secret():
    assert PICK["env"]["HOLD"] == "${{ vars.HOLD_RELEASES }}"
    assert "RELEASE_VARIABLES_READ_TOKEN" not in str(WORKFLOW)
    assert "actions/variables" not in str(WORKFLOW)
    assert "!cancelled()" in JOBS["promote"]["if"]


@pytest.mark.parametrize("attempt", ["2", "3", "", "invalid"])
def test_reruns_cannot_reuse_a_saved_hold_decision(tmp_path, attempt):
    result, calls = run(tmp_path, COPY, GITHUB_RUN_ATTEMPT=attempt, CHANNEL=FULL)
    assert result.returncode != 0
    assert "Run workflow" in result.stdout
    assert not any("create" in line for line in calls)


@pytest.mark.skipif(not shutil.which("jq"), reason="exercises the Actions release filter")
@pytest.mark.parametrize("want", ["", "v2.0.10"])
@pytest.mark.parametrize("hold", ["all", "v2.0.10", "v2.0.9, v2.0.10\tv2.0.11", "v2.0.11,all"])
def test_new_runs_respect_holds_even_when_skipping_soak(tmp_path, want, hold):
    releases = [release("v2.0.10", pre=True), release("v2.0.9")]
    result, _ = run(tmp_path, PICK, WANT=want, HOLD=hold, SOAK_DAYS="0", SKIP="true", RELEASES=json.dumps(releases))
    assert result.returncode == 0, result.stderr
    assert (tmp_path / "outputs").read_text().splitlines() == ["go=false"]


@pytest.mark.parametrize(
    "change",
    [
        {"ASSETS": ""},
        {"ISO_MANIFEST": "a" * 64},
        {"BUNDLE_MANIFEST": "a" * 64},
    ],
)
def test_unmatched_install_evidence_blocks_copy(tmp_path, change):
    result, calls = run(tmp_path, COPY, **change)
    assert result.returncode != 0
    assert not any("create" in line for line in calls)


@pytest.mark.parametrize("name", ["SHA256SUMS", SIGNATURE, "install.sh", NATIVE, ISO, FAST])
@pytest.mark.parametrize("change", [None, {"id": 99}, {"digest": BASE}, {"state": "starter"}])
def test_copy_rejects_changed_or_withdrawn_assets_even_on_same_release(tmp_path, name, change):
    assets = metadata(fixture_assets()[1])
    item = next(a for a in assets if a["name"] == name)
    if change:
        item.update(change)
    else:
        assets.remove(item)
    candidate = release("v2.0.10", pre=True, id=765, assets=assets)
    result, calls = run(tmp_path, COPY, CANDIDATE_JSON=json.dumps(candidate))
    assert result.returncode != 0
    assert not any("create" in line for line in calls)


@pytest.mark.parametrize(
    "change",
    [
        {"id": 766},
        {"tag_name": "v2.0.11"},
        {"draft": True},
        {"prerelease": False},
        {"published_at": None},
        {"assets": []},
        {"assets": [a | {"id": 99} if a["name"] == ISO else a for a in metadata(fixture_assets()[1])]},
        {"assets": [a | {"digest": BASE} if a["name"] == SIGNATURE else a for a in metadata(fixture_assets()[1])]},
    ],
)
def test_release_changed_during_copy_cannot_be_marked_latest(tmp_path, change):
    result, calls = run(tmp_path, COPY)
    assert result.returncode == 0, result.stderr
    assert sum("create" in line for line in calls) == 4
    candidate = release("v2.0.10", pre=True, id=765, assets=metadata(fixture_assets()[1])) | change
    result, calls = run(tmp_path, MARK, CANDIDATE_JSON=json.dumps(candidate))
    assert result.returncode != 0
    assert calls[-1] == "read candidate"
    assert not any("PATCH" in line for line in calls)


@pytest.mark.parametrize("fault", ["candidate", "patch"])
def test_final_api_failure_is_fatal_even_with_valid_output(tmp_path, fault):
    result, _ = run(tmp_path, COPY)
    assert result.returncode == 0, result.stderr
    result, calls = run(tmp_path, MARK, fault)
    assert result.returncode != 0
    assert any("PATCH" in line for line in calls) == (fault == "patch")


@pytest.mark.parametrize("fast", [True, False])
def test_installs_supply_matching_evidence_even_when_fast_is_omitted(tmp_path, fast):
    sums, pins = fixture_assets(fast)
    candidate = release("v2.0.10", pre=True, id=765, assets=metadata(pins))
    for folder in ("native-bundle", "published"):
        (tmp_path / folder).mkdir()
        (tmp_path / folder / "SHA256SUMS").write_text(sums)
    (tmp_path / "published" / SIGNATURE).write_text("signature")
    evidence = {}
    for job, file, key in [
        ("verify-iso", "", "bundle_manifest"),
        ("verify-published", "install", "iso_manifest"),
        ("verify-published", "install-fast", "assets"),
    ]:
        spec = JOBS[job]
        step = next(s for s in spec["steps"] if s.get("id") == "evidence")
        assert spec["steps"][-2] == step and "if" not in step
        assert spec["outputs"][key] == "${{ steps.evidence.outputs." + key + " }}"
        assert COPY["env"][key.upper()] == "${{ needs." + job + ".outputs." + key + " }}"
        result, _ = run(tmp_path, step, FILE=file, CANDIDATE_JSON=json.dumps(candidate))
        assert result.returncode == 0, result.stderr
        line = (tmp_path / "outputs").read_text().splitlines()[-1]
        assert line.startswith(key + "=")
        evidence[key.upper()] = line.split("=", 1)[1]
    assert json.loads(evidence["ASSETS"]) == pins
    result, calls = run(tmp_path, COPY, CANDIDATE_JSON=json.dumps(candidate), **evidence)
    assert result.returncode == 0, result.stderr
    assert sum("create" in line for line in calls) == 4
    result, calls = run(tmp_path, MARK, CANDIDATE_JSON=json.dumps(candidate), **evidence)
    assert result.returncode == 0, result.stderr
    assert calls[-1] == "PATCH repos/test/repo/releases/765"


@pytest.mark.parametrize("fault", ["unsigned", "wrong", "duplicate", "missing", "unlisted"])
def test_evidence_requires_exact_uploaded_assets_from_the_signed_manifest(tmp_path, fault):
    sums, pins = fixture_assets(fast=fault != "unlisted")
    if fault == "duplicate":
        sums += sums.splitlines(keepends=True)[0]
    if fault == "missing":
        sums = "".join(sums.splitlines(keepends=True)[1:])
    pins["SHA256SUMS"][1] = "sha256:" + digest(sums)
    if fault == "wrong":
        pins[ISO][1] = BASE
    if fault == "unsigned":
        del pins[SIGNATURE]
    if fault == "unlisted":
        pins[FAST] = [7, BASE]
    folder = tmp_path / "published"
    folder.mkdir()
    (folder / "SHA256SUMS").write_text(sums)
    (folder / SIGNATURE).write_text("signature")
    candidate = release("v2.0.10", pre=True, id=765, assets=metadata(pins))
    step = next(s for s in JOBS["verify-published"]["steps"] if s.get("id") == "evidence")
    result, _ = run(tmp_path, step, FILE="install-fast", CANDIDATE_JSON=json.dumps(candidate))
    assert result.returncode != 0
    assert (tmp_path / "outputs").read_text() == ""
