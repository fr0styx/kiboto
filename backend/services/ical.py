"""iCalendar (RFC 5545) read and written by Kiboto itself, without an outside library (CalDAV plan, step 0).

    parse(text)        -> Component tree: VCALENDAR > VEVENT / VTODO > VALARM, VTIMEZONE > STANDARD / DAYLIGHT
    serialize(comp)    -> text with CRLF line ends, folded at 75 octets

Every property line keeps the text it was read from, so a parse followed by a serialize changes nothing a
client wrote: X- properties from Apple, Mozilla and Google, ATTENDEE and ORGANIZER with all their
parameters, and properties Kiboto does not know stay as they were. Only the folding is made again, at 75
octets, never inside a multi-byte character.

Parsing is a single left-to-right scan with no regular expressions, so a hostile body costs time in
proportion to its length. One calendar object (what a phone sends for one event) may hold at most
MAX_BYTES, MAX_LINES lines, MAX_PROPS properties per component and MAX_DEPTH nested components; a
subscribed feed (a whole calendar) gets the larger FEED_LIMITS.
"""

from __future__ import annotations

from dataclasses import dataclass, field

MAX_BYTES = 256 * 1024
MAX_LINES = 5000
MAX_PROPS = 500
MAX_DEPTH = 3
MAX_UID = 1024
FOLD_OCTETS = 75


@dataclass(frozen=True)
class Limits:
    max_bytes: int = MAX_BYTES
    max_lines: int = MAX_LINES
    max_props: int = MAX_PROPS
    max_depth: int = MAX_DEPTH


OBJECT_LIMITS = Limits()
# a subscribed calendar is many events in one body (safe_fetch reads at most 10 MB of it)
FEED_LIMITS = Limits(max_bytes=10 * 1024 * 1024, max_lines=250_000)


class ICalError(ValueError):
    """The text is not a calendar Kiboto accepts (malformed, or over a limit)."""


@dataclass
class Property:
    name: str
    value: str = ""
    params: list[tuple[str, list[str]]] = field(default_factory=list)
    raw: str | None = None  # the unfolded line as read; written back unchanged

    def param(self, name: str) -> str | None:
        name = name.upper()
        for key, values in self.params:
            if key == name:
                return values[0] if values else ""
        return None

    @property
    def text(self) -> str:
        """The value as TEXT, unescaped."""
        return unescape(self.value)

    def line(self) -> str:
        if self.raw is not None:
            return self.raw
        out = [self.name]
        for key, values in self.params:
            out.append(";" + key + "=" + ",".join(_param_value(v) for v in values))
        return "".join(out) + ":" + self.value


@dataclass
class Component:
    name: str
    props: list[Property] = field(default_factory=list)
    children: list[Component] = field(default_factory=list)

    def get(self, name: str) -> Property | None:
        name = name.upper()
        return next((p for p in self.props if p.name == name), None)

    def all(self, name: str) -> list[Property]:
        name = name.upper()
        return [p for p in self.props if p.name == name]

    def value(self, name: str, default: str = "") -> str:
        prop = self.get(name)
        return prop.value if prop else default

    def text(self, name: str, default: str = "") -> str:
        prop = self.get(name)
        return prop.text if prop else default

    def subs(self, name: str) -> list[Component]:
        name = name.upper()
        return [c for c in self.children if c.name == name]

    def add(self, name: str, value: str, params: list[tuple[str, list[str]]] | None = None) -> Property:
        prop = Property(name.upper(), value, list(params or []))
        self.props.append(prop)
        return prop

    def add_text(self, name: str, text: str, params: list[tuple[str, list[str]]] | None = None) -> Property:
        return self.add(name, escape(text), params)


# --- TEXT escaping (RFC 5545 §3.3.11) -----------------------------------------------------------


def escape(text: str) -> str:
    out = []
    for ch in str(text):
        if ch == "\\":
            out.append("\\\\")
        elif ch in ";,":
            out.append("\\" + ch)
        elif ch == "\n":
            out.append("\\n")
        elif ch == "\r":
            continue
        else:
            out.append(ch)
    return "".join(out)


def unescape(value: str) -> str:
    out = []
    i, n = 0, len(value)
    while i < n:
        ch = value[i]
        if ch == "\\" and i + 1 < n:
            nxt = value[i + 1]
            out.append("\n" if nxt in "nN" else nxt)
            i += 2
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def split_list(value: str) -> list[str]:
    """A list value (CATEGORIES, EXDATE) split at commas that are not escaped."""
    parts, cur = [], []
    i, n = 0, len(value)
    while i < n:
        ch = value[i]
        if ch == "\\" and i + 1 < n:
            cur.append(value[i : i + 2])
            i += 2
            continue
        if ch == ",":
            parts.append("".join(cur))
            cur = []
        else:
            cur.append(ch)
        i += 1
    parts.append("".join(cur))
    return parts


def _param_value(value: str) -> str:
    value = value.replace('"', "'")  # a parameter value can't hold a double quote
    return f'"{value}"' if any(c in value for c in ":;,") else value


# --- folding -------------------------------------------------------------------------------------


def fold(line: str) -> str:
    """One content line folded so no physical line exceeds 75 octets (UTF-8), never inside a character."""
    if len(line.encode("utf-8")) <= FOLD_OCTETS:
        return line
    chunks, cur, size, limit = [], [], 0, FOLD_OCTETS
    for ch in line:
        width = len(ch.encode("utf-8"))
        if size + width > limit:
            chunks.append("".join(cur))
            cur, size, limit = [], 0, FOLD_OCTETS - 1  # continuation lines start with a space
        cur.append(ch)
        size += width
    chunks.append("".join(cur))
    return "\r\n ".join(chunks)


def unfold(text: str) -> list[str]:
    """Logical lines: physical lines joined where the next starts with a space or a tab."""
    lines: list[str] = []
    for physical in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        if physical[:1] in (" ", "\t") and lines:
            lines[-1] += physical[1:]
        elif physical:
            lines.append(physical)
    return lines


# --- content lines -------------------------------------------------------------------------------


def _is_name(name: str) -> bool:
    return bool(name) and all(c.isascii() and (c.isalnum() or c == "-") for c in name)


def parse_line(line: str) -> Property:
    """name *(";" param) ":" value, scanned once. Raises ICalError on a malformed line."""
    n = len(line)
    i = 0
    while i < n and line[i] not in ";:":
        i += 1
    name = line[:i]
    if not _is_name(name) or i >= n:
        raise ICalError("a line is not a calendar property")
    params: list[tuple[str, list[str]]] = []
    while line[i] == ";":
        i += 1
        start = i
        while i < n and line[i] not in "=;:":
            i += 1
        key = line[start:i]
        if not _is_name(key) or i >= n or line[i] != "=":
            raise ICalError("a property parameter is malformed")
        i += 1
        values: list[str] = []
        while True:
            if i < n and line[i] == '"':
                end = line.find('"', i + 1)
                if end < 0:
                    raise ICalError("a quoted parameter is not closed")
                values.append(line[i + 1 : end])
                i = end + 1
            else:
                start = i
                while i < n and line[i] not in ",;:":
                    i += 1
                values.append(line[start:i])
            if i < n and line[i] == ",":
                i += 1
                continue
            break
        if i >= n:
            raise ICalError("a property has no value")
        params.append((key.upper(), values))
    return Property(name.upper(), line[i + 1 :], params, raw=line)


def valid_uid(uid: str) -> bool:
    return 0 < len(uid) <= MAX_UID and not any(ord(c) < 32 or ord(c) == 127 for c in uid)


def parse(text: str | bytes, limits: Limits = OBJECT_LIMITS, lenient: bool = False) -> Component:
    """The calendar in `text` as a component tree (its VCALENDAR).

    Over a limit always raises ICalError. A malformed line raises too, unless `lenient` (subscribed
    feeds from the internet, which often carry a stray line): then that line is left out.
    """
    if isinstance(text, bytes):
        if len(text) > limits.max_bytes:
            raise ICalError("the calendar is too large")
        text = text.decode("utf-8", errors="replace")
    elif len(text) > limits.max_bytes or len(text.encode("utf-8")) > limits.max_bytes:
        raise ICalError("the calendar is too large")
    if max(text.count("\n"), text.count("\r")) > limits.max_lines:
        raise ICalError("the calendar has too many lines")
    stack: list[Component] = []
    root: Component | None = None
    for line in unfold(text):
        upper = line.upper()
        if upper.startswith("BEGIN:"):
            comp = Component(upper[6:].strip())
            if not _is_name(comp.name):
                raise ICalError("a component has no valid name")
            if len(stack) >= limits.max_depth:
                raise ICalError("components are nested too deep")
            if stack:
                stack[-1].children.append(comp)
            elif root is None:
                root = comp
            else:
                break  # only the first calendar of a body is read
            stack.append(comp)
            continue
        if upper.startswith("END:"):
            if not stack or stack[-1].name != upper[4:].strip():
                if lenient:
                    continue
                raise ICalError("a component ends that was not open")
            stack.pop()
            if not stack:
                break
            continue
        if not stack:
            continue  # text around the calendar
        try:
            prop = parse_line(line)
        except ICalError:
            if lenient:
                continue
            raise
        if len(stack[-1].props) >= limits.max_props:
            raise ICalError("a component has too many properties")
        stack[-1].props.append(prop)
    if root is None or root.name != "VCALENDAR":
        raise ICalError("no calendar in the text")
    if stack and not lenient:
        raise ICalError("the calendar is not closed")
    for comp in root.children:
        uid = comp.get("UID")
        if uid is not None and not valid_uid(uid.value) and not lenient:
            raise ICalError("an event's UID is too long or holds control characters")
    return root


def serialize(comp: Component) -> str:
    """The component as iCalendar text: CRLF line ends, each line folded at 75 octets."""
    out: list[str] = []
    _write(comp, out)
    return "".join(fold(line) + "\r\n" for line in out)


def _write(comp: Component, out: list[str]) -> None:
    out.append("BEGIN:" + comp.name)
    out.extend(p.line() for p in comp.props)
    for child in comp.children:
        _write(child, out)
    out.append("END:" + comp.name)
