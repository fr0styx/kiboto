"""Content-Disposition headers for file names in any script (OS10-SEC-16).

Starlette writes headers as Latin-1, so a download named like 照片.jpg, Łódź.pdf or with an emoji
raised and answered 500, and a quote in a name broke the header. The header carries an ASCII
filename= for old clients and the real name as filename*=UTF-8''... (RFC 6266, RFC 5987)."""

from urllib.parse import quote


def disposition(name: str, kind: str = "attachment") -> str:
    """The header value for `name`, as an attachment or "inline"."""
    name = str(name or "") or "download"
    plain = "".join(c if 32 <= ord(c) < 127 and c not in '"\\' else "_" for c in name).strip() or "download"
    return f"{kind}; filename=\"{plain}\"; filename*=UTF-8''{quote(name, safe='')}"
