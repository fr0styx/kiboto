"""ADR 0009: known weaknesses in app images. Trivy in a short-lived container with no Docker socket,
a badge only for fixable Critical/High, a schedule that never reads images on a timer and waits for
sleeping drives."""

import importlib.util
import io
import json
import os
import pathlib
import time

import pytest

from backend import docker_proxy as dp
from backend.services import app_scan as sc
from backend.services import app_scan_trivy as tv

A = "sha256:" + "a" * 64
B = "sha256:" + "b" * 64
C = "sha256:" + "c" * 64
PINNED = "aquasec/trivy:0.69.3@sha256:" + "d" * 64


def vuln(cve, sev, pkg="openssl", fixed="3.0.15", installed="3.0.1"):
    return {
        "VulnerabilityID": cve,
        "PkgName": pkg,
        "InstalledVersion": installed,
        "FixedVersion": fixed,
        "Severity": sev,
        "Title": f"{cve} in {pkg}",
    }


REPORT = {
    "Results": [
        {
            "Target": "debian 12",
            "Vulnerabilities": [
                vuln("CVE-2026-0001", "HIGH"),
                vuln("CVE-2026-0002", "CRITICAL", fixed=""),  # no fix yet
                vuln("CVE-2026-0003", "LOW", pkg="zlib"),
                vuln("CVE-2026-0004", "CRITICAL", pkg="curl"),
            ],
        },
        {"Target": "app", "Vulnerabilities": [vuln("CVE-2026-0001", "HIGH")]},  # the same one twice
        {"Target": "empty", "Vulnerabilities": None},
    ]
}


@pytest.fixture
def scan(tmp_path, monkeypatch):
    monkeypatch.setattr(sc, "CONFIG_FILE", str(tmp_path / "app_scan.json"))
    monkeypatch.setattr(tv, "DIR", str(tmp_path / "trivy"))
    monkeypatch.setattr(sc, "_STATE", {"job": None, "watch_at": 0.0, "waiting": False})
    monkeypatch.setattr(sc, "_APPS", {"at": 0.0, "apps": {}})
    monkeypatch.setattr(sc, "_BADGES", {"at": 0.0, "data": {}})
    monkeypatch.setattr(sc, "kev_ids", lambda: set())
    monkeypatch.setattr(sc, "audit", lambda *a: None)
    monkeypatch.setattr(sc, "asleep", lambda: False)
    return tmp_path


def apps_of(*pairs):
    return {i: {"names": [n], "image": f"{n}:latest"} for i, n in pairs}


def test_the_report_is_counted_deduplicated_and_ordered():
    got = sc.parse_report(REPORT)
    assert got["counts"] == {"CRITICAL": 2, "HIGH": 1, "MEDIUM": 0, "LOW": 1, "UNKNOWN": 0}
    assert got["fixable"] == {"CRITICAL": 1, "HIGH": 1, "MEDIUM": 0, "LOW": 1, "UNKNOWN": 0}
    ids = [f["id"] for f in got["findings"]]
    # the fixable serious ones first (Critical before High), then the rest by severity
    assert ids == ["CVE-2026-0004", "CVE-2026-0001", "CVE-2026-0002", "CVE-2026-0003"]
    many = {"Results": [{"Vulnerabilities": [vuln(f"CVE-2026-{n:05d}", "LOW") for n in range(80)]}]}
    assert len(sc.parse_report(many)["findings"]) == sc.MAX_FINDINGS


def test_only_fixable_critical_and_high_make_a_badge():
    rec = sc.parse_report(REPORT)
    assert sc.verdict(rec, set()) == {"serious": 2, "kev": False, "look": "red"}  # a fixable Critical
    high_only = sc.parse_report({"Results": [{"Vulnerabilities": [vuln("CVE-1", "HIGH")]}]})
    assert sc.verdict(high_only, set())["look"] == "amber"
    assert sc.verdict(high_only, {"CVE-1"}) == {"serious": 1, "kev": True, "look": "red"}  # exploited now
    unfixed = sc.parse_report({"Results": [{"Vulnerabilities": [vuln("CVE-2", "CRITICAL", fixed="")]}]})
    lower = sc.parse_report({"Results": [{"Vulnerabilities": [vuln("CVE-3", "MEDIUM")]}]})
    for rec in (unfixed, lower):
        assert sc.verdict(rec, {"CVE-2", "CVE-3"}) == {"serious": 0, "kev": False, "look": ""}


def test_kev_ids_come_from_the_weakness_feed_only_while_it_is_on(monkeypatch):
    from backend import outside_checks
    from backend.services import weakness_feed

    monkeypatch.setattr(weakness_feed, "stored", lambda: {"entries": [{"cve": "CVE-9"}, {"cve": ""}]})
    monkeypatch.setattr(outside_checks, "enabled", lambda name: False)
    assert sc.kev_ids() == set()
    monkeypatch.setattr(outside_checks, "enabled", lambda name: name == "weakness_feed")
    assert sc.kev_ids() == {"CVE-9"}


def test_turning_on_needs_a_recorded_trivy_and_starts_one_job(scan, monkeypatch):
    started = []
    monkeypatch.setattr(sc, "start", lambda images, owner=None: started.append(images))
    monkeypatch.setattr(tv, "pinned_ok", lambda: False)
    with pytest.raises(tv.TrivyError):
        sc.save(on=True)
    assert sc.config()["on"] is False and started == []
    monkeypatch.setattr(tv, "pinned_ok", lambda: True)
    cfg = sc.save(on=True, hour=3)
    assert cfg["on"] and cfg["hour"] == 3 and cfg["java"] is False and started == ["all"]
    sc.save(on=True)  # already on: no second job
    assert started == ["all"]
    with pytest.raises(ValueError):
        sc.save(hour=24)


def test_switching_java_off_frees_its_database(scan):
    java_db = scan / "trivy" / "cache" / "java-db"
    java_db.mkdir(parents=True)
    (java_db / "trivy-java.db").write_bytes(b"x")
    sc.save(java=True)
    assert java_db.exists()
    sc.save(java=False)
    assert not java_db.exists()


def test_the_daily_update_is_owed_once_the_hour_came_and_a_failure_waits(scan):
    today4 = time.mktime(time.localtime()[:3] + (4, 0, 0, 0, 0, -1))
    cfg = {**sc.config(), "hour": 4}
    assert sc.due(today4 + 60, {**cfg, "db_updated_at": today4 - 3600})
    assert not sc.due(today4 + 60, {**cfg, "db_updated_at": today4 + 30})
    # before today's hour: yesterday's update counts
    assert not sc.due(today4 - 60, {**cfg, "db_updated_at": today4 - 20 * 3600})
    assert sc.due(today4 - 60, {**cfg, "db_updated_at": today4 - 25 * 3600})
    # a try that failed half an hour ago waits
    assert not sc.due(today4 + 3600, {**cfg, "db_updated_at": 0, "db_tried_at": today4 + 1800})
    assert sc.due(today4 + 4 * 3600, {**cfg, "db_updated_at": 0, "db_tried_at": today4 + 1800})


def test_the_minute_does_nothing_while_off_or_while_the_drive_sleeps(scan, monkeypatch):
    calls = []
    monkeypatch.setattr(sc, "start", lambda images, owner=None: calls.append(("start", images)))
    monkeypatch.setattr(sc, "apps_by_image", lambda force=False: calls.append("docker") or apps_of((A, "web")))
    sc.tick(time.time(), spawn=lambda *a: calls.append("spawn"))
    assert calls == []  # off: not even Docker is asked
    sc._store(on=True, db_updated_at=time.time())
    monkeypatch.setattr(sc, "asleep", lambda: True)
    monkeypatch.setattr(sc, "due", lambda now, cfg: True)
    sc.tick(time.time(), spawn=lambda *a: calls.append("spawn"))
    assert calls == [] and sc._STATE["waiting"] is True  # owed, and waits for the drive
    monkeypatch.setattr(sc, "asleep", lambda: False)
    sc.tick(time.time(), spawn=lambda *a: calls.append("spawn"))
    assert calls == [("start", "none")] and sc._STATE["waiting"] is False  # the update only: no image read


def test_a_new_image_under_an_app_is_read_right_away_and_only_once(scan, monkeypatch):
    sc._store(on=True, db_updated_at=time.time(), db_tried_at=time.time())
    monkeypatch.setattr(sc, "apps_by_image", lambda force=False: apps_of((A, "web"), (B, "db")))
    sc._write(A, image="web:latest", sbom_at=1.0)
    spawned = []
    now = time.time()
    sc.tick(now, spawn=lambda fn, ids, apps: spawned.append(ids))
    assert spawned == [[B]]
    sc.tick(now + 5, spawn=lambda fn, ids, apps: spawned.append(ids))  # within the minute: no look
    assert spawned == [[B]]
    sc._write(B, image="db:latest", error="could not read", tried_at=now)
    sc.tick(now + 120, spawn=lambda fn, ids, apps: spawned.append(ids))
    assert spawned == [[B]]  # a failed read is not tried again by itself
    assert sc.missing(apps_of((A, "web"), (B, "db")), retry=True) == [B]  # "Scan now" tries it again


def test_the_apps_images_come_from_docker_without_the_scanner(scan, monkeypatch):
    rows = [
        {"ImageID": A, "Image": "nginx:1", "Names": ["/web"], "Labels": {}},
        {"ImageID": A, "Image": "nginx:1", "Names": ["/web2"], "Labels": {}},
        {"ImageID": B, "Image": PINNED, "Names": ["/kiboto-trivy-1a2b"], "Labels": {"app": tv.NAME}},
        {"ImageID": "", "Image": "odd", "Names": ["/odd"]},
    ]
    asked = []
    monkeypatch.setattr(sc.docker_client, "request", lambda *a, **k: asked.append(a) or (200, rows))
    assert sc.apps_by_image() == {A: {"names": ["web", "web2"], "image": "nginx:1"}}
    sc.apps_by_image()
    assert len(asked) == 1  # cached

    def gone(*a, **k):
        raise sc.docker_client.DockerUnavailable(503, "no docker")

    monkeypatch.setattr(sc.docker_client, "request", gone)
    assert sc.apps_by_image(force=True) == {A: {"names": ["web", "web2"], "image": "nginx:1"}}  # the last list


def test_the_old_copy_an_update_kept_is_no_app_of_its_own(scan, monkeypatch):
    rows = [
        {"ImageID": B, "Image": "web:2", "Names": ["/web"], "Labels": {}},
        {"ImageID": A, "Image": A, "Names": ["/web.backup.1798473695"], "Labels": {}},
        {"ImageID": C, "Image": "backup:1", "Names": ["/my.backup.app"], "Labels": {}},
    ]
    monkeypatch.setattr(sc.docker_client, "request", lambda *a, **k: (200, rows))
    sc._store(on=True)
    for image_id in (A, B, C):
        sc._write(image_id, image="x", sbom_at=1.0, matched_at=1.0, **sc.parse_report(REPORT))
    assert sorted(r["name"] for r in sc.apps()) == ["my.backup.app", "web"]
    assert sc.serious_apps() == ["my.backup.app", "web"]
    sc.prune(sc.apps_by_image())
    assert sc.record(A) is None and sc.record(B)
    # the way back: the old version runs under the app's name again and is read as a new image
    rows[:] = [{"ImageID": A, "Image": A, "Names": ["/web"], "Labels": {}}]
    apps = sc.apps_by_image(force=True)
    assert apps[A]["names"] == ["web"] and sc.missing(apps) == [A]


def test_scan_new_reads_each_image_and_waits_for_a_running_job(scan, monkeypatch):
    read = []
    monkeypatch.setattr(sc, "scan_image", lambda image_id, ref: read.append(ref))
    sc.scan_new([A], apps_of((A, "web")))
    assert read == ["web:latest"] and not sc._RUN.locked()
    with sc._RUN:
        sc.scan_new([A], apps_of((A, "web")))
    assert read == ["web:latest"]


def test_a_job_runs_once_at_a_time_and_finishes_in_the_jobs_centre(scan, monkeypatch):
    from backend.services.jobs import job_manager

    finished = []
    said = []
    monkeypatch.setattr(
        job_manager, "finish", lambda job_id, status="done", **kw: finished.append(status) or said.append(kw)
    )
    monkeypatch.setattr(sc, "work", lambda images, progress: progress(50.0, "x"))
    job = sc.start("none")
    for _ in range(100):
        if finished:
            break
        time.sleep(0.02)
    assert job and finished == ["done"] and sc._STATE["job"] is None

    def boom(images, progress):
        raise tv.NoRoomForDb(4 * 10**9, 10**9)

    monkeypatch.setattr(sc, "work", boom)
    sc.start("none")
    for _ in range(100):
        if len(finished) == 2:
            break
        time.sleep(0.02)
    assert finished == ["done", "error"]
    assert said[1]["error_id"] == "ascan.no_room" and said[1]["error_params"] == {"need": 4, "free": 1}
    with sc._RUN:
        assert sc.start("none") is None


class FakeTrivy:
    def __init__(self, fail=()):
        self.calls = []
        self.fail = set(fail)

    def install(self, monkeypatch):
        monkeypatch.setattr(tv, "ensure_image", lambda: self.calls.append("image") or PINNED)
        monkeypatch.setattr(tv, "update_db", lambda java: self.calls.append(("db", java)))
        monkeypatch.setattr(tv, "db_built_at", lambda: 1700000000.0)
        monkeypatch.setattr(tv, "make_sbom", self.sbom)
        monkeypatch.setattr(tv, "match", self.match)

    def sbom(self, image_id):
        self.calls.append(("sbom", image_id))
        if image_id in self.fail:
            raise tv.TrivyError("Not enough room in Kiboto's data folder to read this image.")
        os.makedirs(tv.sub("sbom"), exist_ok=True)
        path = os.path.join(tv.sub("sbom"), f"{tv.hex_of(image_id)}.cdx.json")
        pathlib.Path(path).write_text("{}")
        return path

    def match(self, image_id):
        self.calls.append(("match", image_id))
        if image_id == B and "match" in self.fail:
            raise tv.TrivyError("database missing")
        return REPORT if image_id == A else {"Results": []}


def test_the_first_job_reads_every_image_then_matches_and_forgets_old_ones(scan, monkeypatch):
    fake = FakeTrivy(fail={C})
    fake.install(monkeypatch)
    monkeypatch.setattr(sc, "apps_by_image", lambda force=False: apps_of((A, "web"), (B, "db"), (C, "big")))
    sc._write("sha256:" + "e" * 64, image="gone:1", sbom_at=1.0)  # an image no app uses any more
    steps = []
    sc.work("all", lambda pct, what: steps.append(pct))
    assert fake.calls[:2] == ["image", ("db", False)]
    assert {c for c in fake.calls if c[0] == "sbom"} == {("sbom", A), ("sbom", B), ("sbom", C)}
    a, c = sc.record(A), sc.record(C)
    assert a["fixable"]["CRITICAL"] == 1 and a["db_built_at"] == 1700000000.0 and a["error"] == ""
    assert c["error"].startswith("Not enough room") and not c.get("sbom_at")
    assert sc.record("sha256:" + "e" * 64) is None
    assert steps == sorted(steps) and steps[-1] < 100
    assert sc.config()["db_updated_at"] > 0 and sc.config()["last_error"] == ""
    # the daily job: the database and the matching only, no image is read
    fake.calls.clear()
    fake.fail.add("match")
    sc.work("none", lambda pct, what: None)
    assert not [c for c in fake.calls if c[0] == "sbom"]
    assert {c for c in fake.calls if c[0] == "match"} == {("match", A), ("match", B)}
    assert sc.record(B)["error"] == "database missing"
    # "Scan now": the database, then only the image whose read failed
    fake.calls.clear()
    sc.work("missing", lambda pct, what: None)
    assert [c for c in fake.calls if c[0] == "sbom"] == [("sbom", C)]


def test_a_failed_database_download_is_kept_for_the_card(scan, monkeypatch):
    fake = FakeTrivy()
    fake.install(monkeypatch)

    def no_net(java):
        raise tv.TrivyError("could not reach mirror.gcr.io")

    monkeypatch.setattr(tv, "update_db", no_net)
    with pytest.raises(tv.TrivyError):
        sc.work("none", lambda pct, what: None)
    cfg = sc.config()
    assert cfg["last_error"] == "could not reach mirror.gcr.io" and cfg["db_tried_at"] > 0
    assert cfg["db_updated_at"] == 0


def test_the_apps_list_gets_a_badge_only_where_there_is_something_to_do(scan, monkeypatch):
    rows = [{"name": "web", "image": "web:latest"}, {"name": "db", "image": "db:latest"}]
    assert sc.annotate(rows) is rows  # off: untouched
    sc._store(on=True)
    monkeypatch.setattr(sc, "apps_by_image", lambda force=False: apps_of((A, "web"), (B, "db")))
    sc._write(A, image="web:latest", sbom_at=1.0, **sc.parse_report(REPORT))
    sc._write(B, image="db:latest", sbom_at=1.0, **sc.parse_report({"Results": []}))
    out = sc.annotate(rows)
    assert out[0]["weakness"] == {"serious": 2, "kev": False, "look": "red"}
    assert "weakness" not in out[1] and "weakness" not in rows[0]  # the shared list is not changed
    st = sc.status()
    assert [r["name"] for r in st["apps"]] == ["web", "db"] and st["apps"][0]["counts"]["CRITICAL"] == 2
    assert sc.serious_apps() == ["web"]
    d = sc.details(A)
    assert d["findings"][0]["id"] == "CVE-2026-0004" and d["findings"][0]["kev"] is False
    for wrong in (C, "../../etc/passwd"):
        with pytest.raises(KeyError):
            sc.details(wrong)

    def broken():
        raise OSError("disk")

    monkeypatch.setattr(sc, "badges", broken)
    assert sc.annotate(rows) is rows


def test_the_advisor_names_the_apps(scan, monkeypatch):
    from backend.services import security_advisor

    checks, issues = [], []
    security_advisor._check_app_scan(checks, issues)
    assert checks == []  # off: no line
    sc._store(on=True)
    monkeypatch.setattr(sc, "serious_apps", lambda: ["web", "wiki"])
    security_advisor._check_app_scan(checks, issues)
    assert checks[0]["id"] == "app_scan" and checks[0]["passed"] is False and checks[0]["params"]["count"] == 2
    assert issues[0]["id"] == "sec-issue-app-scan" and "web, wiki" in issues[0]["description"]
    monkeypatch.setattr(sc, "serious_apps", lambda: [])
    security_advisor._check_app_scan(checks, issues)
    assert checks[1]["passed"] is True and len(issues) == 1


def test_the_scheduler_minute_asks_the_scan(monkeypatch):
    from backend.services import scheduler

    seen = []
    monkeypatch.setattr(sc, "tick", lambda now: seen.append(now))
    scheduler._maybe_scan_apps(5.0)

    def boom(now):
        raise OSError("disk")

    monkeypatch.setattr(sc, "tick", boom)
    scheduler._maybe_scan_apps(6.0)  # logged, not raised
    assert seen == [5.0]


# --- the runner -----------------------------------------------------------------------------------


def test_without_a_recorded_digest_trivy_never_runs(monkeypatch):
    # the Docker proxy reads the recorded digest, so the scanner and the proxy agree on it
    monkeypatch.setattr(dp, "trivy_ref", lambda **_kw: dp.TRIVY_IMAGE)
    assert tv.pinned_ok() is False
    with pytest.raises(tv.TrivyError):
        tv.spec(["image"], [], False)
    monkeypatch.setattr(dp, "trivy_ref", lambda **_kw: PINNED)
    assert tv.pinned_ok() and tv.image_ref() == PINNED


def test_each_run_is_locked_down(monkeypatch):
    monkeypatch.setattr(tv, "image_ref", lambda: PINNED)
    s = tv.spec(["sbom", "/in/x.cdx.json"], ["/data/trivy/cache:/cache"], network=False)
    hc = s["HostConfig"]
    assert s["Image"] == PINNED and s["User"] == f"{os.getuid()}:{os.getgid()}"
    assert hc["NetworkMode"] == "none" and hc["ReadonlyRootfs"] is True and hc["CapDrop"] == ["ALL"]
    assert hc["SecurityOpt"] == ["no-new-privileges:true"] and hc["Memory"] == tv.MEMORY
    assert not any("docker.sock" in b for b in hc["Binds"])
    assert "TRIVY_SKIP_VERSION_CHECK=true" in s["Env"] and "TRIVY_DISABLE_TELEMETRY=true" in s["Env"]
    assert tv.spec([], [], network=True)["HostConfig"]["NetworkMode"] == "bridge"
    # how the proxy judges it, with its binds in Kiboto's data folder: tests/test_app_scan_gate.py


def fake_docker(monkeypatch, wait_code=0, logs=b"", image_status=200):
    calls = []

    def request(method, path, body=None, timeout=15.0, headers=None):
        calls.append((method, path.split("?")[0]))
        if path.startswith("/containers/create"):
            return 201, {"Id": "f" * 64}
        if path.endswith("/start"):
            return 204, {}
        if path.endswith("/wait"):
            return 200, {"StatusCode": wait_code}
        if path.startswith("/images/"):
            return image_status, {"Size": 10}
        return 204, {}

    def raw(method, path, body=None, timeout=15.0, headers=None):
        calls.append((method, path.split("?")[0]))
        return 200, logs

    monkeypatch.setattr(tv.docker_client, "request", request)
    monkeypatch.setattr(tv.docker_client, "raw_request", raw)
    monkeypatch.setattr(tv, "image_ref", lambda: PINNED)
    return calls


def test_a_run_is_removed_afterwards_and_says_why_it_failed(monkeypatch):
    calls = fake_docker(monkeypatch)
    tv.run(["image", "--download-db-only"], [], network=True)
    assert calls[-1] == ("DELETE", "/containers/" + "f" * 64)
    lines = [b"2026-12-03 INFO starting\n", b"FATAL no space\n"]
    logs = b"".join(b"\x02\x00\x00\x00" + len(ln).to_bytes(4, "big") + ln for ln in lines)
    calls = fake_docker(monkeypatch, wait_code=1, logs=logs)
    with pytest.raises(tv.TrivyError) as err:
        tv.run(["sbom", "x"], [])
    assert str(err.value) == "FATAL no space" and calls[-1][0] == "DELETE"
    assert tv.unframe(b"plain text") == b"plain text"  # a log with a terminal has no frames


def test_the_image_is_pulled_only_when_missing_and_its_room_is_checked(monkeypatch, tmp_path):
    from backend.services import container_mutator

    monkeypatch.setattr(tv, "DIR", str(tmp_path / "trivy"))
    pulled = []
    monkeypatch.setattr(container_mutator, "pull_container_image", lambda ref, timeout=0: pulled.append(ref))
    fake_docker(monkeypatch)
    assert tv.ensure_image() == PINNED and pulled == []
    fake_docker(monkeypatch, image_status=404)
    assert tv.ensure_image() == PINNED and pulled == [PINNED]
    with pytest.raises(tv.TrivyError, match="no longer there"):
        tv._room_for(A)
    (tmp_path / "trivy" / "work").mkdir(parents=True)
    fake_docker(monkeypatch)
    tv._room_for(A)  # 10 bytes fit
    monkeypatch.setattr(tv, "SPARE", 1 << 62)
    with pytest.raises(tv.TrivyError, match="Not enough room"):
        tv._room_for(A)


def test_the_database_age_comes_from_trivys_metadata(monkeypatch, tmp_path):
    monkeypatch.setattr(tv, "DIR", str(tmp_path / "trivy"))
    assert tv.db_built_at() == 0.0
    meta = tmp_path / "trivy" / "cache" / "db"
    meta.mkdir(parents=True)
    (meta / "metadata.json").write_text('{"Version": 2, "UpdatedAt": "2026-12-03T06:12:44.123456789Z"}')
    assert tv.db_built_at() == pytest.approx(1796278364.123456, abs=1)
    (meta / "metadata.json").write_text('{"UpdatedAt": "2026-12-03T06:12:44Z"}')
    assert tv.db_built_at() == pytest.approx(1796278364, abs=1)
    (meta / "metadata.json").write_text('{"UpdatedAt": "yesterday"}')
    assert tv.db_built_at() == 0.0


def test_the_database_update_is_the_only_run_with_network(monkeypatch, tmp_path):
    monkeypatch.setattr(tv, "DIR", str(tmp_path / "trivy"))
    monkeypatch.setattr(tv, "host_dir", lambda: "/host/data/trivy")
    runs = []

    def run(args, binds, network=False, timeout=0, env=()):
        runs.append((args, binds, network))

    monkeypatch.setattr(tv, "run", run)
    monkeypatch.setattr(tv, "clear_leftovers", lambda: None)
    monkeypatch.setattr(tv, "_room_for_db", lambda name: None)
    tv.update_db(java=False)
    assert len(runs) == 1 and runs[0][2] is True and "--download-db-only" in runs[0][0]
    assert runs[0][0].count("--db-repository") == 2
    tv.update_db(java=True)
    assert "--download-java-db-only" in runs[-1][0] and runs[-1][2] is True

    class Conn:
        status = 200

        def __init__(self, sock, timeout=0):
            pass

        def request(self, method, path):
            runs.append((method, path))

        def getresponse(self):
            return type("R", (), {"status": Conn.status, "read": io.BytesIO(b"tar-bytes").read})()

        def close(self):
            pass

    monkeypatch.setattr(tv.docker_client, "UnixHTTPConnection", Conn)
    monkeypatch.setattr(tv, "_room_for", lambda image_id: None)
    path = tv.make_sbom(A)
    sbom_run = runs[-1]
    assert ("GET", f"/images/{A}/get") in runs
    assert sbom_run[2] is False and "--offline-scan" in sbom_run[0] and "cyclonedx" in sbom_run[0]
    assert path.endswith("a" * 64 + ".cdx.json")
    assert not list((tmp_path / "trivy" / "work").iterdir())  # the exported image is gone again
    (tmp_path / "trivy" / "work" / f"{'a' * 64}.vuln.json").write_text('{"Results": []}')
    assert tv.match(A) == {"Results": []} and runs[-1][2] is False
    assert not list((tmp_path / "trivy" / "work").iterdir())
    with pytest.raises(tv.TrivyError, match="no report"):
        tv.match(A)
    Conn.status = 404
    with pytest.raises(tv.TrivyError, match="did not hand over"):
        tv.make_sbom(A)
    assert not list((tmp_path / "trivy" / "work").iterdir())


def on_disk(body):
    """The folders a run's container has on disk: {where it sees them: the host's folder}."""
    return {b.split(":")[1]: b.split(":")[0] for b in body["HostConfig"]["Binds"]}


def test_the_downloads_temporary_files_go_to_disk_and_never_stay(monkeypatch, tmp_path):
    folder = tmp_path / "trivy"
    monkeypatch.setattr(tv, "DIR", str(folder))
    monkeypatch.setattr(tv, "host_dir", lambda: str(folder))
    monkeypatch.setattr(tv, "image_ref", lambda: PINNED)
    monkeypatch.setattr(tv, "_room_for_db", lambda name: None, raising=False)
    monkeypatch.setattr(tv, "_last_words", lambda cid: "no network")
    made, code = [], [0]

    def request(method, path, body=None, timeout=15.0, headers=None):
        if path.startswith("/containers/create"):
            made.append(body)
            return 201, {"Id": "f" * 64}
        if path.endswith("/wait"):
            (folder / "download" / "trivy-1").mkdir(parents=True, exist_ok=True)  # as a run that broke off leaves it
            (folder / "download" / "trivy-1" / "db.tar.gz").write_bytes(b"half")
            return 200, {"StatusCode": code[0]}
        return (200, []) if path.startswith("/containers/json") else (204, {})

    monkeypatch.setattr(tv.docker_client, "request", request)
    tv.update_db(java=True)
    assert len(made) == 2
    for body in made:
        # the packed database (0.16 GB, 1 GB for Java) is there twice: more than /tmp holds, and /tmp is memory
        tmp = dict(e.split("=", 1) for e in body["Env"]).get("TMPDIR", "/tmp")
        assert on_disk(body).get(tmp) == f"{folder}/download"
        assert tmp not in body["HostConfig"]["Tmpfs"]
    assert not list((folder / "download").iterdir())
    code[0] = 1
    with pytest.raises(tv.TrivyError, match="no network"):
        tv.update_db(java=False)
    assert not list((folder / "download").iterdir())
    # the runs without network keep to the small /tmp
    assert not any(e.startswith("TMPDIR=") for e in tv.spec(["sbom"], [], False)["Env"])


def test_a_run_that_was_cut_off_is_cleared_once_after_the_start(scan, monkeypatch):
    folder = scan / "trivy"
    monkeypatch.setattr(tv, "host_dir", lambda: "/host/data/trivy")
    rows = [
        {"Id": "mine", "Labels": {"app": tv.NAME}, "Mounts": [{"Source": "/host/data/trivy/download"}]},
        {"Id": "other-kiboto", "Labels": {"app": tv.NAME}, "Mounts": [{"Source": "/host/data2/trivy/cache"}]},
        {"Id": "an-app", "Labels": {}, "Mounts": [{"Source": "/host/data/trivy/cache"}]},
    ]
    calls, answer = [], [500]

    def request(method, path, body=None, timeout=15.0, headers=None):
        calls.append((method, path))
        return (answer[0], rows) if method == "GET" else (204, {})

    monkeypatch.setattr(sc.docker_client, "request", request)
    sc.tick(1.0)
    assert not sc._STATE.get("swept")  # the scan was never on: nothing to clear yet
    for name in ("download/trivy-1/db.tar.gz", "work/image.tar", "cache/db/trivy.db", "sbom/x.cdx.json"):
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_bytes(b"x")
    sc.tick(2.0)
    assert (folder / "work" / "image.tar").exists()  # Docker gave no list: a run may still be writing
    answer[0] = 200
    with sc._RUN:
        sc.tick(3.0)
    assert (folder / "work" / "image.tar").exists()  # nor while a run is under way
    sc.tick(4.0)  # also with the scan off
    assert [p for m, p in calls if m == "DELETE"] == ["/containers/mine?force=true"]
    assert not list((folder / "download").iterdir()) and not list((folder / "work").iterdir())
    assert (folder / "cache/db/trivy.db").exists() and (folder / "sbom/x.cdx.json").exists()
    (folder / "work" / "image.tar").write_bytes(b"x")
    sc.tick(5.0)
    assert (folder / "work" / "image.tar").exists()  # once: later files belong to the runs of this Kiboto


def test_a_database_without_room_is_not_downloaded_and_the_card_says_it(scan, monkeypatch):
    monkeypatch.setattr(tv, "ensure_image", lambda: PINNED)
    monkeypatch.setattr(tv, "clear_leftovers", lambda: None)
    monkeypatch.setattr(tv, "run", lambda *a, **k: pytest.fail("nothing is downloaded"))
    free = [int(3.9 * 10**9)]
    monkeypatch.setattr(tv.shutil, "disk_usage", lambda path: type("U", (), {"free": free[0]})())
    with pytest.raises(tv.TrivyError, match="needs 5 GB and 3 GB is free"):
        sc._update_db()
    cfg = sc.config()
    assert cfg["last_error_id"] == "ascan.no_room" and cfg["last_error_params"] == {"need": 5, "free": 3}
    # the database it replaces makes room for the new one
    old = scan / "trivy" / "cache" / "db" / "trivy.db"
    old.parent.mkdir(parents=True)
    with open(old, "wb") as fh:
        fh.truncate(2 * 10**9)
    ran = []
    monkeypatch.setattr(tv, "run", lambda *a, **k: ran.append(a))
    monkeypatch.setattr(tv, "host_dir", lambda: "/host/data/trivy")
    sc._update_db()
    cfg = sc.config()
    assert len(ran) == 1 and cfg["last_error"] == cfg["last_error_id"] == "" and cfg["last_error_params"] == {}


def test_the_proxy_lets_one_image_out_never_several():
    assert dp.endpoint_allowed("GET", f"/images/{A}/get")
    assert dp.endpoint_allowed("GET", "/images/lscr.io/linuxserver/plex:latest/get")
    assert not dp.endpoint_allowed("GET", "/images/get")
    assert not dp.endpoint_allowed("GET", "/containers/abc/export")


def test_the_pin_script_records_trivy_only_with_a_good_signature(monkeypatch):
    root = pathlib.Path(__file__).resolve().parents[1]
    spec = importlib.util.spec_from_file_location("pin_catalog_images", root / "scripts" / "pin_catalog_images.py")
    pin = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(pin)
    assert tv.IMAGE in pin.catalog_images()
    ran = []

    def cosign(cmd, **kw):
        ran.append(cmd)
        return type("Done", (), {"returncode": 1, "stderr": "no matching signatures", "stdout": ""})()

    monkeypatch.setattr(pin.subprocess, "run", cosign)
    pin.check_signature("nginx:latest", "sha256:" + "1" * 64)  # not one of the signed helpers
    assert ran == []
    with pytest.raises(RuntimeError, match="no matching signatures"):
        pin.check_signature(tv.IMAGE, "sha256:" + "1" * 64)
    assert ran[0][-1] == "aquasec/trivy@sha256:" + "1" * 64 and "--certificate-identity-regexp" in ran[0]


# --- the routes -----------------------------------------------------------------------------------


def test_the_routes(scan, client, auth_headers, monkeypatch):
    r = client.get("/api/docker/scan", headers=auth_headers)
    assert r.status_code == 200 and r.json()["on"] is False and r.json()["apps"] == []
    assert client.get(f"/api/docker/scan/{A}", headers=auth_headers).status_code == 404
    assert client.post("/api/docker/scan/now", headers=auth_headers).status_code == 409  # off
    monkeypatch.setattr(tv, "pinned_ok", lambda: False)
    r = client.put("/api/docker/scan/settings", json={"on": True}, headers=auth_headers)
    assert r.status_code == 409 and "Trivy" in r.json()["detail"]
    assert client.put("/api/docker/scan/settings", json={"hour": 25}, headers=auth_headers).status_code == 422
    monkeypatch.setattr(tv, "pinned_ok", lambda: True)
    monkeypatch.setattr(sc, "start", lambda images, owner=None: "job:1234567890")
    r = client.put("/api/docker/scan/settings", json={"on": True, "hour": 2}, headers=auth_headers)
    assert r.status_code == 200 and r.json()["on"] and r.json()["hour"] == 2
    assert client.post("/api/docker/scan/now", headers=auth_headers).json() == {"job_id": "job:1234567890"}
    monkeypatch.setattr(sc, "start", lambda images, owner=None: None)
    assert client.post("/api/docker/scan/now", headers=auth_headers).status_code == 409  # one is running
    sc._write(A, image="web:latest", sbom_at=1.0, **sc.parse_report(REPORT))
    assert client.get(f"/api/docker/scan/{A}", headers=auth_headers).json()["serious"] == 2


@pytest.mark.real_confirmations
def test_turning_on_and_the_java_database_are_confirmed(scan, client, auth_headers, monkeypatch):
    monkeypatch.setattr(tv, "pinned_ok", lambda: True)
    assert client.put("/api/docker/scan/settings", json={"on": True}, headers=auth_headers).status_code == 428
    assert client.put("/api/docker/scan/settings", json={"java": True}, headers=auth_headers).status_code == 428
    assert client.put("/api/docker/scan/settings", json={"hour": 5}, headers=auth_headers).status_code == 200
