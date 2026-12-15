"""Apps whose Compose file follows a Git repository (ADR 0011).

An app follows one branch or tag and one Compose file in a repository (plus, optionally, files or
a folder next to it, such as config/). Kiboto tells when the file changed and applies it only on
a person's Apply, through the same safe apply as the stack editor (compose_apply: images first,
everything back when a part does not start or become healthy). Each app may choose "apply by
itself if healthy": then a change that adds no host-level access, removes no part or volume and
changes no folder is applied without a person, with the app's folders kept first and its health
watched after, as a safe update does; anything else waits for a person.

Off by default: no app follows Git until connected; looking for changes on a timer is off until
switched on per app; the webhook is off until switched on per app and answers the home network
only. The token is sealed (secret_box) and never shown again. The app's .env stays on the NAS.

The files are kept in Kiboto's data folder (git/<app>/), never read from the pool to see whether
something changed: a look that finds nothing new reads and writes nothing on the pool.
"""

from __future__ import annotations

import base64
import difflib
import hmac
import json
import os
import re
import secrets
import shutil
import threading
import time
from collections.abc import Callable
from typing import Any

import yaml

from backend import config
from backend.errors import SaidError
from backend.fsutil import atomic_write_json, read_json
from backend.services import git_source

logger = config.logger

POLL_MINUTES = (15, 1440)
POLL_DEFAULT = 60
POLICIES = ("tell", "apply_safe")
HOOK_GAP_SECS = 30.0
TICK_SECS = 60.0
AUTO_APPLY_WAIT_SECS = 1800.0
_LOCK = threading.RLock()
_APP = re.compile(r"^[a-zA-Z0-9_.-]{1,128}$")


def store_file() -> str:
    return os.path.join(config.DATA_DIR, "git_stacks.json")


def work_dir(app: str) -> str:
    return os.path.join(config.DATA_DIR, "git", "apps", app)


def clone_dir() -> str:
    """Where the short-lived copies are made (each removed once its files are read)."""
    return os.path.join(config.DATA_DIR, "git", "clones")


# ---------------------------------------------------------------- records


def _all() -> dict[str, dict[str, Any]]:
    data = read_json(store_file(), {}) or {}
    apps = data.get("apps") if isinstance(data, dict) else None
    return {k: v for k, v in (apps or {}).items() if isinstance(v, dict)}


def _put(app: str, rec: dict[str, Any] | None) -> None:
    with _LOCK:
        apps = _all()
        if rec is None:
            apps.pop(app, None)
        else:
            apps[app] = rec
        atomic_write_json(store_file(), {"apps": apps})


def record(app: str) -> dict[str, Any] | None:
    return _all().get(app)


def _patch(app: str, **fields: Any) -> None:
    """Changes fields of the app's record as it is now; an app that stopped following meanwhile
    stays stopped (a record read before is never written back)."""
    with _LOCK:
        rec = record(app)
        if rec:
            _put(app, {**rec, **fields})


def following(app: str) -> bool:
    return app in _all()


def _blob_path(app: str, which: str) -> str:
    return os.path.join(work_dir(app), f"{which}.json")


def _save_blob(app: str, which: str, got: dict[str, Any]) -> None:
    os.makedirs(work_dir(app), mode=0o700, exist_ok=True)
    blob = {**got, "also": {k: base64.b64encode(v).decode() for k, v in (got.get("also") or {}).items()}}
    atomic_write_json(_blob_path(app, which), blob)


def _blob(app: str, which: str) -> dict[str, Any] | None:
    blob = read_json(_blob_path(app, which), None)
    if not isinstance(blob, dict):
        return None
    return {**blob, "also": {k: base64.b64decode(v) for k, v in (blob.get("also") or {}).items()}}


def view(app: str) -> dict[str, Any] | None:
    """The record as the page sees it: no token, no webhook secret."""
    rec = record(app)
    if not rec:
        return None
    pending = rec.get("pending") or None
    return {
        "url": rec.get("url", ""),
        "ref": rec.get("ref", ""),
        "path": rec.get("path", ""),
        "also": list(rec.get("also") or []),
        "poll": int(rec.get("poll") or 0),
        "policy": rec.get("policy", "tell"),
        "webhook": bool((rec.get("webhook") or {}).get("on")),
        "has_token": bool(rec.get("auth")),
        "last_commit": rec.get("last_commit", ""),
        "applied_at": float(rec.get("applied_at") or 0),
        "last_check": float(rec.get("last_check") or 0),
        "last_error": rec.get("last_error", ""),
        "pending": {k: pending.get(k) for k in ("commit", "message", "when")} if pending else None,
        "git_here": git_source.available(),
    }


def pending_diff(app: str) -> str:
    """What the waiting commit changes in the file, against the file applied last (read from the
    copies kept here; nothing is fetched). '' when nothing waits."""
    pending = (record(app) or {}).get("pending") or {}
    got = _blob(app, "pending") if pending else None
    if not got or got.get("commit") != pending.get("commit"):
        return ""
    applied = _blob(app, "applied") or {}
    return _diff(str(applied.get("compose") or ""), str(got.get("compose") or ""))


def _auth(rec: dict[str, Any]) -> dict[str, str] | None:
    from backend.secret_box import unseal

    sealed = rec.get("auth") or ""
    return json.loads(unseal(sealed)) if sealed else None


def _sealed_auth(username: str, token: str) -> str:
    from backend.secret_box import seal

    return seal(json.dumps({"username": username.strip(), "token": token.strip()})) if token.strip() else ""


# ---------------------------------------------------------------- checks of the app and of values


def _app_ok(app: str) -> dict[str, Any]:
    """The app's details; SaidError when it is not one Kiboto may apply a file to."""
    from backend.hardware.docker_stats import is_kiboto_itself
    from backend.services import docker_stacks

    if not _APP.match(app or ""):
        raise SaidError("That is not an app name.", "git_app_bad")
    details = docker_stacks.get_stack_details(app)
    if details.get("location_type") == "dockhand":
        raise SaidError("This app's file lives in Dockhand; follow Git there.", "git_app_dockhand")
    if any(is_kiboto_itself(str(c.get("id") or ""), str(c.get("name") or "")) for c in details.get("containers") or []):
        raise SaidError("Kiboto itself cannot follow a repository.", "git_app_kiboto")
    return details


def _poll(value: Any) -> int:
    minutes = int(value or 0)
    if minutes and not POLL_MINUTES[0] <= minutes <= POLL_MINUTES[1]:
        raise SaidError("Look every 15 minutes to every 24 hours, or not at all.", "git_poll_range")
    return minutes


def _policy(value: Any) -> str:
    policy = str(value or "tell")
    if policy not in POLICIES:
        raise SaidError("Tell, or apply by itself when it is healthy.", "git_policy_bad")
    return policy


def _also(values: Any) -> list[str]:
    items = [v for v in (values or []) if str(v).strip()]
    if len(items) > git_source.MAX_ALSO:
        raise SaidError("At most 10 extra files or folders.", "git_also_many")
    return [git_source.clean_path(str(v), "folder") for v in items]


def _plan(app: str, compose: str) -> dict[str, Any]:
    from backend.services import compose_apply, docker_stacks

    try:
        return docker_stacks.preview_stack_apply(app, compose, None)
    except compose_apply.ComposeError as e:
        raise SaidError(f"Kiboto cannot apply this file: {e}", "git_cannot_apply", error=f"{e}") from e


def _diff(old: str, new: str) -> str:
    lines = difflib.unified_diff(old.splitlines(), new.splitlines(), "before", "after", lineterm="", n=2)
    return "\n".join(list(lines)[:400])


# ---------------------------------------------------------------- connect, look, apply, change, stop


def connect(app: str, body: dict[str, Any]) -> dict[str, Any]:
    """Follows a repository: fetched once, shown with its plan; nothing runs until Apply.
    body: url, ref, path, also, username, token, poll, policy, private_ok."""
    details = _app_ok(app)
    url = git_source.check_url(str(body.get("url") or ""), bool(body.get("private_ok")))
    path = git_source.compose_path(str(body.get("path") or "compose.yaml"))
    ref, also = str(body.get("ref") or "").strip(), _also(body.get("also"))
    auth = _sealed_auth(str(body.get("username") or ""), str(body.get("token") or ""))
    rec = {
        "url": url,
        "ref": ref,
        "path": path,
        "also": also,
        "auth": auth,
        "poll": _poll(body.get("poll")),
        "policy": _policy(body.get("policy")),
        "webhook": {"on": False, "token": ""},
        "private_ok": bool(body.get("private_ok")),
        "last_commit": "",
        "last_remote": "",
        "last_check": 0.0,
        "last_error": "",
        "pending": None,
        "told": "",
    }
    remote = git_source.remote_ref(url, ref, _auth(rec), private_ok=rec["private_ok"])
    if not remote:
        raise SaidError(f"The repository has no branch or tag named {ref or 'HEAD'}.", "git_no_ref", ref=ref)
    got = git_source.fetch(url, ref, _auth(rec), path, also, clone_dir(), private_ok=rec["private_ok"])
    plan = _plan(app, got["compose"])
    rec.update(last_remote=remote, last_check=time.time(), pending=_pending(got))
    _put(app, rec)
    _save_blob(app, "pending", got)
    old = str(details.get("compose_yaml") or "")
    return {**_said(app, got, old, plan), "env_example": got.get("env_example")}


def _pending(got: dict[str, Any]) -> dict[str, Any]:
    return {"commit": got["commit"], "message": got["message"], "when": got["when"]}


def _said(app: str, got: dict[str, Any], old: str, plan: dict[str, Any]) -> dict[str, Any]:
    return {
        "git": view(app),
        "changed": True,
        "commit": got["commit"],
        "message": got["message"],
        "compose": got["compose"],
        "diff": _diff(old, got["compose"]),
        "also": sorted(got.get("also") or {}),
        "plan": plan,
    }


def check(app: str, light: bool = False) -> dict[str, Any]:
    """Looks whether the branch or tag moved. Nothing new: only the record changes (no pool, no
    download). New: the files are fetched and shown with the difference and the plan. `light`
    (the look on a timer): a commit seen before and still waiting comes back without its plan,
    which reads the app's folder."""
    with _LOCK:
        rec = record(app)
        if not rec:
            raise SaidError(f"{app} does not follow a repository.", "git_not_following", app=app)
        try:
            git_source.check_url(rec["url"], bool(rec.get("private_ok")))  # the name may point elsewhere now
            remote = git_source.remote_ref(
                rec["url"], rec.get("ref", ""), _auth(rec), private_ok=bool(rec.get("private_ok"))
            )
        except SaidError as e:
            _put(app, {**rec, "last_check": time.time(), "last_error": str(e)})
            raise
        rec.update(last_check=time.time(), last_error="" if remote else "branch or tag not found")
        if not remote or remote == rec.get("last_remote"):
            _put(app, rec)
            return _unchanged(app, rec, light)
        try:
            got = git_source.fetch(
                rec["url"],
                rec.get("ref", ""),
                _auth(rec),
                rec["path"],
                rec.get("also") or [],
                clone_dir(),
                private_ok=bool(rec.get("private_ok")),
            )
        except SaidError as e:
            _put(app, {**rec, "last_error": str(e)})
            raise
        rec["last_remote"] = remote
        if got["commit"] == rec.get("last_commit"):
            rec["pending"] = None
            _put(app, rec)
            return _unchanged(app, rec, light)
        rec["pending"] = _pending(got)
        _put(app, rec)
        _save_blob(app, "pending", got)
    applied = _blob(app, "applied") or {}
    return _said(app, got, str(applied.get("compose") or ""), _plan(app, got["compose"]))


def _unchanged(app: str, rec: dict[str, Any], light: bool = False) -> dict[str, Any]:
    pending = rec.get("pending")
    if pending and light:
        return {"git": view(app), "changed": True, "commit": pending.get("commit", ""), "seen": True}
    if pending:  # seen before and not applied yet: shown again
        got = _blob(app, "pending")
        if got:
            applied = _blob(app, "applied") or {}
            return _said(app, got, str(applied.get("compose") or ""), _plan(app, got["compose"]))
    return {"git": view(app), "changed": False, "commit": rec.get("last_commit", "")}


def _write_also(base: str, files: dict[str, bytes]) -> dict[str, bytes | None]:
    """Writes the extra files into the app's folder; what each held before (None: it was not
    there), so a failed apply puts them back. A link anywhere on the way is refused."""
    from backend import owned
    from backend.fsutil import no_link_below

    before: dict[str, bytes | None] = {}
    for rel, data in sorted(files.items()):
        dest = os.path.normpath(os.path.join(base, rel))
        if not no_link_below(base, os.path.dirname(dest)) or os.path.islink(dest):
            raise SaidError(
                f"{rel} in the app's folder is a link; Kiboto does not write through it.", "git_also_link", rel=rel
            )
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        try:
            with open(dest, "rb") as f:
                before[rel] = f.read()
        except FileNotFoundError:
            before[rel] = None
        fd = os.open(dest, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0), 0o644)
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        owned.like_folder(dest)
    return before


def _put_back_also(base: str, before: dict[str, bytes | None]) -> None:
    for rel, data in before.items():
        dest = os.path.join(base, rel)
        try:
            if data is None:
                os.unlink(dest)
            else:
                with open(dest, "wb") as f:
                    f.write(data)
        except OSError as e:
            logger.warning("[Git apps] %s could not be put back: %s", rel, e)


def _pending_files(app: str, commit: str) -> dict[str, Any]:
    rec = record(app)
    got = _blob(app, "pending")
    pending = (rec or {}).get("pending") or {}
    if not rec or not got or not commit or pending.get("commit") != commit or got.get("commit") != commit:
        raise SaidError("The repository changed since you looked. Look again first.", "git_moved")
    return got


def check_pending(app: str, commit: str) -> dict[str, Any]:
    """What applying the waiting commit would do; SaidError git_moved when it is not the one the
    person saw."""
    return {"plan": _plan(app, _pending_files(app, commit)["compose"])}


def apply(
    app: str,
    commit: str,
    elevated_ok: bool,
    owner: str | None = None,
    reauth: Any = None,
    then: Callable[[dict[str, Any]], Any] | None = None,
    mounts_check: Callable[[list[dict[str, Any]]], None] | None = None,
) -> dict[str, Any]:
    """Applies the commit the person saw, as a job. When the branch moved since, SaidError
    (git_moved): the page looks again and asks again. `mounts_check` as for start_stack_apply."""
    from backend.services import docker_stacks

    got = _pending_files(app, commit)
    details = _app_ok(app)
    if docker_stacks.applying(app):  # before the extra files are written over the running apply's
        raise docker_stacks.ApplyRunning(
            f"An apply of {app} is running. Wait until it has finished.", "apply_running", app=app
        )
    base = str(details.get("working_dir") or docker_stacks._stack_dir(app))
    before = _write_also(base, got.get("also") or {})

    def done(res: dict[str, Any]) -> None:
        _applied(app, commit, res, base, before)
        if then:
            then(res)

    started: dict[str, Any] = {}
    try:
        started = docker_stacks.start_stack_apply(
            app, got["compose"], None, elevated_ok, owner, reauth, on_done=done, mounts_check=mounts_check
        )
    finally:
        if not started:  # refused before the job started: the extra files go back
            _put_back_also(base, before)
    return {**started, "commit": commit}


def _applied(app: str, commit: str, res: dict[str, Any], base: str, before: dict[str, bytes | None]) -> None:
    from backend.state import add_event, event_text

    if not record(app):
        return
    if not res.get("ok"):
        _put_back_also(base, before)
        _patch(app, last_error=str(res.get("error") or ""))
        return
    got = _blob(app, "pending")
    if got and got.get("commit") == commit:
        _save_blob(app, "applied", got)
    _patch(app, last_commit=commit, applied_at=time.time(), pending=None, last_error="")
    short = commit[:7]
    add_event(
        "success",
        "App follows its repository",
        f"{app}: commit {short} of its repository is applied.",
        event_text("git_stack_applied", app=app, commit=short),
    )


def change(app: str, body: dict[str, Any]) -> dict[str, Any]:
    """Changes how the app follows: poll, policy, ref, token, webhook (on/off). Turning the
    webhook on makes a new secret and returns its address once."""
    with _LOCK:
        rec = record(app)
        if not rec:
            raise SaidError(f"{app} does not follow a repository.", "git_not_following", app=app)
        if "poll" in body:
            rec["poll"] = _poll(body.get("poll"))
        if "policy" in body:
            rec["policy"] = _policy(body.get("policy"))
        if "ref" in body and str(body.get("ref") or "").strip() != rec.get("ref", ""):
            rec.update(ref=str(body.get("ref") or "").strip(), last_remote="", pending=None)
        if body.get("token"):
            rec["auth"] = _sealed_auth(str(body.get("username") or ""), str(body["token"]))
        out: dict[str, Any] = {}
        if "webhook" in body:
            rec["webhook"], out = _webhook(bool(body.get("webhook")), rec.get("webhook") or {})
        _put(app, rec)
    return {"git": view(app), **out}


def _webhook(on: bool, now: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    from backend.secret_box import seal

    if not on:
        return {"on": False, "token": ""}, {}
    if now.get("on") and now.get("token"):
        return now, {}
    token = secrets.token_urlsafe(24)
    return {"on": True, "token": seal(token)}, {"hook_token": token}


def disconnect(app: str) -> dict[str, Any]:
    """Stops following: the app and its current file stay; the editor works again."""
    if not following(app):
        raise SaidError(f"{app} does not follow a repository.", "git_not_following", app=app)
    _put(app, None)
    shutil.rmtree(work_dir(app), ignore_errors=True)
    return {"ok": True}


# ---------------------------------------------------------------- applying by itself


def safe_to_apply(plan: dict[str, Any], old_compose: str, new_compose: str) -> str:
    """'' when a change may be applied without a person, else why it waits: it adds host-level
    access, removes a part or a named volume, changes or adds a folder, or changes more of a part
    than its image tag, settings, labels, health check and command (_definition_change)."""
    if plan.get("elevated"):
        return "it asks for access to the machine itself"
    steps = plan.get("steps") or []
    if any(st.get("action") == "remove" for st in steps):
        return "it removes a part of the app"
    if any(st.get("action") == "replace" and "folders" in (st.get("why") or []) for st in steps):
        return "it changes folders"
    if _has_volumes(new_compose, [st["service"] for st in steps if st.get("action") == "new"]):
        return "it adds a part with folders"
    if set(_volume_names(old_compose)) - set(_volume_names(new_compose)):
        return "it removes a volume"
    return _definition_change(old_compose, new_compose)


# what a commit may change in a part and still be applied by itself (ADR 0011, OS9-APPSVM-5): the
# image's tag, its settings, labels, health check and command. Anything else (devices, ports,
# cap_add, user:, group_add, networks, extra_hosts, container_name, ...) waits for a person, as an
# update that needs a password does: the followed repository's owner is not the household.
_FREE_KEYS = frozenset({"image", "environment", "labels", "healthcheck", "command"})
_FREE_TOP = frozenset({"services", "version", "name"})


def _repository(image: Any) -> str:
    """The image without its tag or digest: nginx:1.27 and nginx@sha256:... are both nginx."""
    name = str(image or "").split("@", 1)[0]
    head, _, tail = name.rpartition(":")
    return head if head and "/" not in tail else name


def _definition_change(old_compose: str, new_compose: str) -> str:
    """Why a change waits for a person beyond the plan: it changes more of a part than its image's
    tag, settings, labels, health check and command, or the file's own networks, configs or the
    like. '' when it does not. The difference is named in the notice."""
    old, new = _doc(old_compose), _doc(new_compose)
    top = sorted(str(k) for k in set(old) | set(new) if k not in _FREE_TOP and not str(k).startswith("x-"))
    for key in top:
        if old.get(key) != new.get(key):
            return f"it changes {key}"
    old_parts, new_parts = old.get("services") or {}, new.get("services") or {}
    if not isinstance(old_parts, dict) or not isinstance(new_parts, dict):
        return "its parts could not be read"
    for name in sorted(new_parts, key=str):
        was, now = old_parts.get(name), new_parts.get(name)
        was, now = (was if isinstance(was, dict) else {}), (now if isinstance(now, dict) else {})
        changed = sorted(str(k) for k in set(was) | set(now) if k not in _FREE_KEYS and was.get(k) != now.get(k))
        if changed:
            return f"it changes {', '.join(changed[:4])} of {name}"
        if name in old_parts and _repository(was.get("image")) != _repository(now.get("image")):
            return f"it changes the image of {name}"
    return ""


def _doc(text: str) -> dict[str, Any]:
    try:
        doc = yaml.safe_load(text or "")
    except yaml.YAMLError:
        return {}
    return doc if isinstance(doc, dict) else {}


def _volume_names(text: str) -> list[str]:
    return [str(k) for k in (_doc(text).get("volumes") or {})]


def _has_volumes(text: str, services: list[str]) -> bool:
    found = _doc(text).get("services") or {}
    return any(isinstance(found.get(s), dict) and found[s].get("volumes") for s in services)


def tell(app: str, commit: str, message: str, why: str = "") -> None:
    """The household hears of a new version of the app's Compose file (unless it chose not to)."""
    from backend.services.app_center_prefs import alert_on
    from backend.services.notifications import alert_text, send_notification

    if not alert_on("git"):
        return

    short = commit[:7]
    if why:
        msg = f"{app}: commit {short} ({message}) waits for you, because {why}. Open the app to apply it."
        text = alert_text("git_stack_waits", app=app, commit=short, message=message, reason=why)
    else:
        msg = f"{app}: commit {short} ({message}) has a new version of its Compose file. Open the app to apply it."
        text = alert_text("git_stack_new", app=app, commit=short, message=message)
    try:
        send_notification(
            title=f"{app}: a new version of its Compose file",
            message=msg,
            level="info",
            event_type="container",
            dedup_key=f"git-stack:{app}:{commit}",
            text=text,
        )
    except (OSError, ValueError, RuntimeError, KeyError) as e:
        logger.warning("[Git apps] Could not tell about %s: %s", app, e)


def apply_by_itself(app: str, commit: str, wait: Callable[[float], bool] | None = None) -> dict[str, Any]:
    """Applies a safe change without a person, as a safe update does: the app's folders kept
    first, the apply goes back when a part fails, then its health is watched; when it does not
    hold up, the commit before comes back and the folders with it, and the household is told."""
    from backend.services import app_data_guard, safe_update

    previous = _blob(app, "applied")
    details = _app_ok(app)
    inspects = [safe_update.inspect(str(c.get("id") or "")) for c in details.get("containers") or []]
    try:
        guard = app_data_guard.guard_data(app, [i for i in inspects if i], stack=app)
    except (OSError, RuntimeError, ValueError, KeyError) as e:
        tell(app, commit, _pending_message(app), f"its folders could not be kept first ({e})")
        return {"ok": False, "outcome": "waits"}
    res = _apply_and_wait(app, commit, None, wait)
    if res.get("busy"):  # a person's apply runs: nothing of this one started, nothing goes back
        app_data_guard.drop_guard(guard)
        return {"ok": False, "outcome": "busy"}
    if res.get("ok"):
        ok, why = _holds_up(app)
        if ok:
            app_data_guard.drop_guard(guard)
            return {"ok": True, "outcome": "applied"}
        res = {"ok": False, "error": why}
        if previous:
            _back_to(app, previous, wait)
    names = [str(c.get("name") or "") for c in _app_ok(app).get("containers") or []]
    back = True  # nothing of it ran: the copy made before is not needed
    if "Nothing was changed" not in str(res.get("error") or ""):
        back = app_data_guard.restore_data(guard, [n for n in names if n])
    app_data_guard.settle(app, guard, back)
    safe_update.tell_rolled_back(app, str(res.get("error") or "it did not start"), "")
    _patch(app, told=commit, last_error=str(res.get("error") or ""))
    return {"ok": False, "outcome": "rolled_back", "reason": res.get("error")}


def _pending_message(app: str) -> str:
    return str(((record(app) or {}).get("pending") or {}).get("message") or "")


def _apply_and_wait(app: str, commit: str, compose: str | None, wait: Callable[[float], bool] | None) -> dict[str, Any]:
    from backend.services import docker_stacks

    box: dict[str, Any] = {}
    finished = threading.Event()

    def done(res: dict[str, Any]) -> None:
        box.update(res)
        finished.set()

    try:
        if compose is None:
            apply(app, commit, False, None, None, then=done)
        else:
            docker_stacks.start_stack_apply(app, compose, None, False, None, None, on_done=done)
    except docker_stacks.ApplyRunning as e:
        return {"ok": False, "busy": True, "error": f"{e}"}
    except (SaidError, OSError, RuntimeError, ValueError, KeyError) as e:
        return {"ok": False, "error": f"{e}"}
    (wait or finished.wait)(AUTO_APPLY_WAIT_SECS)
    return box if finished.is_set() else {"ok": False, "error": "the apply did not finish in time"}


def _holds_up(app: str) -> tuple[bool, str]:
    from backend.services import docker_stacks, safe_update

    for c in docker_stacks.get_stack_details(app).get("containers") or []:
        ok, why = safe_update.wait_healthy(str(c.get("id") or c.get("name") or ""))
        if not ok:
            return False, f"{c.get('name')}: {why}"
    return True, ""


def _back_to(app: str, previous: dict[str, Any], wait: Callable[[float], bool] | None) -> None:
    """The commit before comes back (the file Kiboto applied last)."""
    res = _apply_and_wait(app, "", str(previous.get("compose") or ""), wait)
    if res.get("ok"):
        _patch(app, last_commit=str(previous.get("commit") or ""))


# ---------------------------------------------------------------- looking on a timer, and the webhook


def due(rec: dict[str, Any], now: float) -> bool:
    minutes = int(rec.get("poll") or 0)
    return bool(minutes) and now - float(rec.get("last_check") or 0) >= minutes * 60


_IN_FLIGHT: set[str] = set()  # apps a look is acting on now (an apply by itself can take 30 minutes)


def _claim(app: str) -> bool:
    with _LOCK:
        if app in _IN_FLIGHT:
            return False
        _IN_FLIGHT.add(app)
        return True


def look_and_act(app: str) -> str:
    """One look for a change and what the app's choice says to do: 'same', 'told', 'applied',
    'rolled_back', 'waits', 'busy' (a look or an apply of this app runs already) or 'failed'."""
    from backend.services import docker_stacks

    if not _claim(app):
        return "busy"
    try:
        if docker_stacks.applying(app):
            return "busy"
        return _look_and_act(app)
    finally:
        with _LOCK:
            _IN_FLIGHT.discard(app)


def _look_and_act(app: str) -> str:
    try:
        found = check(app, light=True)
    except SaidError as e:
        logger.info("[Git apps] %s: %s", app, e)
        return "failed"
    rec = record(app) or {}
    commit = str(found.get("commit") or "")
    if not rec or not found.get("changed") or not commit or commit == rec.get("told"):
        return "same"
    message = str(found.get("message") or _pending_message(app))
    why = ""
    if rec.get("policy") == "apply_safe":
        old = str((_blob(app, "applied") or {}).get("compose") or "")
        new = str(found.get("compose") or (_blob(app, "pending") or {}).get("compose") or "")
        why = safe_to_apply(found.get("plan") or _plan(app, new), old, new)
        if not why:
            _patch(app, told=commit)  # a later look sees this commit as taken care of
            try:
                outcome = str(apply_by_itself(app, commit).get("outcome") or "failed")
            except (SaidError, OSError, RuntimeError, ValueError, KeyError, TypeError) as e:
                # Docker restarting, the app gone for a moment: nothing was applied, so the next
                # look tries this commit again instead of taking it as done
                logger.warning("[Git apps] %s: commit %s was not applied: %s", app, commit[:12], e)
                _patch(app, told=rec.get("told"))
                return "failed"
            if outcome == "busy":  # a person's apply came first: look again next time
                _patch(app, told=rec.get("told"))
            return outcome
    tell(app, commit, message, why)
    _patch(app, told=commit)
    return "told"


def poll_once(now: float | None = None) -> dict[str, str]:
    now = time.time() if now is None else now
    return {app: look_and_act(app) for app, rec in _all().items() if due(rec, now)}


def keep_polling(sleep: Callable[[float], Any] = time.sleep) -> None:
    """Looks for changes of the apps that asked for it; with none, it only sleeps."""
    while True:
        try:
            poll_once()
        except (OSError, RuntimeError, ValueError, KeyError, TypeError) as e:
            logger.warning("[Git apps] The look for changes stopped: %s", e)
        sleep(TICK_SECS)


_LAST_HOOK: dict[str, float] = {}


def hook_app(token: str) -> str:
    """The app whose webhook secret this is ('' for none, or a webhook that is off)."""
    from backend.secret_box import unseal

    found = ""
    for app, rec in _all().items():
        hook = rec.get("webhook") or {}
        if hook.get("on") and hook.get("token") and hmac.compare_digest(unseal(hook["token"]), token or ""):
            found = app
    return found


def hook(app: str, run: Callable[..., Any] | None = None) -> bool:
    """A push told Kiboto: one look (and what the app's choice says), at most every
    HOOK_GAP_SECS. False when it came too soon after the last one."""
    now = time.monotonic()
    if now - _LAST_HOOK.get(app, -HOOK_GAP_SECS) < HOOK_GAP_SECS:
        return False
    _LAST_HOOK[app] = now
    (run or _in_background)(look_and_act, app)
    return True


def _in_background(fn: Callable[..., Any], *args: Any) -> None:
    threading.Thread(target=fn, args=args, daemon=True, name=f"git-hook-{args[0] if args else ''}").start()
