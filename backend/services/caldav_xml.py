"""The XML of CalDAV and CardDAV (RFC 4918, RFC 4791, RFC 6352, RFC 6578 sync) for /dav/ (ADR 0026).

Requests are read with Python's own expat parser, namespaces resolved, and anything that could make a
small body cost much refused before it is read: a document type (so no entity is ever declared or
expanded, and nothing outside the body is fetched), more than MAX_DEPTH levels, more than
MAX_ELEMENTS elements or MAX_TEXT characters of text. No outside library (defusedxml is only a
development tool here).

Answers are written as text with every value escaped: `prop(ns, name, inner)` for one property,
`response(href, found, missing)` for one resource, `multistatus(...)` around them.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from xml.parsers import expat
from xml.sax.saxutils import escape, quoteattr

DAV = "DAV:"
CALDAV = "urn:ietf:params:xml:ns:caldav"
CS = "http://calendarserver.org/ns/"
APPLE = "http://apple.com/ns/ical/"
CARDDAV = "urn:ietf:params:xml:ns:carddav"  # contacts (RFC 6352, backend/api/carddav.py)
KIBOTO = "https://kiboto.net/ns/caldav"  # a refusal's sentence for the person (error)
PREFIXES = {DAV: "d", CALDAV: "c", CS: "cs", APPLE: "ic", CARDDAV: "card"}
NAMESPACES = " ".join(f'xmlns:{p}="{ns}"' for ns, p in PREFIXES.items())

MAX_DEPTH = 32
MAX_ELEMENTS = 5000
MAX_TEXT = 256 * 1024


class XmlError(ValueError):
    """The body is not XML /dav/ reads (malformed, a document type, or over a limit)."""


@dataclass
class Node:
    ns: str
    name: str
    attrs: dict[str, str] = field(default_factory=dict)
    children: list[Node] = field(default_factory=list)
    text: str = ""

    def find(self, ns: str, name: str) -> Node | None:
        return next((c for c in self.children if c.ns == ns and c.name == name), None)

    def all(self, ns: str, name: str) -> list[Node]:
        return [c for c in self.children if c.ns == ns and c.name == name]

    def walk(self, ns: str, name: str) -> list[Node]:
        """Every element of that name at any depth below this one."""
        out = []
        for c in self.children:
            if c.ns == ns and c.name == name:
                out.append(c)
            out += c.walk(ns, name)
        return out


def _split(qname: str) -> tuple[str, str]:
    ns, sep, local = qname.rpartition(" ")
    return (ns, local) if sep else ("", qname)


def _refuse(*_args: object) -> None:
    raise XmlError("Document types and entities are not accepted.")


def _refuse_ref(*_args: object) -> int:
    raise XmlError("Document types and entities are not accepted.")


def parse(body: bytes) -> Node | None:
    """The root element of a request body; None for an empty one."""
    if not body.strip():
        return None
    parser = expat.ParserCreate(namespace_separator=" ")
    parser.SetParamEntityParsing(expat.XML_PARAM_ENTITY_PARSING_NEVER)
    parser.StartDoctypeDeclHandler = _refuse
    parser.EntityDeclHandler = _refuse
    parser.UnparsedEntityDeclHandler = _refuse
    parser.ExternalEntityRefHandler = _refuse_ref
    stack: list[Node] = []
    root: list[Node] = []
    count = [0, 0]  # elements, characters of text

    def start(qname: str, attrs: dict[str, str]) -> None:
        count[0] += 1
        if count[0] > MAX_ELEMENTS or len(stack) >= MAX_DEPTH:
            raise XmlError("The request is too large.")
        ns, name = _split(qname)
        node = Node(ns, name, {_split(k)[1]: v for k, v in attrs.items()})
        if stack:
            stack[-1].children.append(node)
        else:
            root.append(node)
        stack.append(node)

    def end(_qname: str) -> None:
        stack.pop()

    def text(data: str) -> None:
        count[1] += len(data)
        if count[1] > MAX_TEXT:
            raise XmlError("The request is too large.")
        if stack:
            stack[-1].text += data

    parser.StartElementHandler = start
    parser.EndElementHandler = end
    parser.CharacterDataHandler = text
    try:
        parser.Parse(body, True)
    except expat.ExpatError as e:
        raise XmlError(f"Not XML: {e}") from e
    return root[0] if root else None


# --- answers -------------------------------------------------------------------------------------


def tag(ns: str, name: str) -> tuple[str, str]:
    """The opening and closing tag text of an element: a known namespace by its prefix, any other
    declared on the element itself."""
    prefix = PREFIXES.get(ns)
    if prefix:
        return f"<{prefix}:{name}", f"</{prefix}:{name}>"
    if not ns:
        return f"<{name}", f"</{name}>"
    return f"<x:{name} xmlns:x={quoteattr(ns)}", f"</x:{name}>"


def prop(ns: str, name: str, inner: str = "") -> str:
    """One property; `inner` is XML already escaped (use text() for plain words)."""
    open_, close = tag(ns, name)
    return f"{open_}/>" if not inner else f"{open_}>{inner}{close}"


def text(value: str) -> str:
    return escape(str(value))


def href(path: str) -> str:
    return f"<d:href>{escape(path)}</d:href>"


def response(path: str, found: list[str], missing: list[tuple[str, str]]) -> str:
    """A resource's properties: those it has (200) and those it does not (404)."""
    parts = [f"<d:response>{href(path)}"]
    if found:
        parts.append(f"<d:propstat><d:prop>{''.join(found)}</d:prop><d:status>HTTP/1.1 200 OK</d:status></d:propstat>")
    if missing:
        names = "".join(prop(ns, name) for ns, name in missing)
        parts.append(f"<d:propstat><d:prop>{names}</d:prop><d:status>HTTP/1.1 404 Not Found</d:status></d:propstat>")
    parts.append("</d:response>")
    return "".join(parts)


STATUS = {200: "200 OK", 403: "403 Forbidden", 409: "409 Conflict", 424: "424 Failed Dependency"}


def patched(path: str, results: list[tuple[str, str, int, str]]) -> str:
    """A PROPPATCH's answer for one resource (RFC 4918 §9.2): each property (ns, name, status, the
    precondition it broke or "") grouped by status and precondition, in the order first named."""
    groups: dict[tuple[int, str], list[str]] = {}
    for ns, name, status, broke in results:
        groups.setdefault((status, broke), []).append(prop(ns, name))
    parts = [f"<d:response>{href(path)}"]
    for (status, broke), names in groups.items():
        said = f"<d:error>{prop(DAV, broke)}</d:error>" if broke else ""
        parts.append(
            f"<d:propstat><d:prop>{''.join(names)}</d:prop><d:status>HTTP/1.1 {STATUS[status]}</d:status>{said}</d:propstat>"
        )
    parts.append("</d:response>")
    return "".join(parts)


def gone(path: str, status: str = "404 Not Found") -> str:
    """A resource named in a report that is not there (any more)."""
    return f"<d:response>{href(path)}<d:status>HTTP/1.1 {status}</d:status></d:response>"


def multistatus(responses: list[str], after: str = "") -> bytes:
    body = f'<?xml version="1.0" encoding="utf-8"?>\n<d:multistatus {NAMESPACES}>{"".join(responses)}{after}</d:multistatus>'
    return body.encode("utf-8")


def error(ns: str, name: str, message: str = "") -> bytes:
    """The body of a refusal that names the rule it broke (a precondition, RFC 4918 §16); `message`,
    a sentence for the person, goes beside it in Kiboto's own element, which other clients pass over."""
    said = f'<k:message xmlns:k="{KIBOTO}">{escape(message)}</k:message>' if message else ""
    return f'<?xml version="1.0" encoding="utf-8"?>\n<d:error {NAMESPACES}>{prop(ns, name)}{said}</d:error>'.encode()


def error_href(ns: str, name: str, path: str) -> bytes:
    """A refusal naming the resource that is in the way (CalDAV no-uid-conflict, RFC 4791 §5.3.2.1)."""
    return (
        f'<?xml version="1.0" encoding="utf-8"?>\n<d:error {NAMESPACES}>{prop(ns, name, href(path))}</d:error>'.encode()
    )
