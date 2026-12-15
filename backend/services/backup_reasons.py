"""Why a backup failed, as a code (jobscv-b): Jobs and the backup's notification give advice that
fits, with a button that fixes it or tries again (Free up space, Wake and retry, Sign in again,
Retry now). Read from the run's own error words (rclone's and the engine's), nothing is asked of a
drive or a cloud. A failure none of the words fit is "other" and keeps the general advice.

Also the files a run could not copy (the run's "Partly done"): their path below the backed-up
folder and the reason in plain words, from the upload's per-file log.
"""

from typing import Any

REASONS = ("target_full", "target_missing", "auth", "network", "source_changed", "other")

# words in an error, lower case -> its reason; the first that fits wins, so the narrow ones go first
_WORDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    (
        "source_changed",
        ("source file is being updated", "changed size", "can't copy - source file", "corrupted on transfer"),
    ),
    (
        "target_full",
        (
            "no space left",
            "quota exceeded",
            "storagequotaexceeded",
            "insufficient storage",
            "insufficientstorage",
            "disk quota",
            "storage is full",
            "drive is full",
            "disk full",
            "disk is full",
        ),
    ),
    (
        "auth",
        (
            "invalid_grant",
            "unauthorized",
            "unauthenticated",
            "token expired",
            "token has been expired",
            "couldn't decrypt",
            "authentication failed",
            "access denied",
            "invalid credentials",
            "wrong password",
            "signature does not match",
            "signaturedoesnotmatch",
            "invalidaccesskeyid",
        ),
    ),
    (
        "network",
        (
            "no such host",
            "connection refused",
            "connection reset",
            "network is unreachable",
            "i/o timeout",
            "dial tcp",
            "tls handshake",
            "temporary failure in name resolution",
            "context deadline exceeded",
        ),
    ),
    (
        "target_missing",
        (
            "directory not found",
            "not mounted",
            "unplugged",
            "no such device",
            "is asleep",
            "didn't find section in config file",
            "remote not found",
        ),
    ),
)


def reason_of(error: str) -> str:
    """The reason code of a backup's error words; "other" when none fits."""
    text = (error or "").lower()
    for code, words in _WORDS:
        if any(w in text for w in words):
            return code
    return "other"


# the advice of each reason in English, for the notification's e-mail and push text
ADVICE = {
    "target_full": "Where the backup goes is full: free up space there, then run it again.",
    "target_missing": "Where the backup goes could not be reached: plug the drive in or wake it, then run it again.",
    "auth": "The password or key for where the backup goes has changed: sign in to it again.",
    "network": "The network was down: run it again when the NAS is online.",
    "source_changed": "Files changed while they were copied: run it again.",
}

SKIPPED_KEEP = 100  # the files a run could not copy, kept by name; the count is kept in full

# rclone's per-file words -> plain ones, as Files says them (fs_transfer.plain_error)
_FILE_WORDS = (
    (("permission denied", "access denied", "operation not permitted"), "Kiboto may not read it"),
    (("no space left", "quota"), "There was no room for it"),
    (("no such file", "not found"), "It was gone before it could be copied"),
    (("source file is being updated", "changed size"), "It changed while it was copied"),
    (("input/output error",), "The drive could not read it"),
)


def file_reason(message: str) -> str:
    """One file's failure in plain words, without its path."""
    text = (message or "").lower()
    for words, said in _FILE_WORDS:
        if any(w in text for w in words):
            return said
    return "It could not be copied"


def skipped_paths(failed: list[dict[str, Any]]) -> list[str]:
    """Every file the upload left out, each once, below the folder: what "Retry skipped" copies
    again (A11-REL-2; the list Jobs shows keeps only SKIPPED_KEEP of them)."""
    return list(dict.fromkeys(p for f in failed or [] if (p := str(f.get("file") or "").lstrip("/"))))


def skipped_files(failed: list[dict[str, Any]]) -> tuple[list[dict[str, str]], int]:
    """The upload's failed files as Jobs lists them: [{path, error}] (at most SKIPPED_KEEP), and how many."""
    seen: dict[str, str] = {}
    for f in failed or []:
        path = str(f.get("file") or "").lstrip("/")
        if path and path not in seen:
            seen[path] = file_reason(str(f.get("error") or ""))
    rows = [{"path": p, "error": e} for p, e in seen.items()]
    return rows[:SKIPPED_KEEP], len(rows)
