"""The one Docker Engine API client (ARCH-3).

- request(): status and decoded JSON (or {"raw": text}); never raises for HTTP errors.
- raw_request(): status and bytes, for archives and logs.
- call(): decoded JSON for a 2xx answer, otherwise a typed DockerError.
All of them talk to docker_sock(): the allow-list proxy when it runs, else the raw socket.
"""

import http.client
import json
import os
import socket
import struct
import urllib.parse
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any

from backend.config import docker_sock, logger
from backend.ignored_errors import ignored


class DockerError(Exception):
    """Docker answered with an error status."""

    def __init__(self, status: int, message: str, path: str = ""):
        super().__init__(f"Docker {status} on {path}: {message}" if path else f"Docker {status}: {message}")
        self.status = status
        self.message = message
        self.path = path


class DockerUnavailable(DockerError):
    """The Docker socket is missing or doesn't answer."""


class DockerNotFound(DockerError):
    """404: no such container, image, network or volume."""


class DockerConflict(DockerError):
    """409: name in use, container already running/stopped, etc."""


class UnixHTTPConnection(http.client.HTTPConnection):
    def __init__(self, socket_path: str | None = None, timeout: float = 3.0):
        super().__init__("localhost", timeout=timeout)
        self.socket_path = socket_path or docker_sock()

    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(self.socket_path)


# A readiness check can span container inspection and several execs through different
# adapters. Scope the common budget and strict completion checks to this caller only.
_probe_budget: ContextVar[Callable[[], float] | None] = ContextVar("docker_probe_budget", default=None)


@contextmanager
def verified_probes(remaining: Callable[[], float]) -> Iterator[None]:
    """Require explicit exec completion and cap each Docker operation by the remaining seconds."""
    token = _probe_budget.set(remaining)
    try:
        yield
    finally:
        _probe_budget.reset(token)


def _limit_probe(conn: UnixHTTPConnection) -> None:
    remaining = _probe_budget.get()
    if remaining is None:
        return
    left = remaining()
    if left <= 0:
        raise TimeoutError("Docker probe deadline reached")
    conn.timeout = min(conn.timeout, left) if conn.timeout is not None else left
    if conn.sock is not None:
        conn.sock.settimeout(conn.timeout)


def _request_elevation_ticket(method: str, path: str, body: bytes | None) -> str:
    """Obtains a single-use policy-validated elevation ticket from the host door on Kiboto OS."""
    import base64
    import hashlib

    from backend import door

    if not door.available():
        return ""
    raw = body or b""
    kwargs: dict[str, Any] = {
        "method": method.upper(),
        "path": path,
        "body_sha256": hashlib.sha256(raw).hexdigest(),
    }
    if len(raw) <= 48 * 1024:
        kwargs["body_b64"] = base64.b64encode(raw).decode("ascii")
    try:
        res = door.call("docker.elevation_ticket", **kwargs)
        return str((res or {}).get("ticket") or "") if isinstance(res, dict) else ""
    except (door.DoorError, OSError, ValueError):
        logger.debug("docker_client: elevation ticket unavailable", exc_info=True)
        return ""


def _safe_path(path: str) -> str:
    """Quote query values so control characters or JSON never make an invalid URL."""
    if "?" in path:
        base, query = path.split("?", 1)
        parts = []
        for p in query.split("&"):
            if "=" in p:
                k, v = p.split("=", 1)
                parts.append(f"{k}={urllib.parse.quote(urllib.parse.unquote(v))}")
            else:
                parts.append(p)
        return f"{base}?{'&'.join(parts)}"
    return path.replace(" ", "%20") if " " in path else path


def raw_request(
    method: str,
    path: str,
    body: bytes | None = None,
    timeout: float = 15.0,
    headers: dict[str, str] | None = None,
) -> tuple[int, bytes]:
    """Status and body bytes. Raises DockerUnavailable when the socket is missing or unreachable."""
    sock_path = docker_sock()
    if not os.path.exists(sock_path):
        raise DockerUnavailable(503, f"Docker socket {sock_path} not found", path)
    conn = UnixHTTPConnection(sock_path, timeout=timeout)
    try:
        req_headers = dict(headers or {})
        low_keys = {k.lower() for k in req_headers}
        if (
            "x-kiboto-elevated" in low_keys
            and "x-kiboto-elevation-ticket" not in low_keys
            and os.path.exists("/etc/kiboto/require-elevation-ticket")
        ):
            ticket = _request_elevation_ticket(method, _safe_path(path), body)
            if ticket:
                req_headers["X-Kiboto-Elevation-Ticket"] = ticket
        if body is not None and "Content-Type" not in req_headers:
            req_headers["Content-Type"] = "application/json"
        _limit_probe(conn)
        conn.request(method, _safe_path(path), body=body, headers=req_headers)
        _limit_probe(conn)
        res = conn.getresponse()
        _limit_probe(conn)
        return res.status, res.read()
    except OSError as e:
        raise DockerUnavailable(503, str(e), path) from e
    finally:
        try:
            conn.close()
        except Exception:
            logger.debug("docker_client: close failed", exc_info=True)


def _decode(raw: bytes) -> Any:
    text = raw.decode("utf-8", errors="replace")
    try:
        return json.loads(text) if text.strip() else {}
    except ValueError:
        return {"raw": text}


def request(
    method: str,
    path: str,
    body: Any = None,
    timeout: float = 15.0,
    headers: dict[str, str] | None = None,
) -> tuple[int, Any]:
    """Status and decoded body. Raises only DockerUnavailable (socket missing or unreachable)."""
    payload = json.dumps(body).encode("utf-8") if body is not None else None
    status, raw = raw_request(method, path, payload, timeout=timeout, headers=headers)
    return status, _decode(raw)


def call(method: str, path: str, body: Any = None, timeout: float = 15.0, headers: dict[str, str] | None = None) -> Any:
    """Decoded body of a 2xx answer; otherwise DockerNotFound, DockerConflict or DockerError."""
    status, data = request(method, path, body=body, timeout=timeout, headers=headers)
    if 200 <= status < 300:
        return data
    message = (data.get("message") or data.get("raw") or "") if isinstance(data, dict) else str(data)
    error_cls = {404: DockerNotFound, 409: DockerConflict}.get(status, DockerError)
    raise error_cls(status, str(message)[:500], path)


def docker_request(
    method: str,
    path: str,
    body: dict | None = None,
    timeout: float = 15.0,
    headers: dict[str, str] | None = None,
) -> tuple[int, Any]:
    """Docker API request returning (status, decoded body) and raising RuntimeError if unreachable."""
    try:
        return request(method, path, body=body, timeout=timeout, headers=headers)
    except DockerUnavailable as e:
        raise RuntimeError(f"Docker socket not reachable: {e.message}") from e


def execute_in_container(cid_or_name: str, cmd: Any) -> dict[str, Any]:
    """
    Executes a command inside the target container via Docker Engine socket.
    Returns exit code and stdout/stderr output.
    """
    sock_path = docker_sock()
    if not os.path.exists(sock_path):
        return {"success": False, "error": "Docker socket not available"}

    if isinstance(cmd, str):
        cmd_list = ["/bin/sh", "-c", cmd]
    elif isinstance(cmd, list):
        cmd_list = cmd
    else:
        cmd_list = ["/bin/sh", "-c", "echo ready"]

    conn = None
    try:
        strict = _probe_budget.get() is not None
        conn = UnixHTTPConnection(sock_path, timeout=10.0)
        # 1. Create exec instance
        create_payload = json.dumps(
            {
                "AttachStdout": True,
                "AttachStderr": True,
                "Tty": False,
                "Cmd": cmd_list,
            }
        )
        _limit_probe(conn)
        conn.request(
            "POST",
            f"/containers/{cid_or_name}/exec",
            body=create_payload,
            headers={"Content-Type": "application/json"},
        )
        _limit_probe(conn)
        create_res = conn.getresponse()
        if create_res.status not in (200, 201):
            return {"success": False, "error": f"Failed to create exec instance: status {create_res.status}"}

        _limit_probe(conn)
        exec_info = json.loads(create_res.read().decode("utf-8"))
        exec_id = exec_info.get("Id")
        if not exec_id:
            return {"success": False, "error": "No Exec ID returned by Docker daemon"}

        # 2. Start exec instance
        start_payload = json.dumps({"Detach": False, "Tty": False})
        _limit_probe(conn)
        conn.request(
            "POST",
            f"/exec/{exec_id}/start",
            body=start_payload,
            headers={"Content-Type": "application/json"},
        )
        _limit_probe(conn)
        start_res = conn.getresponse()
        if strict and start_res.status != 200:
            return {"success": False, "error": "Docker did not start the probe"}
        _limit_probe(conn)
        raw_output = start_res.read()

        # Parse Docker multiplexed output or raw string
        clean_lines = []
        idx = 0
        raw_len = len(raw_output)
        while idx + 8 <= raw_len:
            stream_type = raw_output[idx]
            if stream_type not in (1, 2, 0):
                break
            payload_len = struct.unpack(">I", raw_output[idx + 4 : idx + 8])[0]
            if idx + 8 + payload_len > raw_len:
                break
            payload = raw_output[idx + 8 : idx + 8 + payload_len].decode("utf-8", errors="replace")
            idx += 8 + payload_len
            clean_lines.append(payload)

        output_str = "".join(clean_lines) if clean_lines else raw_output.decode("utf-8", errors="replace")

        exit_code = 0
        try:
            _limit_probe(conn)
            conn.request("GET", f"/exec/{exec_id}/json")
            _limit_probe(conn)
            insp_res = conn.getresponse()
            if insp_res.status == 200:
                _limit_probe(conn)
                insp_data = json.loads(insp_res.read().decode("utf-8", errors="replace"))
                if strict and (insp_data.get("Running") is not False or type(insp_data.get("ExitCode")) is not int):
                    return {"success": False, "error": "Docker did not confirm probe completion"}
                exit_code = insp_data.get("ExitCode", 0)
            elif strict:
                return {"success": False, "error": "Docker could not inspect the probe"}
        except Exception:
            if strict:
                return {"success": False, "error": "Docker could not inspect the probe"}
            ignored("backend.services.compose_synthesizer.execute_in_container")

        return {
            "success": True,
            "exec_id": exec_id,
            "exit_code": exit_code,
            "output": output_str.strip(),
            "cmd": cmd_list,
        }
    except Exception as e:
        logger.error(f"[Docker] Failed to execute in {cid_or_name}: {e}")
        return {"success": False, "error": str(e)}
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                ignored("backend.services.compose_synthesizer.execute_in_container")
