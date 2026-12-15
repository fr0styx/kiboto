"""vCard 3.0 (RFC 2426) and 4.0 (RFC 6350) read by Kiboto itself, for phones' contacts (CardDAV, mkt-c).

    parse(body)      -> Card: the text as sent, its version, UID and name, its properties
    Card.values(n)   -> the unescaped values of one property (FN, EMAIL, TEL...), for addressbook-query

Kiboto keeps a contact as the exact text a phone or a computer sent, so whatever one client wrote
(Apple's item1.X-ABLabel groups, photos, X- properties, a 4.0 card from Thunderbird) comes back to
every other client unchanged; nothing is rewritten. This module only checks that the text is one
vCard Kiboto accepts:

- UTF-8 text, at most MAX_BYTES, MAX_LINES lines and MAX_PROPS properties;
- exactly one BEGIN:VCARD ... END:VCARD, nothing nested (vCard 4.0 has no nesting; 3.0's AGENT is a
  value, escaped on one line), VERSION 3.0 or 4.0 (CardDAV, RFC 6352 §5.1, needs 3.0 or later) and a
  UID (RFC 6352 §5.1);
- every line a property: an optional group, a name of letters, digits and dashes, parameters with
  balanced quotes, a colon, and no control characters but tabs;
- a photo, logo, sound or key (inline data) at most MAX_PHOTO characters, so one contact can't fill
  the system disk.

The scan is one left-to-right pass per line with no regular expressions, so a hostile body costs
time in proportion to its length.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from backend.services import ical

MAX_BYTES = 1024 * 1024
MAX_LINES = 20_000
MAX_PROPS = 2_000
MAX_PHOTO = 512 * 1024
MAX_UID = 1024
VERSIONS = ("3.0", "4.0")
INLINE = ("PHOTO", "LOGO", "SOUND", "KEY")


class VCardError(ValueError):
    """The text is not a vCard Kiboto keeps. `size` when only its size (a photo) is the reason."""

    def __init__(self, message: str, size: bool = False):
        super().__init__(message)
        self.size = size


@dataclass
class Prop:
    group: str
    name: str
    params: str  # the parameters as written (";TYPE=HOME;PREF=1"), kept for param-filter
    value: str

    def param_values(self, name: str) -> list[str]:
        """The values of one parameter, upper-cased name, any case of value; 3.0's bare TYPE too."""
        out: list[str] = []
        for part in _split_outside_quotes(self.params, ";"):
            if not part:
                continue
            key, sep, value = part.partition("=")
            if not sep:  # TEL;HOME;VOICE: an old bare type
                key, value = "TYPE", key
            if key.upper() == name.upper():
                out += [v.strip('"') for v in _split_outside_quotes(value, ",")]
        return out


@dataclass
class Card:
    text: str
    version: str
    uid: str
    props: list[Prop] = field(default_factory=list)

    def values(self, name: str) -> list[str]:
        name = name.upper()
        return [ical.unescape(p.value) for p in self.props if p.name == name]

    def props_named(self, name: str) -> list[Prop]:
        name = name.upper()
        return [p for p in self.props if p.name == name]

    @property
    def name(self) -> str:
        found = self.values("FN")
        return found[0] if found else ""


def _split_outside_quotes(text: str, sep: str) -> list[str]:
    parts, cur, quoted = [], [], False
    for ch in text:
        if ch == '"':
            quoted = not quoted
        if ch == sep and not quoted:
            parts.append("".join(cur))
            cur = []
        else:
            cur.append(ch)
    parts.append("".join(cur))
    return parts


def _is_name(name: str) -> bool:
    return bool(name) and all(c.isascii() and (c.isalnum() or c == "-") for c in name)


def parse_line(line: str) -> Prop:
    """group "." name *(";" param) ":" value. Raises VCardError on a malformed line."""
    if any((ord(c) < 32 and c != "\t") or ord(c) == 127 for c in line):
        raise VCardError("a line holds a control character")
    i, n, quoted = 0, len(line), False
    while i < n:
        ch = line[i]
        if ch == '"':
            quoted = not quoted
        elif ch == ":" and not quoted:
            break
        i += 1
    if i >= n:
        raise VCardError("a line is not a contact property")
    head, value = line[:i], line[i + 1 :]
    name_part, _, params = head.partition(";")
    group, dot, name = name_part.rpartition(".")
    if not _is_name(name) or (dot and not _is_name(group)):
        raise VCardError("a property name is malformed")
    if params and any(not p or (p.count('"') % 2) for p in _split_outside_quotes(params, ";")):
        raise VCardError("a property parameter is malformed")
    return Prop(group, name.upper(), (";" + params) if params else "", value)


def _text(body: bytes | str) -> str:
    if isinstance(body, str):
        body = body.encode("utf-8")
    if len(body) > MAX_BYTES:
        raise VCardError("the contact is too large", size=True)
    if body.startswith(b"\xef\xbb\xbf"):
        body = body[3:]
    try:
        return body.decode("utf-8")
    except UnicodeDecodeError as e:
        raise VCardError("the contact is not UTF-8 text") from e


def parse(body: bytes | str) -> Card:
    """The one vCard in `body`, checked; its text is kept exactly as sent."""
    text = _text(body)
    if max(text.count("\n"), text.count("\r")) > MAX_LINES:
        raise VCardError("the contact has too many lines")
    lines = ical.unfold(text)
    if not lines or lines[0].upper() != "BEGIN:VCARD":
        raise VCardError("no contact in the text")
    if lines[-1].upper() != "END:VCARD":
        raise VCardError("the contact is not closed")
    inner = lines[1:-1]
    if len(inner) > MAX_PROPS:
        raise VCardError("the contact has too many properties")
    props = []
    for line in inner:
        upper = line.upper()
        if upper.startswith(("BEGIN:", "END:")):
            raise VCardError("only one contact, with nothing inside it")
        prop = parse_line(line)
        if prop.name in INLINE and len(prop.value) > MAX_PHOTO:
            raise VCardError("a photo is too large", size=True)
        props.append(prop)
    versions = [p.value.strip() for p in props if p.name == "VERSION"]
    if len(versions) != 1 or versions[0] not in VERSIONS:
        raise VCardError("only vCard 3.0 and 4.0 are kept")
    uids = [p.value.strip() for p in props if p.name == "UID"]
    if len(uids) != 1 or not 0 < len(uids[0]) <= MAX_UID:
        raise VCardError("a contact needs one UID")
    return Card(text, versions[0], uids[0], props)
