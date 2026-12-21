"""vmcopy-1: copy files out of a running machine onto the NAS through its guest tools. Nothing here
reaches a machine: the guest agent is a stand-in that keeps its files in memory and answers find
the way GNU find does with the arguments Kiboto sends."""

import base64
import os
from types import SimpleNamespace

import pytest
from starlette.exceptions import HTTPException

from backend.api import vm_copy_out as api
from backend.auth import AuthenticatedPrincipal
from backend.services import user_spaces, vm_copy_out, vm_guest, vm_qemu
from backend.services.jobs import job_manager

ALL = (*vm_copy_out.FILE_CMDS, *vm_copy_out.EXEC_CMDS, "guest-ping")


def b64(data: bytes) -> str:
    return base64.b64encode(data).decode()


class Guest:
    """The guest agent of one machine: files and folders in memory, file handles, and find."""

    def __init__(self, files=None, dirs=(), enabled=ALL, find=None, extra=b"", windows=False):
        self.files = dict(files or {})
        self.dirs = set(dirs)
        self.enabled = set(enabled)
        self.find = find  # None: answer as GNU find; else a status dict to answer with
        self.extra = extra  # bytes sent beyond what was asked (a broken agent)
        self.windows = windows
        self.handles: dict[int, list] = {}
        self.sent: list[tuple[str, dict | None]] = []
        self.argv: list[list[str]] = []

    def reads(self):
        return [a["count"] for c, a in self.sent if c == "guest-file-read"]

    def listing(self, path):
        def line(kind, size, rel):
            return f"{kind} {size} {rel}".encode() + b"\0"

        if path in self.files:
            return line("f", len(self.files[path]), "")
        if path not in self.dirs:
            return b""
        out = line("d", 4096, "")
        below = sorted(
            [p for p in self.files if p.startswith(path + "/")] + [d for d in self.dirs if d.startswith(path + "/")]
        )
        for p in below:
            rel = p[len(path) + 1 :]
            out += line("d", 4096, rel) if p in self.dirs else line("f", len(self.files[p]), rel)
        return out

    def __call__(self, vm_id, command, timeout=1.0, arguments=None):
        self.sent.append((command, arguments))
        args = arguments or {}
        if command == "guest-info":
            cmds = [{"name": c, "enabled": c in self.enabled} for c in ALL]
            return {"return": {"version": "9.2.0", "supported_commands": cmds}}
        if command not in self.enabled:
            return {"error": {"class": "CommandNotFound", "desc": f"The command {command} has not been found"}}
        if command == "guest-file-open":
            path = args["path"]
            opens = path in self.files or (path in self.dirs and not self.windows)
            if not opens:
                why = "Access is denied." if path in self.dirs else "No such file or directory"
                return {"error": {"class": "GenericError", "desc": f"failed to open file '{path}': {why}"}}
            handle = 1000 + len(self.handles) + len(self.sent)
            self.handles[handle] = [path, 0]
            return {"return": handle}
        if command == "guest-file-read":
            path, pos = self.handles[args["handle"]]
            if path in self.dirs:
                return {"error": {"class": "GenericError", "desc": "failed to read file: Is a directory"}}
            data = self.files[path][pos : pos + args.get("count", 4096)]
            self.handles[args["handle"]][1] = pos + len(data)
            eof = pos + len(data) >= len(self.files[path])
            return {"return": {"count": len(data), "buf-b64": b64(data + self.extra), "eof": eof}}
        if command == "guest-file-seek":
            path, _pos = self.handles[args["handle"]]
            pos = len(self.files.get(path, b"")) if args["whence"] == "end" else 0
            self.handles[args["handle"]][1] = pos
            return {"return": {"position": pos, "eof": False}}
        if command == "guest-file-close":
            self.handles.pop(args["handle"])
            return {"return": {}}
        if command == "guest-exec":
            assert args["path"] == "find" and args["capture-output"] is True
            self.argv.append(list(args["arg"]))
            return {"return": {"pid": 77}}
        if command == "guest-exec-status":
            if self.find is not None:
                return {"return": self.find}
            out = self.listing(self.argv[-1][1])
            if not out:
                err = b"find: '%s': No such file or directory\n" % self.argv[-1][1].encode()
                return {"return": {"exited": True, "exitcode": 1, "err-data": b64(err)}}
            return {"return": {"exited": True, "exitcode": 0, "out-data": b64(out)}}
        return {"error": {"class": "GenericError", "desc": "unknown"}}


@pytest.fixture
def guest(monkeypatch):
    holder = SimpleNamespace(agent=Guest())
    monkeypatch.setattr(vm_guest, "qga_command", lambda *a, **k: holder.agent(*a, **k))
    monkeypatch.setattr(user_spaces, "check_upload", lambda *a, **k: None)
    return holder


def _copy(dest, path, folders=True, system="unix", stopped=lambda: False, size=None):
    job = vm_copy_out.Copy("vm-a", path, str(dest), system, folders, "admin", size)
    seen = []
    return vm_copy_out.copy_out(job, lambda pct, words: seen.append((pct, str(words))), stopped, lambda s: None), seen


def _leftovers(folder):
    return [n for n in os.listdir(folder) if n.startswith(vm_copy_out.STAGE_PREFIX)]


# ---- whether a copy can start ----


def test_off_no_agent_no_file_access_and_ready(guest):
    vm = {"id": "vm-a", "os_family": "linux"}
    assert vm_copy_out.status(vm, False)["reason"] == "off"
    guest.agent = lambda *a, **k: {"error": "guest agent socket not found"}
    assert vm_copy_out.status(vm, True) == {"ready": False, "reason": "no_agent", "system": "unix", "folders": False}
    guest.agent = Guest(enabled=("guest-ping", "guest-exec", "guest-exec-status"))
    assert vm_copy_out.status(vm, True)["reason"] == "no_file_access"
    guest.agent = Guest(enabled=vm_copy_out.FILE_CMDS)
    assert vm_copy_out.status(vm, True) == {"ready": True, "reason": "", "system": "unix", "folders": False}
    guest.agent = Guest()
    assert vm_copy_out.status(vm, True)["folders"] is True
    assert vm_copy_out.status({"id": "vm-w", "os_family": "windows"}, True)["folders"] is False  # files only
    for reason, key in (("off", "vmcp.e_off"), ("no_agent", "vmcp.e_no_agent"), ("no_file_access", "vmcp.e_no_files")):
        with pytest.raises(vm_copy_out.CopyOutRefused) as e:
            vm_copy_out.refuse_unless_ready({"ready": False, "reason": reason})
        assert e.value.text_key == key and e.value.status == 409
    assert "Start the machine and install" in str(vm_copy_out.CopyOutRefused(*vm_copy_out.REFUSALS["off"]))


@pytest.mark.parametrize(
    ("raw", "system", "key"),
    [
        ("", "unix", "vmcp.e_path"),
        ("home/sam/a.txt", "unix", "vmcp.e_path"),  # not a full path: find could take it for an option
        ("-delete", "unix", "vmcp.e_path"),
        ("/home/sam/a\nb", "unix", "vmcp.e_path"),
        ("C:\\Users\\sam\\a.txt", "unix", "vmcp.e_path"),
        ("/home/sam/a.txt", "windows", "vmcp.e_path"),
        ("/", "unix", "vmcp.e_whole"),
        ("//..//", "unix", "vmcp.e_whole"),
        ("C:\\", "windows", "vmcp.e_whole"),
        ("/" + "a" * 5000, "unix", "vmcp.e_path"),
    ],
)
def test_paths_inside_the_machine_are_checked(raw, system, key):
    with pytest.raises(vm_copy_out.CopyOutRefused) as e:
        vm_copy_out.guest_path(raw, system)
    assert e.value.text_key == key and e.value.status == 400


def test_good_paths_are_kept_in_their_own_form():
    assert vm_copy_out.guest_path("  /home/sam/../sam/Documents/  ", "unix") == "/home/sam/Documents"
    assert vm_copy_out.guest_path("//srv/x", "unix") == "/srv/x"
    assert vm_copy_out.guest_path("C:\\Users\\sam\\report.pdf", "windows") == "C:\\Users\\sam\\report.pdf"
    assert vm_copy_out.top_name("C:\\Users\\sam\\report.pdf", "windows") == "report.pdf"
    assert vm_copy_out.top_name("/home/sam/Documents", "unix") == "Documents"


def test_names_from_the_machine_are_cleaned():
    assert vm_copy_out.clean_name("re\x01port\x7f.pdf") == "report.pdf"
    assert vm_copy_out.clean_name("a\\b") == "a_b"
    assert vm_copy_out.clean_name("..") == "" and vm_copy_out.clean_name("\x00") == ""
    assert vm_copy_out.clean_name(".bashrc") == ".bashrc"  # a dot file stays a dot file
    long = vm_copy_out.clean_name("é" * 300)
    assert len(long.encode()) <= 255 and long == "é" * 127


# ---- reading a file in pieces ----


def test_a_file_is_read_in_pieces_never_larger_than_asked_and_lands_whole(guest, tmp_path):
    data = os.urandom(2 * vm_copy_out.CHUNK + 100)
    guest.agent = Guest(files={"/home/sam/report.pdf": data})
    done, seen = _copy(tmp_path, "/home/sam/report.pdf", folders=False)
    assert (tmp_path / "report.pdf").read_bytes() == data and done["files"] == 1 and done["bytes"] == len(data)
    reads = guest.agent.reads()
    assert reads[0] == 1  # the probe that tells a folder from a file
    assert reads[1:] == [vm_copy_out.CHUNK, vm_copy_out.CHUNK, 100]
    assert guest.agent.handles == {}  # every handle closed again
    assert _leftovers(tmp_path) == []
    assert ("guest-exec", None) not in [(c, None) for c, _ in guest.agent.sent]
    assert any("Copying report.pdf (file 1 of 1)" in w for _p, w in seen)


def test_an_agent_that_sends_more_than_asked_stops_the_copy_and_leaves_nothing(guest, tmp_path):
    guest.agent = Guest(files={"/x/a.bin": b"abcdef"}, extra=b"!")
    with pytest.raises(vm_copy_out.CopyOutRefused) as e:
        _copy(tmp_path, "/x/a.bin", folders=False, size=6)
    assert e.value.text_key == "vmcp.e_read" and "more than was asked" in str(e.value)
    assert os.listdir(tmp_path) == [] and guest.agent.handles == {}


def test_bad_data_and_a_file_that_shrank(guest, tmp_path):
    agent = Guest(files={"/x/a.bin": b"abcdef"})
    guest.agent = lambda vm, cmd, t=1.0, a=None: (
        {"return": {"count": 1, "buf-b64": "%%%", "eof": False}} if cmd == "guest-file-read" else agent(vm, cmd, t, a)
    )
    with pytest.raises(vm_copy_out.CopyOutRefused) as e:
        _copy(tmp_path, "/x/a.bin", folders=False, size=6)
    assert "could not be read" in str(e.value)
    guest.agent = Guest(files={"/x/a.bin": b"abc"})  # it said 6 bytes, then had 3
    done, _seen = _copy(tmp_path, "/x/a.bin", folders=False, size=6)
    assert (tmp_path / "a.bin").read_bytes() == b"abc" and done["bytes"] == 3


def test_a_path_that_isnt_there_or_cant_be_read(guest, tmp_path):
    guest.agent = Guest(files={}, dirs={"/home/sam"})
    with pytest.raises(vm_copy_out.CopyOutRefused) as e:
        _copy(tmp_path, "/home/sam/none.txt", folders=False)
    assert e.value.text_key == "vmcp.e_open" and e.value.status == 404
    assert e.value.params["path"] == "/home/sam/none.txt" and "No such file" in e.value.params["error"]
    with pytest.raises(vm_copy_out.CopyOutRefused) as e:  # Linux opens a folder; reading it says why
        _copy(tmp_path, "/home/sam", folders=False)
    assert e.value.text_key == "vmcp.e_folder"
    seek_fails = Guest(files={"/a": b"x"})
    guest.agent = lambda vm, cmd, t=1.0, a=None: (
        {"return": {"position": -1}} if cmd == "guest-file-seek" else seek_fails(vm, cmd, t, a)
    )
    with pytest.raises(vm_copy_out.CopyOutRefused) as e:
        vm_copy_out.size_of_file("vm-a", "/a")
    assert e.value.text_key == "vmcp.e_read" and e.value.status == 502


# ---- folders ----


def test_a_folder_comes_with_everything_in_it_through_one_find(guest, tmp_path):
    guest.agent = Guest(
        files={"/home/sam/Docs/a.txt": b"A", "/home/sam/Docs/sub/b.txt": b"BB", "/home/sam/Docs/.hidden": b"h"},
        dirs={"/home/sam/Docs", "/home/sam/Docs/sub", "/home/sam/Docs/empty"},
    )
    done, _seen = _copy(tmp_path, "/home/sam/Docs")
    assert done["files"] == 3 and done["landed"] == str(tmp_path / "Docs")
    assert (tmp_path / "Docs" / "sub" / "b.txt").read_bytes() == b"BB"
    assert (tmp_path / "Docs" / ".hidden").read_bytes() == b"h" and (tmp_path / "Docs" / "empty").is_dir()
    (argv,) = guest.agent.argv
    assert argv == ["-H", "/home/sam/Docs", "-xdev", "-maxdepth", "32", "-printf", "%y %s %P\\0"]
    assert [c for c, _ in guest.agent.sent if c == "guest-exec"] == ["guest-exec"]  # one listing only
    again, _seen = _copy(tmp_path, "/home/sam/Docs")  # the name is taken: a free one
    assert again["landed"] == str(tmp_path / "Docs (2)") and _leftovers(tmp_path) == []
    single, _seen = _copy(tmp_path, "/home/sam/Docs/a.txt")  # a file, listed by find
    assert single["landed"] == str(tmp_path / "a.txt") and (tmp_path / "a.txt").read_bytes() == b"A"


def test_listed_names_that_would_lead_out_of_the_folder_are_left_out():
    def rec(kind, size, rel):
        return kind + b" " + size + b" " + rel + b"\0"

    raw = b"".join(
        [
            rec(b"d", b"4096", b""),
            rec(b"f", b"1", b"ok.txt"),
            rec(b"f", b"1", b"../evil.txt"),
            rec(b"f", b"1", b"a/../../evil.txt"),
            rec(b"f", b"1", b"/etc/passwd"),
            rec(b"f", b"1", b"two//slashes"),
            rec(b"f", b"1", b"bad\xffname"),
            rec(b"l", b"9", b"link"),
            rec(b"p", b"0", b"pipe"),
            rec(b"f", b"x", b"nosize"),
            b"garbage\0",
            rec(b"d", b"4096", b"\x01"),  # a folder whose name cleans to nothing
            rec(b"f", b"1", b"\x01/inside.txt"),  # so what is in it goes too
            rec(b"d", b"4096", b"keep"),
            rec(b"f", b"2", b"keep/b\x02.txt"),
        ]
    )
    entries, left_out = vm_copy_out.parse_listing(raw, "/srv")
    assert [(e.rel, e.guest, e.size) for e in entries if not e.is_dir] == [
        ("ok.txt", "/srv/ok.txt", 1),
        ("keep/b.txt", "/srv/keep/b\x02.txt", 2),
    ]
    assert [e.rel for e in entries if e.is_dir] == ["", "keep"] and left_out == 11


def test_two_names_that_clean_to_one_keep_the_first():
    raw = b"d 4096 \0f 1 a\x01b\0f 2 ab\0"
    entries, left_out = vm_copy_out.parse_listing(raw, "/srv")
    assert [(e.rel, e.guest) for e in entries[1:]] == [("ab", "/srv/a\x01b")] and left_out == 1


def test_a_listing_whose_top_is_not_a_file_or_folder_is_refused():
    for raw in (b"l 9 \0", b"junk\0", b"", b"f 1 notempty\0"):
        with pytest.raises(vm_copy_out.CopyOutRefused) as e:
            vm_copy_out.parse_listing(raw, "/srv/x")
        assert e.value.text_key == "vmcp.e_not_file"
    entries, left_out = vm_copy_out.parse_listing(b"f 5 \0f 1 stray\0", "/srv/x")  # a file has nothing below it
    assert [(e.rel, e.size) for e in entries] == [("", 5)] and left_out == 1


def test_a_name_that_still_leads_out_is_refused_on_the_nas_side(tmp_path):
    stage = tmp_path / "stage"
    stage.mkdir()
    assert vm_copy_out._inside(str(stage), "Docs/a.txt") == str(stage / "Docs" / "a.txt")
    with pytest.raises(vm_copy_out.CopyOutRefused) as e:
        vm_copy_out._inside(str(stage), "../../etc/x")
    assert e.value.text_key == "vmcp.e_bad_name"


def test_find_that_cant_list_falls_back_to_one_file(guest, tmp_path):
    busybox = {"exited": True, "exitcode": 1, "err-data": b64(b"find: unrecognized: -printf\n")}
    guest.agent = Guest(files={"/a.txt": b"one"}, find=busybox)
    done, _seen = _copy(tmp_path, "/a.txt")
    assert done["files"] == 1 and (tmp_path / "a.txt").read_bytes() == b"one"
    no_exec = Guest(files={"/b.txt": b"two"}, enabled=vm_copy_out.FILE_CMDS)  # guest-exec refused by the agent
    guest.agent = no_exec
    assert _copy(tmp_path, "/b.txt")[0]["files"] == 1
    guest.agent = Guest(files={"/c.txt": b"3"}, find={"exited": True, "exitcode": 0, "out-data": "%%"})
    assert _copy(tmp_path, "/c.txt")[0]["files"] == 1  # unreadable output: nothing listed
    guest.agent = lambda vm, cmd, t=1.0, a=None: {"return": {}} if cmd == "guest-exec" else Guest()(vm, cmd, t, a)
    with pytest.raises(vm_copy_out.CopyOutRefused):
        _copy(tmp_path, "/d.txt")  # no process started: one file, which isn't there either


def test_a_folder_that_isnt_there_says_so(guest, tmp_path):
    guest.agent = Guest(files={})
    with pytest.raises(vm_copy_out.CopyOutRefused) as e:
        _copy(tmp_path, "/home/none")
    assert e.value.text_key == "vmcp.e_missing" and e.value.status == 404


def test_a_slow_listing_stops(guest, tmp_path, monkeypatch):
    guest.agent = Guest(find={"exited": False})
    monkeypatch.setattr(vm_copy_out, "LIST_WAIT_S", -1.0)
    with pytest.raises(vm_copy_out.CopyOutRefused) as e:
        _copy(tmp_path, "/srv")
    assert e.value.text_key == "vmcp.e_slow"
    waits = []
    agent = Guest(dirs={"/srv"})
    answers = iter([{"return": {"exited": False}}])
    guest.agent = lambda vm, cmd, t=1.0, a=None: (
        next(answers, None) or agent(vm, cmd, t, a) if cmd == "guest-exec-status" else agent(vm, cmd, t, a)
    )
    monkeypatch.setattr(vm_copy_out, "LIST_WAIT_S", 60.0)
    job = vm_copy_out.Copy("vm-a", "/srv", str(tmp_path), "unix", True, "admin")
    vm_copy_out.copy_out(job, lambda *a: None, lambda: False, waits.append)
    assert waits == [0.2] and (tmp_path / "srv").is_dir()


# ---- limits ----


def test_size_and_count_limits(guest, tmp_path, monkeypatch):
    monkeypatch.setattr(vm_copy_out, "MAX_BYTES", 10)
    guest.agent = Guest(files={"/big.bin": b"x" * 11, "/d/a": b"x" * 6, "/d/b": b"x" * 6}, dirs={"/d"})
    for path in ("/big.bin", "/d"):
        with pytest.raises(vm_copy_out.CopyOutRefused) as e:
            _copy(tmp_path, path)
        assert e.value.text_key == "vmcp.e_too_big" and e.value.status == 413
    assert os.listdir(tmp_path) == [] and guest.agent.reads() == []  # refused before a byte was read
    monkeypatch.setattr(vm_copy_out, "MAX_BYTES", 100)
    monkeypatch.setattr(vm_copy_out, "MAX_FILES", 1)
    with pytest.raises(vm_copy_out.CopyOutRefused) as e:
        _copy(tmp_path, "/d")
    assert e.value.text_key == "vmcp.e_too_many"
    guest.agent = Guest(find={"exited": True, "exitcode": 0, "out-data": b64(b"d 1 \0"), "out-truncated": True})
    with pytest.raises(vm_copy_out.CopyOutRefused) as e:
        _copy(tmp_path, "/d")
    assert e.value.text_key == "vmcp.e_too_many"


def test_room_on_the_pool_and_the_persons_space(guest, tmp_path, monkeypatch):
    monkeypatch.setattr(vm_copy_out, "CHUNK", 48 * 1024)  # many reads without a 70 MB test file
    guest.agent = Guest(files={"/a.bin": b"x" * (70 * vm_copy_out.CHUNK)})
    free = {"n": 10 * 1024**3}
    monkeypatch.setattr(vm_copy_out.shutil, "disk_usage", lambda p: SimpleNamespace(free=free["n"]))
    reads = {"n": 0}
    real = guest.agent

    def shrinking(vm, cmd, t=1.0, a=None):
        if cmd == "guest-file-read" and a and a["count"] > 1:
            reads["n"] += 1
            if reads["n"] == 60:
                free["n"] = vm_copy_out.ROOM_KEPT - 1  # the pool filled up meanwhile
        return real(vm, cmd, t, a)

    guest.agent = shrinking
    with pytest.raises(vm_copy_out.CopyOutRefused) as e:
        _copy(tmp_path, "/a.bin", folders=False)
    assert e.value.text_key == "vmcp.e_room" and e.value.status == 507 and os.listdir(tmp_path) == []
    with pytest.raises(vm_copy_out.CopyOutRefused) as e:  # too little room before it starts
        _copy(tmp_path, "/a.bin", folders=False)
    assert e.value.text_key == "vmcp.e_room" and reads["n"] == 64

    free["n"] = 10 * 1024**3
    held = []

    def over(owner, folder, incoming, key=""):
        held.append((owner, incoming, key))
        raise user_spaces.QuotaExceeded(0, 100, incoming)

    monkeypatch.setattr(user_spaces, "check_upload", over)
    released = []
    monkeypatch.setattr(user_spaces, "release_upload", lambda owner, key: released.append(key))
    with pytest.raises(vm_copy_out.CopyOutRefused) as e:
        _copy(tmp_path, "/a.bin", folders=False)
    assert e.value.text_key == "vmcp.e_quota" and held[0][:2] == ("admin", 70 * vm_copy_out.CHUNK)
    assert released == []  # nothing was held
    monkeypatch.setattr(user_spaces, "check_upload", lambda owner, folder, incoming, key="": held.append(key))
    _copy(tmp_path, "/a.bin", folders=False)
    assert released == [held[-1]] and held[-1].startswith("vm-copy-")  # held while it copied, then let go


def test_a_cancelled_copy_leaves_nothing_behind(guest, tmp_path):
    guest.agent = Guest(files={"/d/a": b"a" * 10, "/d/b": b"b" * 10}, dirs={"/d"})
    asked = {"n": 0}

    def stopped():
        asked["n"] += 1
        return asked["n"] > 3

    with pytest.raises(vm_copy_out._Cancelled):
        _copy(tmp_path, "/d", stopped=stopped)
    assert os.listdir(tmp_path) == [] and guest.agent.handles == {}
    with pytest.raises(vm_copy_out._Cancelled):
        _copy(tmp_path, "/d", stopped=lambda: True)


# ---- the job and the routes ----


@pytest.fixture
def machines(monkeypatch, guest):
    vms = [
        {"id": "vm-a", "name": "Den", "os_family": "linux", "state": "running"},
        {"id": "vm-w", "name": "Office PC", "os_family": "windows", "state": "running"},
        {"id": "vm-off", "name": "Old", "os_family": "linux", "state": "stopped"},
    ]
    monkeypatch.setattr(vm_qemu, "load_vms", lambda: [dict(v) for v in vms])
    monkeypatch.setattr(vm_qemu, "is_qemu_process_alive", lambda vm_id: vm_id != "vm-off")
    return vms


ADMIN = AuthenticatedPrincipal(username="admin", role_id="admin", scopes=["*"])


def _job(job_id):
    return job_manager.finished(job_id)


def test_the_copy_is_a_job_with_its_progress_and_end(machines, guest, paths):
    dest = os.path.join(paths["pool"], "vmcopy-in")
    os.makedirs(dest, exist_ok=True)
    data = os.urandom(vm_copy_out.CHUNK + 5)
    guest.agent = Guest(files={"/home/sam/photo.jpg": data})
    reply = api.copy_out_start("vm-a", api.CopyOutRequest(path="/home/sam/photo.jpg", destination_dir=dest), ADMIN)
    job = _job(reply.job_id)
    assert job["status"] == "done" and job["kind"] == "vm_copy_out" and job["owner"] == "admin"
    assert job["title_id"] == "jobs.t.vm_copy_out" and job["title_params"] == {"name": "Den", "dest": "vmcopy-in"}
    assert job["detail_id"] == "vmcp.job_done" and job["detail_params"] == {"name": "photo.jpg"}
    with open(os.path.join(dest, "photo.jpg"), "rb") as f:
        assert f.read() == data
    assert reply.name == "photo.jpg" and not vm_copy_out._BUSY


def test_a_failure_and_a_cancel_end_the_job_with_their_words(machines, guest, paths, monkeypatch):
    dest = os.path.join(paths["pool"], "vmcopy-fail")
    os.makedirs(dest, exist_ok=True)
    guest.agent = Guest(files={"/a.txt": b"abc"})
    req = api.CopyOutRequest(path="/a.txt", destination_dir=dest)
    monkeypatch.setattr(vm_copy_out.shutil, "disk_usage", lambda p: SimpleNamespace(free=0))
    job = _job(api.copy_out_start("vm-a", req, ADMIN).job_id)
    assert job["status"] == "error" and job["error_id"] == "vmcp.e_room" and "free space" in job["error"]
    monkeypatch.setattr(vm_copy_out.shutil, "disk_usage", lambda p: SimpleNamespace(free=10 * 1024**3))

    def broken(*a, **k):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(vm_copy_out.owned, "make_dirs", broken)
    job = _job(api.copy_out_start("vm-a", req, ADMIN).job_id)
    assert job["error_id"] == "vmcp.e_disk" and job["error_params"] == {"error": "No space left on device"}
    monkeypatch.undo()


def test_a_cancel_from_jobs_ends_it_as_cancelled(machines, guest, paths, monkeypatch):
    dest = os.path.join(paths["pool"], "vmcopy-cancel")
    os.makedirs(dest, exist_ok=True)
    guest.agent = Guest(files={"/a.txt": b"abc"})
    later = []
    monkeypatch.setattr(vm_copy_out, "_spawn", lambda work, name: later.append(work))
    reply = api.copy_out_start("vm-a", api.CopyOutRequest(path="/a.txt", destination_dir=dest), ADMIN)
    with pytest.raises(HTTPException) as e:  # one copy per machine at a time
        api.copy_out_start("vm-a", api.CopyOutRequest(path="/a.txt", destination_dir=dest), ADMIN)
    assert e.value.status_code == 409 and e.value.error == "vm_copy_busy"  # type: ignore[attr-defined]
    assert job_manager.cancel(reply.job_id, everyone=True)
    later[0]()
    assert _job(reply.job_id)["status"] == "cancelled" and os.listdir(dest) == []
    assert not vm_copy_out._BUSY


def test_off_or_without_guest_tools_the_route_says_what_to_do(machines, guest, paths):
    dest = os.path.join(paths["pool"], "vmcopy-x")
    os.makedirs(dest, exist_ok=True)
    req = api.CopyOutRequest(path="/a.txt", destination_dir=dest)
    with pytest.raises(HTTPException) as e:
        api.copy_out_start("vm-off", req, ADMIN)
    assert e.value.status_code == 409 and e.value.error == "vm_copy_off"  # type: ignore[attr-defined]
    assert e.value.body_extra["text_key"] == "vmcp.e_off"  # type: ignore[attr-defined]
    guest.agent = lambda *a, **k: {"error": "guest agent socket not found"}
    with pytest.raises(HTTPException) as e:
        api.copy_out_start("vm-a", req, ADMIN)
    assert e.value.error == "vm_copy_no_agent"  # type: ignore[attr-defined]
    assert api.copy_out_status("vm-a").model_dump() == {
        "ready": False,
        "reason": "no_agent",
        "system": "unix",
        "folders": False,
        "max_bytes": vm_copy_out.MAX_BYTES,
    }
    assert api.copy_out_status("vm-off").reason == "off"
    with pytest.raises(HTTPException) as e:
        api.copy_out_status("vm-none")
    assert e.value.status_code == 404
    guest.agent = Guest(files={}, dirs={"/home"})
    with pytest.raises(HTTPException) as e:
        api.copy_out_start("vm-a", api.CopyOutRequest(path="/nope", destination_dir=dest), ADMIN)
    assert e.value.status_code == 404 and e.value.error == "vm_copy_open"  # type: ignore[attr-defined]
    assert not vm_copy_out._BUSY  # a refused start holds nothing


def test_windows_copies_single_files_through_the_file_commands_only(machines, guest, paths):
    dest = os.path.join(paths["pool"], "vmcopy-w")
    os.makedirs(dest, exist_ok=True)
    guest.agent = Guest(files={"C:\\Users\\sam\\notes.txt": b"hi"}, dirs={"C:\\Users\\sam"}, windows=True)
    assert api.copy_out_status("vm-w").model_dump()["folders"] is False
    req = api.CopyOutRequest(path="C:\\Users\\sam\\notes.txt", destination_dir=dest)
    assert _job(api.copy_out_start("vm-w", req, ADMIN).job_id)["status"] == "done"
    with open(os.path.join(dest, "notes.txt"), "rb") as f:
        assert f.read() == b"hi"
    assert not any(c.startswith("guest-exec") for c, _ in guest.agent.sent)
    with pytest.raises(HTTPException) as e:  # a folder does not open on Windows
        api.copy_out_start("vm-w", api.CopyOutRequest(path="C:\\Users\\sam", destination_dir=dest), ADMIN)
    assert e.value.error == "vm_copy_open"  # type: ignore[attr-defined]


def test_a_single_file_over_the_limit_is_refused_before_the_job(machines, guest, paths, monkeypatch):
    dest = os.path.join(paths["pool"], "vmcopy-big")
    os.makedirs(dest, exist_ok=True)
    monkeypatch.setattr(vm_copy_out, "MAX_BYTES", 2)
    guest.agent = Guest(files={"/big": b"xyz"}, enabled=vm_copy_out.FILE_CMDS)
    with pytest.raises(HTTPException) as e:
        api.copy_out_start("vm-a", api.CopyOutRequest(path="/big", destination_dir=dest), ADMIN)
    assert e.value.status_code == 413 and e.value.error == "vm_copy_too_big"  # type: ignore[attr-defined]
    assert not vm_copy_out._BUSY


def test_the_nas_folder_is_checked_as_files_checks_an_upload(machines, guest, paths, monkeypatch):
    dest = os.path.join(paths["pool"], "vmcopy-perm")
    os.makedirs(dest, exist_ok=True)
    req = api.CopyOutRequest(path="/a.txt", destination_dir=dest)
    reader = AuthenticatedPrincipal(username="sam", role_id="share_user", scopes=["vms:manage", "shares:read"])
    with pytest.raises(HTTPException) as e:
        api.copy_out_start("vm-a", req, reader)
    assert e.value.status_code == 403 and e.value.error == "vm_copy_no_write"  # type: ignore[attr-defined]
    writer = AuthenticatedPrincipal(username="sam", role_id="share_user", scopes=["vms:manage", "shares:user_write"])
    with pytest.raises(HTTPException) as e:  # a folder sam has not been given
        api.copy_out_start("vm-a", req, writer)
    assert e.value.status_code == 403
    with pytest.raises(HTTPException) as e:  # outside the shared folders, through ..
        api.writable_folder(os.path.join(paths["pool"], "..", "..", "etc"), ADMIN)
    assert e.value.status_code == 403
    with pytest.raises(HTTPException) as e:
        api.writable_folder(paths["outside"], ADMIN)
    assert e.value.status_code == 403
    link = os.path.join(paths["pool"], "vmcopy-link")
    if not os.path.lexists(link):
        os.symlink(paths["outside"], link)
    with pytest.raises(HTTPException) as e:  # a link that leads out
        api.writable_folder(link, ADMIN)
    assert e.value.status_code == 403
    a_file = os.path.join(dest, "f.txt")
    with open(a_file, "w") as f:
        f.write("x")
    with pytest.raises(HTTPException) as e:
        api.writable_folder(a_file, ADMIN)
    assert e.value.status_code == 400
    assert api.writable_folder(dest, ADMIN) == os.path.realpath(dest)
