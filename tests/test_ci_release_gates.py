"""The release gates in CI block a bad image before any tag points at it (OPS-9, OPS-10)."""

import json
import os

import pytest
import yaml

CI = os.path.join(os.path.dirname(os.path.dirname(__file__)), ".github", "workflows", "ci.yml")


def _jobs():
    with open(CI, encoding="utf-8") as f:
        return yaml.safe_load(f)["jobs"]


def _steps(job="publish"):
    return _jobs()[job]["steps"]


def _index(steps, prefix):
    return next(i for i, s in enumerate(steps) if s.get("name", "").startswith(prefix))


# Each release gate and the job that runs it (the image is built and checked while the tests
# run; CI speed-up, 12 Nov 2026)
GATES = {
    "Smoke-test the built image (amd64": "check-image",
    "Smoke-test the built image (arm64": "smoke-arm64",
    "Scan image with Trivy": "check-image",
    "Upgrade and rollback test": "update-test",
}


def test_arm64_smoke_and_upgrade_tests_are_blocking():
    jobs = _jobs()
    for prefix in ("Smoke-test the built image (arm64", "Upgrade and rollback test"):
        job = jobs[GATES[prefix]]
        step = job["steps"][_index(job["steps"], prefix)]
        assert not step.get("continue-on-error"), prefix
        assert not job.get("continue-on-error"), prefix


def test_every_gate_runs_before_the_image_is_signed_and_tagged():
    jobs = _jobs()
    steps = jobs["publish"]["steps"]
    assert _index(steps, "Sign image digest") < _index(steps, "Publish tags")
    needs = set(jobs["publish"]["needs"])
    # every test job and every image check must pass before anything is signed or tagged
    assert {
        "lint",
        "lint-and-test",
        "frontend-tests",
        "frontend",
        "frontend-checks",
        "e2e-integration",
        "still-latest",
        "build-image",
    } <= needs
    assert {"frontend-tests", "frontend", "frontend-checks"} <= set(jobs["still-latest"]["needs"])
    assert "lint" in jobs["still-latest"]["needs"]
    # the idle minute (PERF-10) is still one of the browser-test jobs
    e2e = jobs["e2e-integration"]["strategy"]["matrix"]["include"]
    assert any(e["idle"] is True for e in e2e) and all(e["part"] for e in e2e if not e["idle"])
    for prefix, job in GATES.items():
        assert job in needs, prefix
        _index(jobs[job]["steps"], prefix)  # the gate is really in that job
        # and is not skipped while the build runs: no condition, or exactly the build's own
        assert jobs[job].get("if") in (None, jobs["build-image"]["if"]), job
    # nothing before the publish job tags or signs the image
    for name, job in jobs.items():
        if name in ("publish", "publish-release", "create-release"):
            continue
        for s in job.get("steps", []):
            run = str(s.get("run", ""))
            assert "cosign sign" not in run, (name, s.get("name"))
            # the join prints the two architectures' index with --dry-run and stores it by digest:
            # a tag is pushed only by publish
            for line in run.splitlines():
                if "imagetools create" in line:
                    assert "--dry-run" in line, (name, s.get("name"), line)
    # main's publishing does not wait for the update and Secure Boot checks, so a push deploys as
    # fast as before (machines on Kiboto OS take only version tags)
    assert "os-upgrade" not in jobs["publish"]["needs"] and "os-secure-boot" not in jobs["publish"]["needs"]
    assert "refs/tags/v" not in jobs["publish"]["if"] and "environment" not in jobs["publish"]
    # what a release waits for; its condition asks the first four to have passed (test_os_image_release.py)
    gates = ["publish-release", "os-upgrade", "os-secure-boot", "native-bundle"]
    assert jobs["create-release"]["needs"] == [*gates, "finished-system"]


def test_frontend_tests_run_in_parts_and_are_checked_whole():
    """The frontend tests run in three parts side by side; one job merges their results and coverage
    and checks the same coverage floors and changed-lines check the single job did (7 Dec 2026)."""
    jobs = _jobs()
    parts, merge = jobs["frontend-tests"], jobs["frontend"]
    shards = parts["strategy"]["matrix"]["shard"]
    assert shards == list(range(1, len(shards) + 1)) and len(shards) == 3
    assert parts["name"].endswith(f"/{len(shards)})")
    run = next(s for s in parts["steps"] if "test:shard" in str(s.get("run", "")))
    assert run["env"]["KIBOTO_TEST_SHARD"] == "${{ matrix.shard }}/3"
    assert "blob-${{ matrix.shard }}.json" in run["run"]
    upload = next(s for s in parts["steps"] if str(s.get("uses", "")).startswith("actions/upload-artifact"))
    assert upload["with"]["if-no-files-found"] == "error"
    # the merge waits for every part, needs all of their reports, and runs the coverage floors
    assert merge["needs"] == ["plan", "frontend-tests"]
    steps = [str(s.get("run", "")) for s in merge["steps"]]
    merged = next(i for i, r in enumerate(steps) if "npm run test:merge" in r)
    assert "-eq 3" in steps[merged]
    diff = next(i for i, r in enumerate(steps) if "diff-cover coverage/lcov.info" in r)
    assert merged < diff and "--fail-under=60" in steps[diff]
    # the npm audit gate still runs once per run, in a part that every run has
    audits = [
        (n, s)
        for n in ("frontend-tests", "frontend")
        for s in jobs[n]["steps"]
        if "npm-audit-gate" in str(s.get("run", ""))
    ]
    assert len(audits) == 1 and audits[0][1].get("if") in (None, "matrix.shard == 1")
    # npm run test:coverage (the gate and preflight) is unchanged; the merge reads the same config
    root = os.path.dirname(os.path.dirname(__file__))
    with open(os.path.join(root, "package.json"), encoding="utf-8") as f:
        scripts = json.load(f)["scripts"]
    assert scripts["test:coverage"] == "node ./node_modules/vitest/dist/cli.js run --coverage"
    assert "--config" not in scripts["test:merge"] and "--coverage" in scripts["test:merge"]
    assert "--merge-reports=vitest-reports" in scripts["test:merge"]
    assert "--config vitest.shard.config.mjs" in scripts["test:shard"] and "--reporter=blob" in scripts["test:shard"]
    # nothing is published before the parts and the merge have passed
    for job in ("publish", "publish-release", "still-latest"):
        assert {"frontend-tests", "frontend"} <= set(jobs[job]["needs"]), job


def test_a_version_tag_is_signed_and_tagged_only_after_every_kiboto_os_check():
    """A version tag's image is signed and :beta moves only once the install check, the update from
    the release before and the Secure Boot check have all passed, and after the release approval."""
    jobs = _jobs()
    release, main = jobs["publish-release"], jobs["publish"]
    assert {"os-install", "os-upgrade", "os-secure-boot"} <= set(release["needs"])
    assert set(main["needs"]) <= set(release["needs"])  # and every gate main's publishing has
    assert release["if"].endswith("&& startsWith(github.ref, 'refs/tags/v')")
    assert "needs.still-latest.outputs.latest == 'true'" in release["if"]
    assert release["environment"] == "release"
    # the very same steps, matrix and permissions as main's publishing (one YAML anchor)
    assert release["steps"] == main["steps"] and release["strategy"] == main["strategy"]
    assert release["permissions"] == main["permissions"]
    # no other job signs or moves a tag on a version tag: main's publishing never runs there
    assert "refs/tags/v" not in main["if"]
    for job in ("os-install", "os-upgrade", "os-secure-boot"):
        assert "refs/tags/v" in jobs[job]["if"], job  # the checks run on version tags


def test_smoke_script_runs_each_platform_by_its_own_manifest():
    """Running a second platform of an already pulled digest fails ("cannot overwrite digest")."""
    root = os.path.dirname(os.path.dirname(__file__))
    with open(os.path.join(root, "scripts", "smoke_test.sh"), encoding="utf-8") as f:
        script = f.read()
    assert "imagetools inspect --raw" in script and 'ref="$repo@$platform_digest"' in script


def test_published_images_can_be_smoke_tested_on_demand():
    root = os.path.dirname(os.path.dirname(__file__))
    with open(os.path.join(root, ".github", "workflows", "smoke.yml"), encoding="utf-8") as f:
        wf = yaml.safe_load(f)
    run = wf["jobs"]["smoke"]["steps"][-1]["run"]
    assert "scripts/smoke_test.sh" in run
    assert "${{" not in run  # inputs reach the script through env, never pasted into the shell


def test_changed_backend_lines_must_be_tested():
    """Diff coverage: new code cannot hide behind the overall percentage."""
    root = os.path.dirname(os.path.dirname(__file__))
    with open(os.path.join(root, ".github", "workflows", "ci.yml"), encoding="utf-8") as f:
        job = yaml.safe_load(f)["jobs"]["lint-and-test"]
    run = "\n".join(s.get("run", "") for s in job["steps"])
    assert "diff-cover coverage.xml" in run and "--fail-under=80" in run
    # it compares with an earlier commit, so the whole history is there first (without its files)
    names = [s.get("name") for s in job["steps"]]
    history = job["steps"][names.index("Fetch the history")]["run"]
    assert "--unshallow --filter=blob:none" in history and '"$GITHUB_SHA"' in history
    assert "for try in 1 2 3" in history and '[ "$try" -lt 3 ] || exit 1' in history
    assert names.index("Fetch the history") < names.index("Changed lines are tested (diff coverage)")
    with open(os.path.join(root, "requirements-dev.txt"), encoding="utf-8") as f:
        assert "diff-cover==" in f.read()


def test_the_unit_suite_also_runs_on_the_python_kiboto_os_uses():
    """Kiboto OS makes its environment from Debian 13's python3, not the image's Python. The suite
    runs there too, before anything is signed, tagged or deployed."""
    jobs = _jobs()
    job = jobs["unit-debian13"]
    assert job["container"] in ("debian:13", "mirror.gcr.io/library/debian:13")  # Debian 13's current Python
    steps = "\n".join(str(step.get("run", "")) for step in job["steps"])
    assert "apt-get install" in steps and "python3 python3-venv" in steps
    assert "setup-python" not in str(job["steps"])  # never a Python from elsewhere
    assert "pip install --require-hashes -r requirements.lock" in steps
    assert "-m pytest" in steps and "continue-on-error" not in str(job)
    assert "unit-debian13" in jobs["publish"]["needs"] and "unit-debian13" in jobs["still-latest"]["needs"]
    # a timing test among parallel workers fails by chance: it is timed alone, once, after them
    assert "--deselect tests/test_rag_eval_baseline.py::test_search_stays_fast" in steps
    names = [step.get("name") for step in job["steps"]]
    assert names.index("Search speed") > names.index("Run Pytest Shard with Coverage")
    speed = job["steps"][names.index("Search speed")]
    assert speed["if"] == "matrix.shard == 5" and "-p no:cov" in speed["run"]
    assert 5 in job["strategy"]["matrix"]["shard"]  # there is such a part
    assert speed["run"].endswith("tests/test_rag_eval_baseline.py::test_search_stays_fast")


def test_the_unit_suite_runs_once_with_coverage_on_debian_13s_python():
    """One Python unit suite (22 Dec 2026): Debian 13's Python, six parts with coverage, combined and
    checked by a merge job on the same Python. The floor and the changed-lines rule stay."""
    jobs = _jobs()
    job, merge = jobs["unit-debian13"], jobs["lint-and-test"]
    assert job["strategy"]["matrix"]["shard"] == [1, 2, 3, 4, 5, 6] and job["name"].endswith("/6)")
    run = next(s for s in job["steps"] if "-m pytest" in str(s.get("run", "")))
    assert "--cov=backend --cov=app --cov-report=" in run["run"]
    assert run["env"]["COVERAGE_FILE"] == "cov-shards/shard-${{ matrix.shard }}.coverage"
    assert run["env"]["KIBOTO_PYTEST_SHARD"] == "${{ matrix.shard }}/6"
    assert run["env"]["KIBOTO_OWN_RCLONE_IN_CI"] == "1"  # restic and Kiboto's own rclone are there
    assert '-m "not single_thread"' in run["run"]
    solo = next(s for s in job["steps"] if "-m single_thread" in str(s.get("run", "")))
    assert solo["if"] == "matrix.shard == 1" and solo["env"]["COVERAGE_FILE"] == "cov-shards/shard-1.coverage"
    assert "KIBOTO_PYTEST_SHARD" not in solo["env"] and "scripts.pytest_shard" not in solo["run"]
    assert "-o faulthandler_timeout=0" in solo["run"] and "timeout -k 10s 300s" in solo["run"]
    assert "error:This process:DeprecationWarning" in solo["run"]
    assert "--cov-append --cov=backend" in solo["run"] and " -n " not in solo["run"]
    setup = "\n".join(str(s.get("run", "")) for s in job["steps"])
    assert " restic " in setup and "packaging/rclone/fetch.sh amd64" in setup and "gpgv libjxl0.11" in setup
    assert " jq acl" in setup  # the jq and setfacl tests still run (they did on the Ubuntu runner)
    assert '"$VENV/bin/python" scripts/check_lock_versions.py' in setup  # the test tools moved nothing the image ships
    upload = next(s for s in job["steps"] if str(s.get("uses", "")).startswith("actions/upload-artifact"))
    assert upload["with"]["name"] == "coverage-shard-${{ matrix.shard }}"
    # no other job runs the unit suite: nothing installs another Python for it
    for name, other in jobs.items():
        if name in ("unit-debian13", "lint-and-test"):
            continue
        for s in other.get("steps", []):
            assert "--cov=backend" not in str(s.get("run", "")), name
    # the merge job reads the coverage on the Python that measured it, with paths relative to the
    # checkout (the shards ran in other containers)
    assert merge["needs"] == ["plan", "unit-debian13"] and merge["container"] == job["container"]
    assert "setup-python" not in str(merge["steps"])
    steps = "\n".join(str(s.get("run", "")) for s in merge["steps"])
    assert "-eq 6" in steps and "--fail-under=81" in steps and "--fail-under=80" in steps
    assert 'safe.directory "$GITHUB_WORKSPACE"' in steps  # git refuses a checkout another user owns
    root = os.path.dirname(os.path.dirname(__file__))
    import tomllib

    with open(os.path.join(root, "pyproject.toml"), "rb") as f:
        assert tomllib.load(f)["tool"]["coverage"]["run"]["relative_files"] is True


# the jobs that only test, and skip on main when the pull request run of the same commit passed them
TEST_JOBS = {
    "lint",
    "unit-debian13",
    "storage-real",
    "frontend-tests",
    "frontend-build",
    "frontend-checks",
    "e2e-integration",
}
# and the ones that merge the parts of a test suite: main's rules require them, not the parts
AFTER_TESTS = {"lint-and-test": "unit-debian13", "frontend": "frontend-tests"}


def test_main_does_not_repeat_the_tests_its_pull_request_passed():
    jobs = _jobs()
    plan = jobs["plan"]
    assert "needs" not in plan and "if" not in plan
    assert plan["permissions"] == {"contents": "read", "actions": "read", "pull-requests": "read"}
    assert set(plan["outputs"]) == {"tested", "os"}
    for name in TEST_JOBS:
        assert jobs[name]["needs"] == ["plan"], name
        assert jobs[name]["if"] == "needs.plan.outputs.tested != 'true'", name
    # building, checking and publishing the image never depend on it
    for name in ("build-arch", "build-image", "native-bundle", "check-image", "update-test", "smoke-arm64"):
        assert "plan" not in jobs[name].get("needs", []) and "tested" not in str(jobs[name].get("if")), name
    # every test job is checked by still-latest: skipped only because the pull request passed it,
    # never failed or cancelled; publishing needs still-latest and every image check to succeed
    latest = jobs["still-latest"]
    assert TEST_JOBS | set(AFTER_TESTS) | {"plan"} <= set(latest["needs"])
    for words in (
        "!cancelled()",
        "!contains(needs.*.result, 'failure')",
        "!contains(needs.*.result, 'cancelled')",
        "needs.plan.result == 'success'",
        "(needs.plan.outputs.tested == 'true' || !contains(needs.*.result, 'skipped'))",
    ):
        assert words in latest["if"], words
    publish = jobs["publish"]
    assert TEST_JOBS | set(AFTER_TESTS) | {"plan", "still-latest"} <= set(publish["needs"])
    for words in (
        "!cancelled()",
        "!contains(needs.*.result, 'failure')",
        "!contains(needs.*.result, 'cancelled')",
        "needs.still-latest.result == 'success'",
        "needs.still-latest.outputs.latest == 'true'",
    ):
        assert words in publish["if"], words
    for name in ("build-image", "check-image", "update-test", "smoke-arm64"):
        assert f"needs.{name}.result == 'success'" in publish["if"], name
    # the install check may be skipped only when plan did not ask for it
    assert (
        "(needs.os-install.result == 'success' || (needs.os-install.result == 'skipped' && needs.plan.outputs.os != 'true'))"
        in publish["if"]
    )


def test_browser_tests_get_ready_while_the_frontend_is_built():
    """They start with the run, and wait for the build only when their own setup is done."""
    jobs = _jobs()
    job, build = jobs["e2e-integration"], jobs["frontend-build"]
    assert job["permissions"] == {"contents": "read", "actions": "read"}
    names = [s.get("name") for s in job["steps"]]
    wait = job["steps"][names.index("Wait for the built frontend")]
    assert wait["run"] == f'sh scripts/ci_wait_artifact.sh frontend-static "{build["name"]}"'
    assert wait["if"] == "${{ !matrix.idle }}"  # the idle minute measures the server alone
    ready = names.index("Install Python dependencies & Playwright")
    download = names.index("Download built frontend static distribution and axe-core")
    assert ready < names.index("Wait for the built frontend") < download
    shared = next(s for s in build["steps"] if str(s.get("uses", "")).startswith("actions/upload-artifact"))
    assert shared["with"]["name"] == "frontend-static" == job["steps"][download]["with"]["name"]


def _wait(tmp_path, artifacts, jobs, minutes="1"):
    """Runs scripts/ci_wait_artifact.sh with a stand-in for gh: artifacts answers one call after the
    other (the last one stays), jobs is the list of jobs."""
    import subprocess

    (tmp_path / "counts").write_text("\n".join(artifacts) + "\n")
    (tmp_path / "jobs").write_text(jobs)
    gh = tmp_path / "gh"
    gh.write_text(
        "#!/bin/sh\n"
        f"cd {tmp_path}\n"
        "grep -q refused counts && { echo 'HTTP 403: rate limit' >&2; exit 1; }\n"
        'case "$*" in\n'
        "  *artifacts?name=frontend-static*) head -1 counts;"
        " [ $(wc -l < counts) -gt 1 ] && { sed 1d counts > c2; mv c2 counts; }; exit 0 ;;\n"
        "  *jobs?per_page*) cat jobs ;;\n"
        "  *) exit 1 ;;\n"
        "esac\n"
    )
    gh.chmod(0o755)
    root = os.path.dirname(os.path.dirname(__file__))
    done = subprocess.run(  # noqa: S603
        ["/bin/sh", os.path.join(root, "scripts", "ci_wait_artifact.sh"), "frontend-static", "Build"],
        env={
            "PATH": f"{tmp_path}:/usr/bin:/bin",
            "GITHUB_REPOSITORY": "o/r",
            "GITHUB_RUN_ID": "1",
            "KB_WAIT_STEP": "0",
            "KB_WAIT_MINUTES": minutes,
        },
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    return done.returncode, done.stdout


def test_waiting_for_the_built_frontend(tmp_path):
    assert _wait(tmp_path, ["1"], "")[0] == 0
    # not there yet, the API failing once in between
    assert _wait(tmp_path, ["0", "", "0", "0", "1"], "Build\tin_progress\t\n")[0] == 0
    # shared just before the build job ended
    assert _wait(tmp_path, ["0", "0", "0", "1"], "Build\tcompleted\tsuccess\n")[0] == 0
    # the build failed: the browser tests fail with it, at once
    code, said = _wait(tmp_path, ["0"], "Other\tcompleted\tsuccess\nBuild\tcompleted\tfailure\n")
    assert code == 1 and "ended (completed failure) without sharing frontend-static" in said
    # out of time: it fails, and says why GitHub gave no answer
    code, said = _wait(tmp_path, ["refused"], "", minutes="0")
    assert code == 1 and "did not share frontend-static in 0 minutes. HTTP 403: rate limit" in said


def test_the_wait_does_not_count_while_the_build_is_queued():
    """28 Dec 2026: with eleven pull requests at once the build waited 15 minutes for a free runner,
    and the browser tests that waited for it failed."""
    root = os.path.dirname(os.path.dirname(__file__))
    with open(os.path.join(root, "scripts", "ci_wait_artifact.sh"), encoding="utf-8") as f:
        script = f.read()
    moved = "queued* | waiting* | pending*) END=$(($(date +%s) + ${KB_WAIT_MINUTES:-15} * 60)) ;;"
    assert moved in script and script.index('case "$state" in') < script.index(moved) < script.index('-ge "$END"')


def test_a_download_that_hangs_is_tried_again():
    """git reads these two itself; without them one silent connection held a whole run for minutes."""
    with open(CI, encoding="utf-8") as f:
        env = yaml.safe_load(f)["env"]
    assert int(env["GIT_HTTP_LOW_SPEED_LIMIT"]) > 0 and 10 <= int(env["GIT_HTTP_LOW_SPEED_TIME"]) <= 60


def test_a_failed_part_never_leaves_its_required_check_skipped():
    """GitHub counts a skipped required check as passed (27 Dec 2026: a pull request with a failed
    frontend test could be merged). The job that merges the parts runs and fails instead; it is skipped
    only on main, when the pull request run passed every test."""
    jobs = _jobs()
    for name, parts in AFTER_TESTS.items():
        job = jobs[name]
        assert job["needs"] == ["plan", parts], name
        assert job["if"] == (
            "${{ !cancelled() && !(needs.plan.result == 'success' && needs.plan.outputs.tested == 'true') }}"
        ), name
        first = job["steps"][0]
        assert first["if"] == f"needs.{parts}.result != 'success'", name
        assert first["run"].strip().splitlines()[-1] == "exit 1", name
        assert "continue-on-error" not in first and "continue-on-error" not in job, name
    # the names main's rules require: under another name they would block nothing
    assert [jobs[n]["name"] for n in AFTER_TESTS] == ["Pytest Unit Suite", "Frontend Build & Test"]


def _plan(tmp_path, env, runs="0", compare=None, pr=None):
    """Runs the plan job's script with a stand-in for gh: runs answers the pull request query,
    compare the list of changed files (None: the API fails), pr the pull request the commit came
    from (its tree, main's tree, how it stands to main before it, its passed runs)."""
    import shutil
    import subprocess

    bash = shutil.which("bash")
    if not bash:
        import pytest

        pytest.skip("needs bash")
    step = _jobs()["plan"]["steps"][0]
    fake = tmp_path / "bin"
    fake.mkdir(exist_ok=True)
    answer = "" if compare is None else "\n".join(["ahead", str(len(compare)), *compare])
    (tmp_path / "compare.txt").write_text(answer + "\n" if answer else "")
    (fake / "gh").write_text(
        "#!/bin/sh\n"
        'case "$*" in\n'
        f"  *actions/workflows/ci.yml/runs*head_sha=abc*event=pull_request*status=success*) echo {runs} ;;\n"
        + (
            ""
            if pr is None
            else "  *commits/abc/pulls*) echo head1 ;;\n"
            f"  *git/commits/abc*) printf 'tree1\\nmain0\\n' ;;\n"
            f"  *git/commits/head1*) echo {pr['tree']} ;;\n"
            f"  *compare/main0...head1*) echo {pr['stands']} ;;\n"
            f"  *actions/workflows/ci.yml/runs*head_sha=head1*event=pull_request*status=success*) echo {pr['runs']} ;;\n"
        )
        + f"  *compare/before...abc*) [ -s {tmp_path}/compare.txt ] || exit 1; cat {tmp_path}/compare.txt ;;\n"
        "  *) exit 1 ;;\n"
        "esac\n"
    )
    (fake / "gh").chmod(0o755)
    out = tmp_path / "out"
    out.write_text("")
    full = {
        "PATH": f"{fake}:/usr/bin:/bin",
        "GITHUB_OUTPUT": str(out),
        "GITHUB_STEP_SUMMARY": str(tmp_path / "summary"),
        "OS_PATHS": step["env"]["OS_PATHS"],
        "REPO": "o/r",
        "SHA": "abc",
        "BEFORE": "before",
        **env,
    }
    done = subprocess.run([bash, "-e", "-c", step["run"]], env=full, capture_output=True, text=True, check=False)  # noqa: S603
    assert done.returncode == 0, done.stderr
    return dict(line.split("=", 1) for line in out.read_text().split())


def test_the_plan_tests_and_installs_whenever_in_doubt(tmp_path):
    main = {"EVENT": "push", "REF": "refs/heads/main"}
    # a pull request always tests everything; the Kiboto OS checks never run there
    assert _plan(tmp_path, {"EVENT": "pull_request", "REF": "refs/pull/1/merge"}, runs="1") == {
        "tested": "false",
        "os": "false",
    }
    # a version tag and stable: every test and every Kiboto OS check
    for ref in ("refs/tags/v2.1.6", "refs/tags/stable"):
        assert _plan(tmp_path, {"EVENT": "push", "REF": ref}, runs="1") == {"tested": "false", "os": "true"}
    # main, its pull request passed, nothing of Kiboto OS changed
    assert _plan(tmp_path, main, runs="1", compare=["frontend/src/app.js", "backend/services/files.py"]) == {
        "tested": "true",
        "os": "false",
    }
    # main without a passed pull request run (a direct push, or another way of merging)
    assert _plan(tmp_path, main, runs="0", compare=["README.md"])["tested"] == "false"
    # a Kiboto OS file anywhere in the push
    for f in (
        "packaging/image/menu.cfg",
        "backend/services/host_door.py",
        "backend/hardware/pal/pool_rules.py",
        "Dockerfile",
        "requirements.lock",
    ):
        assert _plan(tmp_path, main, runs="1", compare=["docs/a.md", f])["os"] == "true", f
    # the API failing, an unknown previous commit, 300 files or more: everything runs
    assert _plan(tmp_path, main, runs="x", compare=None) == {"tested": "false", "os": "true"}
    assert _plan(tmp_path, {**main, "BEFORE": "0" * 40}, runs="1", compare=["README.md"])["os"] == "true"
    assert _plan(tmp_path, main, runs="1", compare=[f"docs/{i}.md" for i in range(300)])["os"] == "true"
    # another branch (nothing pushes one; it would only test)
    assert _plan(tmp_path, {"EVENT": "push", "REF": "refs/heads/x"}, runs="1") == {"tested": "false", "os": "false"}


def test_a_squashed_pull_request_is_not_tested_twice(tmp_path):
    """GitHub's merge button makes a new commit: its tests are skipped only when its files are exactly
    those the pull request's passed run tested."""
    main = {"EVENT": "push", "REF": "refs/heads/main"}
    same = {"tree": "tree1", "stands": "ahead", "runs": "1"}

    def tested(**change):
        return _plan(tmp_path, main, runs="0", compare=["README.md"], pr={**same, **change})["tested"]

    assert tested() == "true"
    # which pull request it asks about: the one merged into main as this very commit (the stand-in for
    # gh does not run the filter, so its terms are checked here)
    asks = next(ln for ln in str(_jobs()["plan"]["steps"][0]["run"]).splitlines() if "/pulls" in ln)
    for term in ('.merge_commit_sha == \\"$SHA\\"', '.base.ref == \\"main\\"', ".merged_at != null"):
        assert term in asks, term
    assert tested(tree="tree2") == "false"  # other files than the pull request had
    assert tested(stands="diverged") == "false"  # main had moved on: the mix was never tested
    assert tested(stands="") == "false"  # the API gave no answer
    assert tested(runs="0") == "false"  # its run failed, or never finished
    # a tag never skips a test, whatever pull request it came from
    tag = {"EVENT": "push", "REF": "refs/tags/v2.1.6"}
    assert _plan(tmp_path, tag, runs="0", pr=same)["tested"] == "false"


def _os_paths():
    return _jobs()["plan"]["steps"][0]["env"]["OS_PATHS"].split()


def test_the_kiboto_os_files_cover_the_installer_door_and_updates():
    paths = _os_paths()
    for p in ("packaging/*", "Dockerfile", "requirements*.lock", "scripts/os_install_check.sh", "backend/door.py"):
        assert p in paths, p
    for p in ("backend/services/*door*.py", "backend/services/native_update.py", "backend/services/boot_*.py"):
        assert p in paths, p
    for p in (".github/workflows/ci.yml", ".github/workflows/os-install.yml", ".github/workflows/os-nightly.yml"):
        assert p in paths, p
    # every pattern names something that is there
    import glob

    root = os.path.dirname(os.path.dirname(__file__))
    for p in paths:
        assert glob.glob(os.path.join(root, p)) or glob.glob(os.path.join(root, p, "**"), recursive=True), p
    # and every agent reads the same list (AGENTS.md, "Where tests run")
    with open(os.path.join(root, "AGENTS.md"), encoding="utf-8") as f:
        agents = f.read()
    section = agents[agents.index("### 4.0 Where tests run") : agents.index("### 4.1 ")]
    for p in paths:
        assert f"`{p}`" in section, p


def test_the_kiboto_os_checks_run_each_night_on_the_newest_main_build():
    root = os.path.dirname(os.path.dirname(__file__))
    with open(os.path.join(root, ".github", "workflows", "os-nightly.yml"), encoding="utf-8") as f:
        wf = yaml.safe_load(f)
    on = wf.get("on") or wf.get(True)
    assert len(on["schedule"]) == 1 and "workflow_dispatch" in on
    jobs, ci = wf["jobs"], _jobs()
    pick = jobs["pick"]
    run = next(s for s in pick["steps"] if s.get("id") == "pick")["run"]
    assert 'tag="ghcr.io/fr0styx/kiboto:sha-${SHA:0:7}"' in run  # the build CI published for that commit
    assert "exit 1" in run and "::error title=No build to install::" in run  # no build: a red run
    assert "os-nightly.yml/runs?status=success" in run  # the same commit is checked once
    # a green CI run without a build is let go only when main has moved on (only the newest is published)
    assert "repos/$REPO/commits/main" in run and '[ "$head" != "$SHA" ]' in run
    # the same checks with the same choices as on main, on that build by its digest
    for name in ("os-install", "os-upgrade", "os-secure-boot", "os-prepare-disk"):
        job = jobs[name]
        assert job["uses"] == "./.github/workflows/os-install.yml" and job["needs"] == ["pick"], name
        assert job["with"]["image"] == "${{ needs.pick.outputs.image }}", name
        mains = {k: v for k, v in ci[name]["with"].items() if k != "early"}
        mains["fast"] = True  # main's own runs start from a prepared disk too
        assert {k: v for k, v in job["with"].items() if k != "image"} == mains, name
        assert job["permissions"] == ci[name]["permissions"], name
    # version tags still run all three before anything is signed
    release = ci["publish-release"]
    assert {"os-install", "os-upgrade", "os-secure-boot"} <= set(release["needs"])
    for name in ("publish-release", "os-upgrade", "os-secure-boot", "native-bundle"):
        assert name in ci["create-release"]["needs"]
        assert f"needs.{name}.result == 'success'" in ci["create-release"]["if"], name


def _pick(tmp_path, event="schedule", last="", tag=False, ci="completed success", head="abc1234567"):
    """Runs os-nightly's pick step with stand-ins for gh and docker."""
    import shutil
    import subprocess

    bash = shutil.which("bash")
    if not bash:
        import pytest

        pytest.skip("needs bash")
    with open(os.path.join(os.path.dirname(os.path.dirname(__file__)), ".github", "workflows", "os-nightly.yml")) as f:
        step = next(s for s in yaml.safe_load(f)["jobs"]["pick"]["steps"] if s.get("id") == "pick")
    fake = tmp_path / "bin"
    fake.mkdir(exist_ok=True)
    status, _, conclusion = ci.partition(" ")
    (fake / "gh").write_text(
        "#!/bin/sh\n"
        'case "$*" in\n'
        f'  *os-nightly.yml/runs*) echo "{last}" ;;\n'
        f'  *ci.yml/runs*head_sha=abc1234567*) echo "{status} {conclusion}" ;;\n'
        f'  *commits/main*) echo "{head}" ;;\n'
        "  *) exit 1 ;;\n"
        "esac\n"
    )
    digest = "sha256:" + "1" * 64
    (fake / "docker").write_text("#!/bin/sh\n" + (f'echo "Name: x"; echo "Digest: {digest}"\n' if tag else "exit 1\n"))
    for f in ("gh", "docker"):
        (fake / f).chmod(0o755)
    out = tmp_path / "out"
    out.write_text("")
    env = {
        "PATH": f"{fake}:/usr/bin:/bin",
        "GITHUB_OUTPUT": str(out),
        "GITHUB_STEP_SUMMARY": str(tmp_path / "summary"),
        "REPO": "o/r",
        "SHA": "abc1234567",
        "EVENT": event,
    }
    done = subprocess.run([bash, "-e", "-c", step["run"]], env=env, capture_output=True, text=True, check=False)  # noqa: S603
    return done.returncode, out.read_text().strip()


def test_the_nightly_installs_the_newest_main_build_once(tmp_path):
    image = "image=ghcr.io/fr0styx/kiboto@sha256:" + "1" * 64
    assert _pick(tmp_path, tag=True) == (0, image)  # main's newest build, by its digest
    assert _pick(tmp_path, tag=True, last="abc1234567") == (0, "")  # checked already: nothing to do
    assert _pick(tmp_path, event="workflow_dispatch", tag=True, last="abc1234567") == (0, image)  # by hand: again
    # no build: a newer commit came after it (only the newest is published) -> the next night checks that
    assert _pick(tmp_path, head="def") == (0, "")
    # no build and main has not moved, or its CI failed: a red run
    assert _pick(tmp_path)[0] != 0
    assert _pick(tmp_path, ci="completed failure", head="def")[0] != 0


def test_every_browser_test_runs_in_exactly_one_lane():
    """The browser tests are shared out over the runners' lanes (scripts/e2e_lanes.py); one left out
    would never run."""
    from scripts import e2e_lanes

    job = _jobs()["e2e-integration"]
    parts = [e for e in job["strategy"]["matrix"]["include"] if not e["idle"]]
    run = next(s for s in job["steps"] if "e2e_lanes.py" in str(s.get("run")))
    assert run["if"] == "${{ !matrix.idle }}" and "matrix.part" in run["run"] and "continue-on-error" not in run
    lanes = int(run["run"].split("--lanes ")[1].split()[0])
    # every part of the plan has a runner, under the name main's rules require
    assert [e["part"] for e in parts] == [f"{n}/6" for n in range(1, 7)]
    assert [e["shard"] for e in parts] == [f"{n} of 6" for n in range(1, 7)]
    taken = [n for e in parts for n in e2e_lanes.lanes_of(*e2e_lanes.parse_part(e["part"]), lanes)]
    assert sorted(taken) == list(range(1, 6 * lanes + 1))
    # and every test, one without a recorded time too, is in exactly one lane
    times = {"a": 9.0, "b": 5.0, "c": 1.0}
    tests = ["a", "b", "c", *(f"new-{n}" for n in range(40))]
    shared = e2e_lanes.plan(tests, 6 * lanes, times)
    assert sorted(t for lane in shared for t in lane) == sorted(tests)
    assert shared == e2e_lanes.plan(list(reversed(tests)), 6 * lanes, times)  # the same in every lane


def test_a_lane_runs_only_its_own_browser_tests(monkeypatch):
    from types import SimpleNamespace as N

    from scripts import e2e_lanes

    dropped = []
    config = N(hook=N(pytest_deselected=lambda items: dropped.extend(items)))
    every = [N(nodeid=f"tests/test_e2e_x.py::test_{n}") for n in range(20)]
    seen = []
    for lane in range(1, 7):
        monkeypatch.setenv("KIBOTO_E2E_LANE", f"{lane}/6")
        items = list(every)
        e2e_lanes.pytest_collection_modifyitems(config, items)
        seen += [i.nodeid for i in items]
    assert sorted(seen) == sorted(i.nodeid for i in every) and len(dropped) == 20 * 5
    monkeypatch.delenv("KIBOTO_E2E_LANE")  # without a lane every test runs
    items = list(every)
    e2e_lanes.pytest_collection_modifyitems(config, items)
    assert items == every


def test_the_split_accessibility_tests_still_open_every_page():
    from tests import test_e2e_a11y as a11y

    n = len(a11y.SETTINGS_PARTS)
    assert [p for part in a11y.SETTINGS_PARTS for p in a11y._part(a11y.PANES, part, n)] == a11y.PANES
    assert a11y._part(a11y.OTHER_LIGHT_THEMES, 1, 2) + a11y._part(a11y.OTHER_LIGHT_THEMES, 2, 2) == (
        a11y.OTHER_LIGHT_THEMES
    )


# --- Preview, the update channel moved by the nightly (22 Dec 2026) ------------------------------------


def _nightly():
    root = os.path.dirname(os.path.dirname(__file__))
    with open(os.path.join(root, ".github", "workflows", "os-nightly.yml"), encoding="utf-8") as f:
        return yaml.safe_load(f)


def _run_step(tmp_path, step, env, fakes):
    """Runs a workflow step's script in bash with stand-in commands; returns (code, outputs, summary)."""
    import shutil
    import subprocess

    bash = shutil.which("bash")
    if not bash:
        import pytest

        pytest.skip("needs bash")
    fake = tmp_path / "bin"
    fake.mkdir(exist_ok=True)
    for name, script in fakes.items():
        (fake / name).write_text("#!/bin/sh\n" + script)
        (fake / name).chmod(0o755)
    out, summary = tmp_path / "out", tmp_path / "summary"
    out.write_text("")
    summary.write_text("")
    full = {"PATH": f"{fake}:/usr/bin:/bin", "GITHUB_OUTPUT": str(out), "GITHUB_STEP_SUMMARY": str(summary), **env}
    done = subprocess.run(
        [bash, "-e", "-c", step["run"]], env=full, capture_output=True, text=True, cwd=tmp_path, check=False
    )  # noqa: S603
    return done.returncode, out.read_text(), summary.read_text() + done.stdout + done.stderr


ALL_PASSED = "pick=success os-install=success os-upgrade=success os-secure-boot=success os-prepare-disk=success"
IMAGE_OK = "ghcr.io/fr0styx/kiboto@sha256:" + "1" * 64


def _decide(tmp_path, ref="refs/heads/main", image=IMAGE_OK, results=ALL_PASSED, ci="completed success"):
    job = _nightly()["jobs"]["preview"]
    step = next(s for s in job["steps"] if s.get("id") == "decide")
    status, _, conclusion = ci.partition(" ")
    gh = f'case "$*" in\n  *ci.yml/runs*head_sha=abc1234567*) echo "{status} {conclusion}" ;;\n  *) exit 1 ;;\nesac\n'
    env = {"GH_TOKEN": "x", "REPO": "o/r", "SHA": "abc1234567", "REF": ref, "CHECKED": image, "RESULTS": results}
    code, out, said = _run_step(tmp_path, step, env, {"gh": gh, "sleep": "exit 0\n"})
    assert code == 0, said
    return out.strip(), said


def test_preview_moves_only_when_every_nightly_job_passed_on_main(tmp_path):
    wf = _nightly()
    job = wf["jobs"]["preview"]
    # after every job of the night, also when one failed (then it says why and moves nothing)
    assert set(job["needs"]) == set(wf["jobs"]) - {"preview"}
    assert "!cancelled()" in job["if"]
    decide = next(s for s in job["steps"] if s.get("id") == "decide")
    for name in job["needs"]:
        assert f"{name}=${{{{ needs.{name}.result }}}}" in decide["env"]["RESULTS"], name
    # every later step runs only on its yes
    for step in job["steps"]:
        if step is not decide:
            assert step["if"] == "steps.decide.outputs.go == 'true'", step.get("name")
    assert _decide(tmp_path)[0] == "go=true"
    for results in (
        ALL_PASSED.replace("os-upgrade=success", "os-upgrade=failure"),
        ALL_PASSED.replace("os-secure-boot=success", "os-secure-boot=cancelled"),
        ALL_PASSED.replace("os-install=success", "os-install=skipped"),
        ALL_PASSED.replace("os-prepare-disk=success", "os-prepare-disk=failure"),
    ):
        go, said = _decide(tmp_path, results=results)
        assert go == "go=false" and "Preview not moved:" in said, results
        assert "ended" in said
    # no build checked (main unchanged since the last night), or the commit's own CI run did not pass
    assert _decide(tmp_path, image="")[0] == "go=false"
    go, said = _decide(tmp_path, ci="completed failure")
    assert go == "go=false" and "did not pass" in said
    assert _decide(tmp_path, ci="none ")[0] == "go=false"


def test_no_tag_ever_moves_preview(tmp_path):
    wf = _nightly()
    on = wf.get("on") or wf.get(True)
    assert set(on) == {"schedule", "workflow_dispatch"}  # never started by a push, so never by a tag
    for ref in ("refs/tags/v2.1.6", "refs/tags/stable", "refs/heads/some-branch"):
        go, said = _decide(tmp_path, ref=ref)
        assert go == "go=false" and "only from main" in said, ref
    # CI's own publishing never names it: a version tag moves :beta and the version, main :edge and :main
    with open(CI, encoding="utf-8") as f:
        ci = f.read()
    assert "preview" not in "".join(line for line in ci.splitlines() if "type=raw" in line)
    assert "value=beta,enable=${{ startsWith(github.ref, 'refs/tags/v') }}" in ci  # installs from before Preview


OLD_PREVIEW = "0ld0000000"


def _move(tmp_path, core=True, checked=IMAGE_OK, old=OLD_PREVIEW, compare="ahead"):
    job = _nightly()["jobs"]["preview"]
    step = next(s for s in job["steps"] if s.get("name") == "Move Preview to the checked build")
    log = tmp_path / "log"
    log.write_text("")
    docker = (
        f'echo "docker $*" >> "{log}"\n'
        'case "$*" in\n'
        + ("" if core else '  *"kiboto:sha-abc1234-core"*) exit 1 ;;\n')
        + '  *"imagetools inspect"*) echo \'{"digest":"sha256:'
        + "1" * 64
        + "\"}' ;;\n"
        "esac\n"
    )
    fakes = {
        "docker": docker,
        "jq": 'sed -n \'s/.*"digest":"\\([^"]*\\)".*/\\1/p\'\n',
        "cosign": f'echo "cosign $*" >> "{log}"\n',
        # GitHub: the tag preview's commit (none: 404), and how the new commit compares with it
        "gh": f'echo "gh $*" >> "{log}"\n'
        'case "$*" in\n'
        + (f"  *git/ref/tags/preview*) echo {old} ;;\n" if old else "  *git/ref/tags/preview*) exit 1 ;;\n")
        + f"  *compare/*) echo {compare} ;;\n"
        "esac\n",
    }
    env = {
        "GH_TOKEN": "x",
        "REPO": "o/r",
        "SHA": "abc1234567",
        "CHECKED": checked,
        "IMAGE": job["env"]["IMAGE"],
    }
    code, _, said = _run_step(tmp_path, step, env, fakes)
    return code, log.read_text().splitlines(), said


def test_preview_points_at_the_signed_build_then_moves_its_tag(tmp_path):
    code, log, said = _move(tmp_path)
    assert code == 0, said
    verify = [i for i, line in enumerate(log) if line.startswith("cosign verify")]
    forward = [i for i, line in enumerate(log) if f"compare/{OLD_PREVIEW}...abc1234567" in line]
    create = [i for i, line in enumerate(log) if "imagetools create" in line]
    branch = [i for i, line in enumerate(log) if line.startswith("gh api -X PATCH")]
    # both variants: every signature and the direction checked before any tag moves, the git tag last
    assert len(verify) == 2 and len(forward) == 1 and len(create) == 2 and len(branch) == 1
    assert max(verify + forward) < min(create) and max(create) < branch[0]
    assert all("ci\\.yml@refs/heads/main$" in log[i] for i in verify)  # signed by CI on main, as :edge
    tags = " ".join(log[i] for i in create)
    for tag in ("kiboto:preview ", "kiboto:preview-core "):
        assert tag in tags + " ", tag
    # a lightweight tag, never a branch: the branch list stays main only
    assert "git/refs/tags/preview" in log[branch[0]] and "sha=abc1234567" in log[branch[0]]
    assert "force=true" in log[branch[0]]  # a tag does not fast-forward; the comparison above keeps it forward
    assert not any("heads/preview" in line for line in log)
    assert "Preview is now abc1234" in said


def test_the_first_preview_creates_its_tag(tmp_path):
    code, log, said = _move(tmp_path, old="")
    assert code == 0, said
    made = [line for line in log if line.startswith("gh api -X POST")]
    assert len(made) == 1 and "ref=refs/tags/preview" in made[0] and "sha=abc1234567" in made[0]
    assert not any("compare/" in line or "-X PATCH" in line for line in log)


@pytest.mark.parametrize("compare", ["behind", "diverged"])
def test_preview_never_moves_back(tmp_path, compare):
    # a re-run of an older night, or a commit main no longer leads to: nothing moves, and the summary says so
    code, log, said = _move(tmp_path, compare=compare)
    assert code == 0, said
    assert not any("imagetools create" in line or line.startswith("gh api -X") for line in log)
    assert f"Preview not moved: abc1234 is not newer than Preview (0ld0000, {compare})." in said


def test_no_workflow_runs_on_the_preview_tag():
    # moving the tag preview must not start a release or anything else: tag triggers are version tags
    # and stable, and a push trigger without tags never runs for a tag
    import fnmatch
    import glob

    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    for path in glob.glob(os.path.join(root, ".github", "workflows", "*.yml")):
        with open(path, encoding="utf-8") as f:
            on = yaml.safe_load(f).get(True) or {}
        on = {on: None} if isinstance(on, str) else dict.fromkeys(on) if isinstance(on, list) else on
        assert "create" not in on, path
        if "push" not in on:
            continue
        push = on["push"] or {}
        assert push, f"{path}: a push trigger without branches runs for every tag"
        assert "branches" in push or "tags" in push, path
        for pattern in push.get("tags") or []:
            assert not fnmatch.fnmatchcase("preview", pattern.replace("[0-9]+", "[0-9]")), (path, pattern)
        assert "tags-ignore" not in push and "branches-ignore" not in push, path


def test_preview_does_not_move_to_another_build_than_the_one_installed(tmp_path):
    code, log, _ = _move(tmp_path, checked="ghcr.io/fr0styx/kiboto@sha256:" + "2" * 64)
    assert code != 0
    assert not any("imagetools create" in line or line.startswith("gh api -X") for line in log)


def test_preview_moves_nothing_when_a_variant_was_not_published(tmp_path):
    code, log, _ = _move(tmp_path, core=False)
    assert code != 0
    assert not any("imagetools create" in line or line.startswith("gh api -X") for line in log)


def test_a_browser_test_lane_that_hangs_is_stopped_and_one_that_ends_gives_its_code():
    import subprocess
    import sys
    import time

    from scripts import e2e_lanes

    hung = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])  # noqa: S603
    assert e2e_lanes.ended(hung, time.monotonic() + 0.2) is None
    assert hung.poll() is not None
    done = subprocess.Popen([sys.executable, "-c", "raise SystemExit(3)"])  # noqa: S603
    assert e2e_lanes.ended(done, time.monotonic() + 30) == 3


def test_only_a_wait_that_ran_out_is_tried_again_by_itself():
    from scripts import e2e_lanes

    wait = "playwright._impl._errors.TimeoutError: Page.wait_for_selector: Timeout 6000ms exceeded."
    slow = f"FAILED tests/test_e2e_a.py::test_x[dark] - {wait}\n"
    wrong = "FAILED tests/test_e2e_b.py::test_y - AssertionError: light: frames differ after a TimeoutError\n"
    assert e2e_lanes.out_of_time(f"noise\n{slow}= 1 failed, 4 passed =\n") == ["tests/test_e2e_a.py::test_x[dark]"]
    assert e2e_lanes.out_of_time(wrong) == e2e_lanes.out_of_time(slow + wrong) == []  # it found something
    assert e2e_lanes.out_of_time(slow + f"ERROR tests/test_e2e_c.py::test_z - {wait}\n") == []  # its set-up broke
    assert e2e_lanes.out_of_time("FAILED tests/test_e2e_b.py::test_y\n") == []  # no reason given
    assert e2e_lanes.out_of_time(slow * 3) == [] and e2e_lanes.out_of_time("5 passed") == []


def test_a_lane_passes_only_when_its_slow_test_passes_by_itself(tmp_path, monkeypatch, capsys):
    import subprocess
    import sys

    from scripts import e2e_lanes

    ran, exits = [], [0, 1]

    def start(self, cmd, log):
        ran.append(cmd)
        log.write_text("the second log")
        return subprocess.Popen([sys.executable, "-c", f"raise SystemExit({exits.pop(0)})"])

    for passed in (True, False):
        lane = object.__new__(e2e_lanes.Lane)
        lane.name, lane.dir, lane.log, lane.env = "1/12", tmp_path, tmp_path / "tests.log", {"KIBOTO_E2E_LANE": "1/12"}
        lane.log.write_text("FAILED tests/test_e2e_a.py::test_x - playwright._impl._errors.TimeoutError: Timeout\n")
        lane.server = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        monkeypatch.setattr(e2e_lanes.Lane, "_start", start)
        try:
            assert lane.alone() is passed
        finally:
            lane.server.kill()
            lane.server.wait(10)
        assert "tests/test_e2e_a.py::test_x" in ran[-1] and "KIBOTO_E2E_LANE" not in lane.env
        assert ("::warning title=Slow browser test::" in capsys.readouterr().out) is passed
        assert lane.alone() is False  # its server is gone
