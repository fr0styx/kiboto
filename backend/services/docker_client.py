"""Compatibility re-export of core backend.docker_client (Batch 5.4 upward-import cleanup)."""

import sys as _sys

from backend import docker_client as _core
from backend.docker_client import (
    DockerConflict,
    DockerError,
    DockerNotFound,
    DockerUnavailable,
    UnixHTTPConnection,
    call,
    docker_request,
    execute_in_container,
    raw_request,
    request,
)

__all__ = [
    "DockerConflict",
    "DockerError",
    "DockerNotFound",
    "DockerUnavailable",
    "UnixHTTPConnection",
    "call",
    "raw_request",
    "docker_request",
    "execute_in_container",
    "request",
]
_sys.modules[__name__] = _core
