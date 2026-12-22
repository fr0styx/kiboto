"""The Clipboard panel of a machine's screen (vmclip-1): the machine's desktop settings say whether it
has its clipboard channel and whether a guest agent has that channel open, read from QEMU's chardev
list of the running machine. The text itself never passes through these routes."""

import pytest

from backend.services import vm_clipboard, vm_spice


class Qmp:
    """A running machine's monitor that answers query-chardev and records what it was asked."""

    def __init__(self, chardevs=None):
        self.asked = []
        self.chardevs = chardevs

    def __call__(self, command, arguments=None):
        self.asked.append(command)
        if self.chardevs is None:
            return {"error": "QMP monitor socket not found."}
        return {"return": self.chardevs}


def _dev(label, open_=False):
    return {"label": label, "filename": "qemu-vdagent", "frontend-open": open_}


@pytest.mark.parametrize(
    "chardevs, want",
    [
        ([_dev("serial0"), _dev("vdagent0", True)], {"channel": True, "agent": True}),
        ([_dev("vdagent0", False)], {"channel": True, "agent": False}),
        ([_dev("kbspice0", True)], {"channel": False, "agent": False}),
        ([{"label": "vdagent0"}], {"channel": True, "agent": False}),
        (["junk", _dev("vdagent0", True)], {"channel": True, "agent": True}),
        (None, {"channel": None, "agent": None}),
    ],
)
def test_the_running_channel_is_read_from_the_chardev_list(chardevs, want):
    qmp = Qmp(chardevs)
    assert vm_clipboard.running_channel(qmp) == want
    assert qmp.asked == ["query-chardev"]


def test_an_odd_answer_is_not_known():
    assert vm_clipboard.running_channel(lambda c: "nonsense") == {"channel": None, "agent": None}
    assert vm_clipboard.running_channel(lambda c: {"return": {"x": 1}}) == {"channel": None, "agent": None}


@pytest.fixture
def vm(monkeypatch, tmp_path):
    from backend.services import vm_qemu

    monkeypatch.setattr(vm_spice.config, "DATA_DIR", str(tmp_path))
    box = {"id": "vm1", "name": "Den", "state": "running", "os_family": "linux", "clipboard_channel": True}
    alive = {"vm1": True}
    monkeypatch.setattr(vm_qemu, "_load_vms", lambda: [box])
    monkeypatch.setattr(vm_qemu, "_is_qemu_process_alive", lambda vm_id: alive[vm_id])
    monkeypatch.setattr(vm_qemu, "_get_qemu_vnc_port", lambda vms, vm_id: 5903)
    qmp = Qmp([_dev("vdagent0", True)])
    monkeypatch.setattr(vm_qemu, "_qmp_command", lambda vm_id, c, a=None: qmp(c, a))
    return {"box": box, "qmp": qmp, "alive": alive}


def _clipboard(client, auth_headers):
    r = client.get("/api/vms/vm1/desktop", headers=auth_headers)
    assert r.status_code == 200
    return r.json()["clipboard"]


def test_the_desktop_settings_say_whether_an_agent_has_the_channel_open(client, auth_headers, vm):
    assert _clipboard(client, auth_headers) == {"channel": True, "agent": True}
    vm["qmp"].chardevs = [_dev("vdagent0", False)]
    assert _clipboard(client, auth_headers) == {"channel": True, "agent": False}
    vm["qmp"].chardevs = [_dev("kbspice0", True)]  # turned on since the machine started
    assert _clipboard(client, auth_headers) == {"channel": False, "agent": False}
    vm["qmp"].chardevs = None  # QEMU does not answer: the setting, the agent not known
    assert _clipboard(client, auth_headers) == {"channel": True, "agent": None}


def test_qemu_is_asked_only_for_a_running_machine_with_the_channel_on(client, auth_headers, vm):
    vm["box"]["clipboard_channel"] = False
    assert _clipboard(client, auth_headers) == {"channel": False, "agent": None}
    vm["box"]["clipboard_channel"] = True
    vm["alive"]["vm1"] = False
    assert _clipboard(client, auth_headers) == {"channel": True, "agent": None}
    vm["box"]["state"] = "stopped"
    assert _clipboard(client, auth_headers) == {"channel": True, "agent": None}
    assert "query-chardev" not in vm["qmp"].asked
