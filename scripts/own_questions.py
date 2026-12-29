"""Answers the questions of Kiboto's own installer in a virtual machine, over the serial line they are shown
on as text (kiboto/screen=ttyS2; docs/adr/0027-fast-os-install.md), as a person with a keyboard would:

    python3 own_questions.py <the serial line's socket> --disk <the end of its serial number, as shown> [--luks] [--until PAGE]

The password, and with --luks the passphrase on a second line, come on standard input and are typed twice. Every
step waits for its page and goes to a place by its words, so a page that lacks one stops the run. It prints the
page's headings and what the last page says is erased, never what was typed."""

import argparse
import re
import socket
import sys
import time

HEADS = {
    "own": "Kiboto did not make this install image",
    "language": "Which language do you speak?",
    "disk": "Where should Kiboto live?",
    "name": "Name it, and choose a password",
    "check": "Check this before it starts",
    "work": "Installing Kiboto",
    "done": "Kiboto is installed",
}
SETTLE_SECS = 1.5  # a key right after the page comes does not count


class Line:
    def __init__(self, path: str) -> None:
        self.socket = socket.socket(socket.AF_UNIX)
        self.socket.connect(path)
        self.socket.settimeout(0.3)
        self.got = ""
        self.asked = False  # about an image that somebody built

    def rows(self) -> list[str]:
        """The page as it stands: the program writes a whole one each time, from the top left."""
        try:
            while True:
                more = self.socket.recv(65536)
                if not more:
                    raise SystemExit("FAILED: the machine is gone")
                self.got = (self.got + more.decode("utf-8", "replace"))[-60000:]
        except TimeoutError:
            pass
        whole = [page for page in self.got.split("\x1b[H")[1:] if page.endswith("\x1b[J") or "\x1b[J" in page]
        return [re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", row) for row in whole[-1].split("\r\n")] if whole else []

    def asked_first(self, rows: list[str]) -> bool:
        """The check of the install stick ends at some moment, and an image that Kiboto did not publish is asked
        about then, before the next page: that is answered here, once."""
        if self.asked or HEADS["own"] not in " ".join(rows):
            return False
        self.asked = True
        print(f"           {HEADS['own']}: Install anyway", flush=True)
        time.sleep(SETTLE_SECS)
        self.press("Install anyway")
        time.sleep(SETTLE_SECS)
        return True

    def wait(self, words: str, secs: float) -> list[str]:
        end = time.monotonic() + secs
        while True:
            rows = self.rows()
            if words != HEADS["own"] and self.asked_first(rows):
                end = time.monotonic() + secs
                continue
            if words in " ".join(" ".join(rows).split()):
                return rows
            if time.monotonic() > end:
                raise SystemExit(
                    f"FAILED: not on the screen within {secs:.0f} s: {words}. It shows: "
                    # (what comes before the first page is plain text)
                    + " / ".join(
                        r.strip()
                        for r in rows or self.got[-600:].split("\r\n")
                        if r.strip() and "assword" not in r and "assphrase" not in r
                    )
                )
            time.sleep(0.3)

    def type(self, keys: str) -> None:
        for key in keys:
            self.socket.sendall(key.encode())
            time.sleep(0.02)

    def to(self, words: str) -> None:
        """Tab until the marked line has these words."""
        for _ in range(40):
            rows = self.rows()
            if self.asked_first(rows):
                continue
            marked = next((r for r in rows if r.startswith("> ")), "")
            if words in marked:
                return
            self.type("\t")
        raise SystemExit(f"FAILED: Tab does not lead to: {words}")

    def press(self, words: str) -> None:
        self.to(words)
        self.type("\r")


def answer(line: Line, disk: str, password: str, passphrase: str = "", until: str = "done", first: float = 600) -> None:
    """Through the pages up to `until`. `disk` is the end of its serial number, as the pages show it."""
    begun = time.monotonic()

    def page(name: str, secs: float) -> list[str]:
        rows = line.wait(HEADS[name], secs)
        print(f"  {time.monotonic() - begun:6.1f} s  {HEADS[name]}", flush=True)
        return rows

    page("language", first)
    if until == "language":
        return
    line.press("Next")
    page("disk", 30)
    line.wait(f"ends in {disk}", 60)
    if until == "disk":
        return
    for _ in range(24):  # by its own line, which can be the second of two
        rows = line.rows()
        marked = next((n for n, r in enumerate(rows) if r.startswith("> (")), -1)
        if marked >= 0:
            mine = rows[marked] + " ".join(r for r in rows[marked + 1 : marked + 3] if r.startswith("      "))
            if f"ends in {disk}" in " ".join(mine.split()):
                break
            line.type("\x1b[B")
        else:
            line.type("\t")
    else:
        raise SystemExit(f"FAILED: the disk that ends in {disk} can't be chosen")
    line.type("\r")
    if passphrase:
        line.press("[ ] Encrypt this disk")
        line.to("Passphrase")
        line.type(passphrase)
        line.to("Once more")
        line.type(passphrase)
    line.press("Next")
    page("name", 30)
    if until == "name":
        return
    line.to("Password")
    line.type(password)
    line.to("Once more")
    line.type(password)
    line.press("Next")
    rows = page("check", 30)
    gone = " ".join(" ".join(rows).split()).partition("***")[2].partition("***")[0].strip()
    print(f"           {gone}", flush=True)
    if f"ends in {disk}" not in gone:
        raise SystemExit("FAILED: the last page names another disk")
    if until == "check":
        return
    time.sleep(SETTLE_SECS)
    line.press("Erase this disk and install")
    page("work", 30)
    if until == "done":
        page("done", 3000)


def main() -> None:
    ask = argparse.ArgumentParser()
    ask.add_argument("socket")
    ask.add_argument("--disk", required=True)
    ask.add_argument("--luks", action="store_true")
    ask.add_argument("--until", choices=list(HEADS), default="done")
    ask.add_argument("--wait", type=float, default=600)
    a = ask.parse_args()
    typed = sys.stdin.read().splitlines()
    answer(Line(a.socket), a.disk, typed[0], typed[1] if a.luks else "", a.until, a.wait)


if __name__ == "__main__":
    main()
