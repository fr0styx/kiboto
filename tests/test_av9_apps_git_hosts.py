"""av9: a Git commit that gives an app more of the machine waits for a person (OS9-APPSVM-5), and no
container takes over a real host name through /etc/hosts (OS9-APPSVM-6)."""

import pytest

from backend import runtime
from backend.services import app_hosts, docker_client, git_stacks

OLD = "services:\n  web:\n    image: nginx:1.26\n    environment: {A: '1'}\n"
SAFE = {"steps": [{"service": "web", "action": "replace", "why": ["its definition changed"]}], "elevated": []}


@pytest.mark.parametrize(
    "new,why",
    [
        ("services:\n  web:\n    image: nginx:1.27\n    environment: {A: '2'}\n    labels: {x: y}\n", ""),
        ("services:\n  web:\n    image: nginx@sha256:abc\n    environment: {A: '1'}\n    command: [run]\n", ""),
        ("version: '3'\nx-common: {a: 1}\nservices:\n  web:\n    image: nginx:1.26\n", ""),
        ("services:\n  web:\n    image: nginx:1.26\n    devices: [/dev/snd]\n", "devices of web"),
        (
            "services:\n  web:\n    image: nginx:1.26\n    devices: [/dev/video0]\n    cap_add: [NET_RAW]\n",
            "cap_add, devices",
        ),
        ("services:\n  web:\n    image: nginx:1.26\n    ports: ['8080:80']\n", "ports of web"),
        ("services:\n  web:\n    image: nginx:1.26\n    user: '0'\n    group_add: ['20']\n", "group_add, user"),
        ("services:\n  web:\n    image: nginx:1.26\n    container_name: pool.ntp.org\n", "container_name of web"),
        ("services:\n  web:\n    image: nginx:1.26\n    extra_hosts: ['a:192.0.2.1']\n", "extra_hosts of web"),
        ("services:\n  web:\n    image: someone/nginx:1.26\n", "the image of web"),
        (
            "services:\n  web:\n    image: nginx:1.26\n  cam:\n    image: x:1\n    devices: [/dev/video0]\n",
            "devices of cam",
        ),
        ("services:\n  web:\n    image: nginx:1.26\n  side:\n    image: redis:7\n", ""),  # a plain new part
        ("services:\n  web:\n    image: nginx:1.26\nnetworks:\n  outside: {external: true}\n", "changes networks"),
        ("services:\n  web:\n    image: nginx:1.26\nconfigs:\n  c: {file: /etc/shadow}\n", "changes configs"),
        ("services: [web]\n", "could not be read"),
    ],
)
def test_more_than_image_settings_labels_health_and_command_waits(new, why):
    got = git_stacks.safe_to_apply(SAFE, OLD, new)
    assert (why in got) if why else got == "", got


def test_the_image_repository_without_its_tag():
    assert git_stacks._repository("nginx:1.27") == "nginx" == git_stacks._repository("nginx@sha256:ab")
    assert git_stacks._repository("registry.example:5000/app:2") == "registry.example:5000/app"
    assert git_stacks._repository("registry.example:5000/app") == "registry.example:5000/app"
    assert git_stacks._repository(None) == ""


def test_the_notice_names_the_difference(monkeypatch):
    from backend.services import notifications

    sent = []
    monkeypatch.setattr(notifications, "send_notification", lambda **kw: sent.append(kw))
    why = git_stacks.safe_to_apply(SAFE, OLD, OLD + "    devices: [/dev/hidraw0]\n")
    git_stacks.tell("shop", "c0ffee1234", "add a key", why)
    assert "because it changes devices of web" in sent[0]["message"]


# ---- /etc/hosts ----


def _box(name, ip="10.213.4.2"):
    return {"Names": [f"/{name}"], "State": "running", "NetworkSettings": {"Networks": {"b": {"IPAddress": ip}}}}


def test_only_plain_host_labels_go_into_the_hosts_file():
    boxes = [
        _box(n) for n in ("0.debian.pool.ntp.org", "deb.debian.org", "web.", "-x", "x-", "localhost", "ok_1", "web")
    ]
    assert app_hosts.addresses(boxes) == {"ok_1": "10.213.4.2", "web": "10.213.4.2"}


def test_names_the_machine_knows_already_are_never_taken_over(monkeypatch):
    monkeypatch.setattr(app_hosts.socket, "gethostname", lambda: "den.example")
    text = (
        "127.0.0.1\tlocalhost\n192.0.2.20 printer scanner  # mine\n"
        f"{app_hosts.BEGIN}\n10.0.0.1\told-app\n{app_hosts.END}\n"
    )
    known = app_hosts.taken(text)
    assert {"localhost", "printer", "scanner", "den", "den.example"} <= known and "old-app" not in known
    assert "mine" not in known  # a comment is not a name
    boxes = [_box("printer"), _box("Den"), _box("old-app"), _box("jellyfin")]
    assert app_hosts.addresses(boxes, known) == {"old-app": "10.213.4.2", "jellyfin": "10.213.4.2"}


def test_a_dotted_container_never_reaches_the_written_file(monkeypatch, tmp_path):
    monkeypatch.setattr(runtime, "managed_host", lambda: True)
    monkeypatch.setattr(app_hosts.socket, "gethostname", lambda: "den")
    monkeypatch.setattr(
        docker_client, "request", lambda *a, **k: (200, [_box("pool.ntp.org"), _box("den"), _box("immich")])
    )
    hosts = tmp_path / "hosts"
    hosts.write_text("127.0.0.1\tlocalhost\n")
    assert app_hosts.sync(str(hosts)) is True
    block = hosts.read_text().split(app_hosts.BEGIN)[1]
    assert "immich" in block and "ntp" not in block and "den" not in block
