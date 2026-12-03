"""A pasted `docker run ...` command turned into a Compose file.

The command is split like a shell would split it (shlex, quotes and backslash line breaks), but no
shell ever sees it and nothing is run: each option is read from a table of the ones Compose has a
key for. Options without one, and options that give an app power over the machine, come back as
warnings, by key and with the option, so the page can say them in the reader's language.
"""

from __future__ import annotations

import re
import shlex
from typing import Any

import yaml

MAX_COMMAND = 16_384

# option -> (Compose key, kind): "list" appends, "str" sets, "bool" sets true
_OPTIONS: dict[str, tuple[str, str]] = {
    "--name": ("container_name", "str"),
    "-p": ("ports", "list"),
    "--publish": ("ports", "list"),
    "-v": ("volumes", "list"),
    "--volume": ("volumes", "list"),
    "-e": ("environment", "list"),
    "--env": ("environment", "list"),
    "--env-file": ("env_file", "list"),
    "--restart": ("restart", "str"),
    "--network": ("network_mode", "str"),
    "--net": ("network_mode", "str"),
    "-h": ("hostname", "str"),
    "--hostname": ("hostname", "str"),
    "-u": ("user", "str"),
    "--user": ("user", "str"),
    "-w": ("working_dir", "str"),
    "--workdir": ("working_dir", "str"),
    "--entrypoint": ("entrypoint", "str"),
    "-l": ("labels", "list"),
    "--label": ("labels", "list"),
    "--cap-add": ("cap_add", "list"),
    "--cap-drop": ("cap_drop", "list"),
    "--device": ("devices", "list"),
    "--dns": ("dns", "list"),
    "--add-host": ("extra_hosts", "list"),
    "--sysctl": ("sysctls", "list"),
    "--security-opt": ("security_opt", "list"),
    "--tmpfs": ("tmpfs", "list"),
    "--shm-size": ("shm_size", "str"),
    "-m": ("mem_limit", "str"),
    "--memory": ("mem_limit", "str"),
    "--cpus": ("cpus", "str"),
    "--pid": ("pid", "str"),
    "--ipc": ("ipc", "str"),
    "--platform": ("platform", "str"),
    "--stop-signal": ("stop_signal", "str"),
    "--log-driver": ("logging.driver", "str"),
    "--log-opt": ("logging.options", "list"),
    "--expose": ("expose", "list"),
    "--group-add": ("group_add", "list"),
    "--ulimit": ("ulimits", "list"),
    "--health-cmd": ("healthcheck.test", "str"),
    "--health-interval": ("healthcheck.interval", "str"),
    "--health-timeout": ("healthcheck.timeout", "str"),
    "--health-retries": ("healthcheck.retries", "str"),
    "--health-start-period": ("healthcheck.start_period", "str"),
    "--gpus": ("gpus", "str"),
    "--mount": ("mounts", "list"),
}
_FLAGS: dict[str, str] = {
    "--privileged": "privileged",
    "--init": "init",
    "--read-only": "read_only",
    "-t": "tty",
    "--tty": "tty",
    "-i": "stdin_open",
    "--interactive": "stdin_open",
}
_IGNORED = {"-d", "--detach", "--rm", "-P", "--publish-all"}
_IGNORED_WITH_VALUE = {"--pull", "--cidfile", "--detach-keys"}
# docker run's on/off options that Compose has no key for: they never take the next word
_UNKNOWN_FLAGS = {
    "--oom-kill-disable",
    "--no-healthcheck",
    "--disable-content-trust",
    "--sig-proxy",
    "--use-api-socket",
}
_SHORT_FLAG_GROUP = re.compile(r"^-[dit]{2,3}$")


class ConvertError(ValueError):
    """The text is not a docker run command that can be read."""


def _warn(warnings: list[dict[str, Any]], key: str, option: str = "") -> None:
    item = {"key": key, "text_key": f"apc.cnv.{key}", "params": {"option": option}}
    if item not in warnings:
        warnings.append(item)


def _words(command: str) -> list[str]:
    text = str(command or "").strip()
    if not text or len(text) > MAX_COMMAND:
        raise ConvertError("Paste one docker run command.")
    text = re.sub(r"\\\r?\n", " ", text)  # backslash line breaks
    try:
        words = shlex.split(text, posix=True)
    except ValueError as e:
        raise ConvertError(f"The command could not be read: {e}.") from None
    while words and words[0] in ("sudo", "doas"):
        words = words[1:]
    if words[:2] == ["docker", "run"]:
        return words[2:]
    if words[:3] == ["docker", "container", "run"]:
        return words[3:]
    raise ConvertError("Paste a command that starts with docker run.")


def _split_option(word: str, words: list[str], i: int) -> tuple[str, str | None, int]:
    """(option, its value or None, index of the next word)."""
    if word.startswith("--") and "=" in word:
        opt, value = word.split("=", 1)
        return opt, value, i + 1
    if word in _OPTIONS or word in _IGNORED_WITH_VALUE:
        if i + 1 >= len(words):
            raise ConvertError(f"{word} needs a value.")
        return word, words[i + 1], i + 2
    if len(word) > 2 and word[0] == "-" and word[1] != "-" and word[:2] in _OPTIONS:
        return word[:2], word[2:], i + 1  # -p8080:80
    return word, None, i + 1


def _set(spec: dict[str, Any], key: str, kind: str, value: str) -> None:
    if "." in key:
        outer, inner = key.split(".", 1)
        part = spec.setdefault(outer, {})
        if kind == "list":
            part.setdefault(inner, []).append(value)
        else:
            part[inner] = value
        return
    if kind == "list":
        spec.setdefault(key, []).append(value)
    else:
        spec[key] = value


def _risks(spec: dict[str, Any], warnings: list[dict[str, Any]]) -> None:
    if spec.get("privileged"):
        _warn(warnings, "privileged", "--privileged")
    if any("docker.sock" in str(v) for v in spec.get("volumes") or []):
        _warn(warnings, "docker_socket", "-v /var/run/docker.sock")
    if spec.get("network_mode") == "host":
        _warn(warnings, "host_network", "--network host")
    if {"NET_ADMIN", "SYS_ADMIN", "ALL"} & {str(c).upper() for c in spec.get("cap_add") or []}:
        _warn(warnings, "capabilities", "--cap-add")


def _tidy(spec: dict[str, Any], warnings: list[dict[str, Any]]) -> None:
    """Compose's own forms for the options that differ from docker run's."""
    if "logging" in spec and isinstance(spec["logging"].get("options"), list):
        spec["logging"]["options"] = dict(o.split("=", 1) if "=" in o else (o, "") for o in spec["logging"]["options"])
    hc = spec.get("healthcheck")
    if isinstance(hc, dict) and "test" in hc:
        hc["test"] = ["CMD-SHELL", hc["test"]]
        if "retries" in hc and str(hc["retries"]).isdigit():
            hc["retries"] = int(hc["retries"])
    if "gpus" in spec:
        spec.pop("gpus")
        spec["deploy"] = {"resources": {"reservations": {"devices": [{"capabilities": ["gpu"], "count": "all"}]}}}
    if "mounts" in spec:
        for m in spec.pop("mounts"):
            fields = dict(p.split("=", 1) for p in m.split(",") if "=" in p)
            src, dst = fields.get("source") or fields.get("src"), fields.get("target") or fields.get("dst")
            if src and dst:
                ro = ":ro" if "readonly" in m or fields.get("readonly") in ("true", "1") else ""
                spec.setdefault("volumes", []).append(f"{src}:{dst}{ro}")
            else:
                _warn(warnings, "mount_unread", f"--mount {m}")
    for key in ("sysctls", "ulimits"):
        if key in spec:
            spec[key] = dict(v.split("=", 1) if "=" in v else (v, "") for v in spec[key])


def convert(command: str) -> dict[str, Any]:
    """{"compose": the Compose file, "warnings": [{key, text_key, params}], "service": its name}."""
    words = _words(command)
    spec: dict[str, Any] = {}
    warnings: list[dict[str, Any]] = []
    i, image = 0, ""
    while i < len(words):
        word = words[i]
        if not word.startswith("-") or word == "-":
            image, rest = word, words[i + 1 :]
            if rest:
                spec["command"] = rest
            break
        if word in _IGNORED or _SHORT_FLAG_GROUP.match(word):
            if word in ("--rm",):
                _warn(warnings, "rm_ignored", word)
            if word in ("-P", "--publish-all"):
                _warn(warnings, "publish_all", word)
            if _SHORT_FLAG_GROUP.match(word):
                for flag in word[1:]:
                    if flag in "it":
                        spec[_FLAGS[f"-{flag}"]] = True
            i += 1
            continue
        if word in _FLAGS:
            spec[_FLAGS[word]] = True
            i += 1
            continue
        opt, value, i = _split_option(word, words, i)
        if opt in _IGNORED_WITH_VALUE:
            continue
        if opt not in _OPTIONS or value is None:
            _warn(warnings, "unknown_option", opt)
            if value is None and opt not in _UNKNOWN_FLAGS and opt.startswith("--") and i + 1 < len(words):
                i += 1  # an unknown option takes the next word as its value, unless that is the image
            continue
        key, kind = _OPTIONS[opt]
        _set(spec, key, kind, value)
    if not image:
        raise ConvertError("The command names no image.")
    _tidy(spec, warnings)
    _risks(spec, warnings)
    if spec.get("network_mode") in ("bridge", "default"):
        spec.pop("network_mode")
    if spec.get("network_mode") not in (None, "host", "none") and not str(spec["network_mode"]).startswith(
        "container:"
    ):
        net = spec.pop("network_mode")
        spec["networks"] = [net]
        _warn(warnings, "network_external", str(net))
    if "env_file" in spec:
        _warn(warnings, "env_file", "--env-file")
    service = _service_name(spec.get("container_name"), image)
    body: dict[str, Any] = {"services": {service: {"image": image, **spec}}}
    if "networks" in spec:
        body["networks"] = {n: {"external": True} for n in spec["networks"]}
    return {
        "compose": yaml.safe_dump(body, sort_keys=False, default_flow_style=False),
        "warnings": warnings,
        "service": service,
    }


def _service_name(name: Any, image: str) -> str:
    base = str(name or "") or image.split("@", 1)[0].rsplit("/", 1)[-1].split(":", 1)[0]
    return re.sub(r"[^a-zA-Z0-9_-]+", "-", base).strip("-").lower() or "app"
