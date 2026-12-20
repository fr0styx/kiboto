"""Offline, opt-in application restore test. See README.md in this directory."""

import argparse
import json
import os
import secrets
import signal
import subprocess
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
TEST = "kiboto:test"
CATALOG = json.loads((ROOT / "backend/services/catalog_digests.json").read_text())
GITEA = "gitea/gitea@" + CATALOG["gitea/gitea:latest"]
ENGINES = {
    "postgres": (
        "postgres@sha256:e7642ac3e515e24afb33f63eb6a21f3326e4c0ae6110129f5ef206ee48502c93",
        "/var/lib/postgresql/data",
    ),
    "mariadb": ("mariadb@sha256:a106fece95d9c406df814614fb6c7922df0687a04b38810c794223e12758eca0", "/var/lib/mysql"),
}
LIMITS = [
    "--pull=never",
    "--security-opt=no-new-privileges",
    "--cpus=1",
    "--memory=768m",
    "--pids-limit=200",
    "--no-healthcheck",
]
FLAGS = [
    "-e",
    "TESTING=1",
    "-e",
    "KIBOTO_TEST_MODE=1",
    "-e",
    "HEALTH_SIGNAL=off",
    "-e",
    "PYTHONDONTWRITEBYTECODE=1",
    "-e",
    "DATA_DIR=/tmp/test-data",
    "-e",
    "PYTHONPATH=/src",
    "--cap-drop=ALL",
]
CODE = ["-v", f"{HERE}:/drill:ro"]


def docker(*args, data=None, env=None, check=True, timeout=120):
    # Never print the SQL stream, environment or command output on failure.
    return subprocess.run(
        ["docker", *args],
        input=data,
        env={**os.environ, **(env or {})},
        capture_output=True,
        check=check,
        timeout=timeout,
    )


@contextmanager
def container(image, *opts, env=None, network="none", cmd=()):
    variables = [x for key in env or {} for x in ("-e", key)]
    cid = (
        docker("create", *LIMITS, "--network", network, *opts, *variables, image, *cmd, env=env).stdout.decode().strip()
    )
    try:
        docker("start", cid)
        yield cid
    finally:
        docker("rm", "-fv", cid)


@contextmanager
def workspace(folder):
    # Root inside the test image can preserve the original file ownership during restore.
    opts = [
        *FLAGS,
        *CODE,
        "--cap-add=DAC_OVERRIDE",
        "--cap-add=CHOWN",
        "--cap-add=FOWNER",
        "--cap-add=FSETID",
        "-v",
        f"{ROOT}/backend:/src/backend:ro",
        "-v",
        f"{folder}:/work",
        "--entrypoint=sleep",
    ]
    with container(TEST, *opts, cmd=["infinity"]) as worker:
        try:
            docker("exec", worker, "mkdir", "-p", "/work/apps/gitea/data", "/work/apps/gitea/db")
            docker("exec", worker, "chown", "1000:1000", "/work/apps/gitea/data")
            yield worker
        finally:
            # Let an unprivileged local Docker user remove only this TemporaryDirectory.
            docker("exec", worker, "chown", "-hR", f"{os.getuid()}:{os.getgid()}", "/work")


@contextmanager
def db_volume(folder):
    name = "kiboto-restore-" + secrets.token_hex(16)
    docker(
        "volume",
        "create",
        "--driver=local",
        "--opt=type=none",
        "--opt=o=bind",
        f"--opt=device={folder}/apps/gitea/db",
        name,
    )
    try:
        yield name
    finally:
        docker("volume", "rm", name)


@contextmanager
def database(engine, password, volume=None):
    pg = engine == "postgres"
    image, dest = ENGINES[engine]
    env = (
        {"POSTGRES_PASSWORD": password, "POSTGRES_INITDB_ARGS": "--auth-host=scram-sha-256"}
        if pg
        else {"MARIADB_ROOT_PASSWORD": password}
    )
    if pg and not volume:
        # pg_dumpall creates the original postgres role.
        env["POSTGRES_USER"] = "restorer"
    storage = ["--mount", f"type=volume,src={volume},dst={dest}"] if volume else ["--tmpfs", dest + ":size=384m"]
    with container(image, *storage, env=env) as cid:

        def sql(query, app_password=None, check=True):
            user = "gitea" if app_password else env.get("POSTGRES_USER", "postgres" if pg else "root")
            variable = "PGPASSWORD" if pg else "MYSQL_PWD"
            if pg:
                client = [
                    "psql",
                    "-X",
                    "-h",
                    "127.0.0.1",
                    "-U",
                    user,
                    "-d",
                    "gitea" if app_password else "postgres",
                    "-Atq",
                    "-v",
                    "ON_ERROR_STOP=1",
                ]
            else:
                client = ["mariadb", "--protocol=TCP", "-h127.0.0.1", "-u", user, "-BN"] + (
                    ["gitea"] if app_password else []
                )
            return docker(
                "exec",
                "-i",
                "-e",
                variable,
                cid,
                *client,
                data=query if isinstance(query, bytes) else query.encode(),
                env={variable: app_password or password},
                check=check,
            )

        deadline = time.monotonic() + 60
        while sql("SELECT 1;", check=False).stdout.strip() != b"1":
            if time.monotonic() >= deadline:
                raise RuntimeError(f"{engine} did not start")
            time.sleep(0.5)
        yield cid, sql


def bootstrap(sql, pg, password):
    if pg:
        sql(f"CREATE ROLE gitea LOGIN PASSWORD '{password}'; CREATE DATABASE gitea OWNER gitea;")
    else:
        sql(
            f"CREATE DATABASE gitea CHARACTER SET utf8mb4 COLLATE utf8mb4_bin; CREATE USER 'gitea'@'%' IDENTIFIED BY '{password}'; GRANT ALL PRIVILEGES ON gitea.* TO 'gitea'@'%';"
        )
    return {
        "GITEA__database__DB_TYPE": "postgres" if pg else "mysql",
        "GITEA__database__HOST": "127.0.0.1:" + ("5432" if pg else "3306"),
        "GITEA__database__NAME": "gitea",
        "GITEA__database__USER": "gitea",
        "GITEA__database__PASSWD": password,
        "GITEA__security__INSTALL_LOCK": "true",
        "GITEA__server__ROOT_URL": "http://127.0.0.1:3000/",
        "GITEA__server__DISABLE_SSH": "true",
        "GITEA__server__OFFLINE_MODE": "true",
        "GITEA__actions__ENABLED": "false",
    }


def sign_in(dbid, mode, password):
    # Both clients run in the database's disconnected network namespace.
    return docker(
        "run",
        "-i",
        "--rm",
        *LIMITS,
        "--network",
        "container:" + dbid,
        *FLAGS,
        *CODE,
        "--entrypoint=python3",
        TEST,
        "/drill/web.py",
        mode,
        data=password.encode(),
    ).stdout


def inventory(cid, image, service):
    details = json.loads(docker("inspect", "--format", "{{json .Mounts}}", cid).stdout)
    for mount in details:
        if mount["Destination"] == "/data":
            mount["Source"] = "/work/apps/gitea/data"
    return dict(
        Id=cid,
        Names=["/gitea-" + service],
        Image=image,
        ImageID="",
        State="running" if service == "db" else "exited",
        Mounts=details,
        Labels={
            "com.docker.compose.project": "gitea",
            "com.docker.compose.project.working_dir": "/work/apps/gitea",
            "com.docker.compose.service": service,
        },
    )


def backup(worker, engine, dbid, web, volume):
    image, dest = ENGINES[engine]
    info = json.loads(docker("volume", "inspect", volume).stdout)[0]
    # Translate the host's private temporary directory into its worker mount point.
    info["Options"]["device"] = "/work/apps/gitea/db"
    meta = dict(
        rows=[inventory(dbid, image, "db"), inventory(web, GITEA, "web")],
        volume=info,
        kind="postgres" if engine == "postgres" else "mysql",
    )
    # Run the selected Kiboto dump command in exactly the disposable database.
    # Docker remains on the host. The test worker has no daemon socket.
    with subprocess.Popen(
        ["docker", "exec", "-i", worker, "timeout", "240", "python3", "-u", "/drill/backup.py"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    ) as proc:
        try:
            print(json.dumps(meta), file=proc.stdin, flush=True)
            exported = False
            for line in proc.stdout:
                if not line.startswith("DUMP "):
                    print(line, end="", flush=True)
                    continue
                target, command, folder = json.loads(line[5:])
                assert not exported and target == dbid and folder == dest
                docker("exec", "-e", "D=" + dest, dbid, "sh", "-c", command)
                exported = True
                print("ok", file=proc.stdin, flush=True)
        except BaseException:
            # Do not leave a worker waiting for a response on an interrupted run.
            proc.terminate()
            raise
        finally:
            proc.stdin.close()
        assert proc.wait() == 0 and exported, "Kiboto backup or restore failed"
    return docker("exec", worker, "cat", "/work/recovered/gitea/db/.kiboto-dump.sql").stdout


def run(engine, folder, worker):
    print(f"Checking Gitea with {engine}", flush=True)
    pg = engine == "postgres"
    admin, dbpass, password = [secrets.token_hex(20) for _ in range(3)]
    release = '"release"' if pg else "`release`"
    query = f"SELECT a.id,a.uuid,a.name,r.id,r.tag_name FROM attachment a JOIN {release} r ON a.release_id=r.id WHERE a.name='sample.png';"
    with db_volume(folder) as volume, database(engine, admin, volume) as (dbid, sql):
        config = bootstrap(sql, pg, dbpass)
        with container(GITEA, "-v", f"{folder}/apps/gitea/data:/data", network="container:" + dbid, env=config) as web:
            sign_in(dbid, "ready", "")
            docker(
                "exec",
                "-u",
                "git",
                "-e",
                "TEST_PASS",
                web,
                "sh",
                "-c",
                'gitea admin user create --username phototest --password "$TEST_PASS" --email phototest@example.invalid --must-change-password=false',
                env={"TEST_PASS": password},
            )
            before = json.loads(sign_in(dbid, "create", password))
            row = sql(query, dbpass).stdout
            attachment, uuid, name, release_id, tag = row.decode().strip().split("|" if pg else "\t")
            assert int(attachment) == before["attachment"] and int(release_id) == before["release"]
            assert uuid and name == "sample.png" and tag == "photo-v1"
            docker("stop", "-t", "10", web)
            dump = backup(worker, engine, dbid, web, volume)

    # A clean server, without access to either the source or the copied raw database.
    with database(engine, admin) as (dbid, sql):
        assert sql(query, dbpass, check=False).returncode
        sql(dump + (b"" if pg else b"\nFLUSH PRIVILEGES;\n"))
        assert sql(query, dbpass).stdout == row
        assert sql(query, secrets.token_hex(20), check=False).returncode
        with container(GITEA, "-v", f"{folder}/recovered/gitea/data:/data", network="container:" + dbid):
            after = json.loads(sign_in(dbid, "verify", password))
            assert before == after
    print(f"PASS {engine} login, SQL attachment and private image SHA-256 {before['sha256']}", flush=True)


def local_daemon():
    # The bind mounts must resolve to the temp folder made by this process.
    if os.environ.get("DOCKER_HOST") and not os.environ.get("DOCKER_CONTEXT"):
        endpoint = os.environ["DOCKER_HOST"]
    else:
        endpoint = docker("context", "inspect", "--format", "{{.Endpoints.docker.Host}}").stdout.decode().strip()
    return endpoint.startswith("unix:///")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--engine", choices=ENGINES)
    parser.add_argument("--images", action="store_true", help="List pinned dependency images without starting Docker")
    parser.add_argument("--run", action="store_true", help="Run the disposable Docker integration test")
    args = parser.parse_args(argv)
    engines = [args.engine] if args.engine else list(ENGINES)
    dependencies = [GITEA, *(ENGINES[e][0] for e in engines)]
    if args.images:
        print(*dependencies, sep="\n")
        return
    if not args.run or not __debug__:
        parser.error("Use --run with assertions enabled to start the test")
    if not local_daemon():
        parser.error("A local Docker Engine with a Unix socket is required")
    for image in [TEST, *dependencies]:
        if docker("image", "inspect", image, check=False).returncode:
            parser.error(f"Missing local image {image}. See scripts/restore_drill/README.md")
    for engine in engines:
        with tempfile.TemporaryDirectory(prefix="restore-drill-") as directory:
            folder = Path(directory).resolve()
            with workspace(folder) as worker:
                run(engine, folder, worker)


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    main()
