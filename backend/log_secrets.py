"""Secrets inside a line of text that a name and a plain value do not give away: quoted values with
blanks in them, JSON (also JSON inside JSON), passphrases, cookies, signed tokens, and passwords
typed as an argument of a program that is known to take one there.

Used by logging_config.sanitize_string, so the diagnostics file and the logs on the page share it.
A line may come from anyone who can make a program write one, so every pattern reads it once:
no pattern may take longer than the line is long."""

from __future__ import annotations

import re

HIDDEN = "[REDACTED]"

# "bypass" and "compass" are no password; "passed" and "tokens" are ruled out by the letter after them
_NAME = (
    r"(?:pass(?:word|wd|phrase|code)|(?<!by)(?<!com)pass|secret|token|credentials?|authorization|(?<![a-z])auth|jwt|psk|otp"
    r"|cookie|(?:api|private|secret|access|encryption|master|recovery|shared|signing|session)[_-]?key)(?![a-z])"
)
_ANY_NAME = re.compile("pass|secret|token|cred|auth|jwt|psk|otp|cookie|key")  # a quick look, for small letters
# a quote as it is written in this line: " or ', or \" when the JSON stands inside a string
_QUOTE = r"\\*[\"']"


def _until(group: str) -> str:
    """Up to the quote that ends what `group` began, or to the end of a line that was cut off."""
    return rf"(?!{group})(?:(?!(?<!\\){group})[^\r\n])+(?:{group}|(?=[\r\n])|\Z)"


# {"password": "a b", "access_token": "..."}; {'token': '...'}; {\"password\": \"...\"}
_JSON = re.compile(rf"({_NAME}[\w.-]{{0,24}}{_QUOTE}\s{{0,8}}(?::|=>)\s{{0,8}})({_QUOTE}){_until(chr(92) + '2')}", re.I)
_JSON_NUMBER = re.compile(
    rf"((?:pass(?:word|wd|phrase|code)|(?<!by)(?<!com)(?:pass|otp)){_QUOTE}\s{{0,8}}:\s{{0,8}})-?\d+", re.I
)
# password="a b": a quote with a blank behind it closes something else (msg="Enter password:" user="sam")
_QUOTED = re.compile(rf"({_NAME}\s{{0,8}}[:=]\s{{0,8}})({_QUOTE})(?![\s,;}}\])]){_until(chr(92) + '2')}", re.I)
# people use several words for one, so all of the line
_PASSPHRASE = re.compile(r"(passphrase[ \t]{0,8}:[ \t]{0,8})(?![\s\"'\\])[^\r\n]+", re.I)
_PASSPHRASE_SET = re.compile(r"(passphrase=)(?![\"'\\])[^\s&,]+", re.I)
_COOKIE_HEADER = re.compile(r"((?:set-)?cookie:\s{0,8})(?=[\w.$-]{1,64}=)[^\r\n]+", re.I)
_COOKIE_NAMED = re.compile(
    r"((?:(?<=[a-z0-9])_session|session_?id|phpsessid|connect\.sid|kiboto_portal|kb_sso_state)=)[\w%.~+/:-]{16,}", re.I
)
# "Basic" and "Bearer" are seen in logging_config
_HEADER = re.compile(r"(authorization:\s{0,8}(?:token|api-?key|negotiate|ntlm)\s{1,8})[^\s\"']+", re.I)
_PWD_SET = re.compile(r"((?<=[a-z0-9])_pwd=)[^\s\"',;&]+", re.I)  # MYSQL_PWD=..., not sudo's PWD=/root
_JWT = re.compile(r"(?<![\w-])eyJ[\w-]{6,}\.[\w-]+(?:\.[\w-]*){1,3}")
_GITHUB = re.compile(r"\b(gh[pousr]_|github_pat_)[A-Za-z0-9_][\w.-]{19,}")

# --password x; '--password', 'x' (a list of arguments). "=x" is seen by the name and value patterns
_OPTION = re.compile(
    r"(--(?:[a-z0-9]{1,20}-){0,3}(?:pass(?:word|wd|phrase)?|token|secret|(?:api|access|secret|private)-key)"
    r"(?:\\*[\"'],?)?\s{1,8})(?!-)(?:(\\*[\"'])" + _until(r"\2") + r"|[^\s\"']+)",
    re.I,
)
_VALUE = r"(?:\"[^\"]*(?:\"|$)|'[^']*(?:'|$)|\S+)"
_ARGUMENTS: tuple[tuple[str, re.Pattern[str], re.Pattern[str]], ...] = tuple(
    (word, re.compile(program), re.compile(argument))
    for word, program, argument in (
        # only what is joined to -p is a password for these
        ("mysql", r"\bmysql\w*\b", rf"((?<!\S)-p)(?=\S){_VALUE}"),
        ("mariadb", r"\bmariadb[\w-]*", rf"((?<!\S)-p)(?=\S){_VALUE}"),
        ("sshpass", r"\bsshpass\b", rf"((?<!\S)-p\s{{0,8}}){_VALUE}"),
        (
            "curl",
            r"\bcurl\b",
            r"((?<!\S)(?:-[A-Za-z#]{0,8}[uU]|--(?:proxy-)?user)[\s=]{0,8}[\"']?[^\s:\"']{1,128}:)[^\s\"']+",
        ),
        (
            "smb",
            r"\bsmb(?:client|get|cacls|tree)\b",
            r"((?<!\S)(?:-U|--user)[\s=]{0,8}[\"']?[^\s%\"']{1,128}%)[^\s\"']+",
        ),
        ("rpcclient", r"\brpcclient\b", r"((?<!\S)(?:-U|--user)[\s=]{0,8}[\"']?[^\s%\"']{1,128}%)[^\s\"']+"),
        ("net", r"\bnet\s{1,8}(?:ads|rpc)\b", r"((?<!\S)(?:-U|--user)[\s=]{0,8}[\"']?[^\s%\"']{1,128}%)[^\s\"']+"),
        ("user", r"\buser(?:add|mod)\b", rf"((?<!\S)-p\s{{0,8}}){_VALUE}"),
        ("redis-cli", r"\bredis-cli\b", rf"((?<!\S)-a\s{{1,8}}){_VALUE}"),
        ("7z", r"\b7z[az]?\b", rf"((?<!\S)-p)(?=\S){_VALUE}"),
        ("zip", r"\b(?:un)?zip\b", rf"((?<!\S)-P\s{{0,8}}){_VALUE}"),
        ("ldap", r"\bldap[a-z]{2,12}\b", rf"((?<!\S)-w\s{{0,8}}){_VALUE}"),
        ("login", r"\b(?:docker|podman|nerdctl)\s+login\b", rf"((?<!\S)-p\s{{0,8}}){_VALUE}"),
        ("openssl", r"\bopenssl\b", rf"(\bpass:){_VALUE}"),
        ("rclone", r"\brclone\s+obscure\s", rf"(\A\s{{0,8}}){_VALUE}"),
        ("wpa_passphrase", r"\bwpa_passphrase\s+", rf"(\A{_VALUE}\s{{1,8}}){_VALUE}"),
    )
)
_GITHUB_STARTS = ("ghp_", "gho_", "ghu_", "ghs_", "ghr_", "github_pat_")


_KEY_ROW = re.compile(r"[A-Za-z0-9+/=]{24}")


def key_block(found: re.Match[str]) -> str:
    """What stands for a private key in a log: the key is gone, ordinary lines between its two ends stay.
    Anyone can make a program write "-----BEGIN" twice, and must not hide with it what happened in between.
    A line is ordinary when its message has a blank in it and nothing as long as a row of a key."""
    kept = [
        line
        for line in found[0].split("\n")[1:-1]
        if " " in (line.partition(": ")[2] or line).strip() and not _KEY_ROW.search(line)
    ]
    return "\n".join(["[REDACTED_PRIVATE_KEY_BLOCK]", *kept, ""] if kept else ["[REDACTED_PRIVATE_KEY_BLOCK]"])


def _typed(line: str, low: str) -> str:
    """Passwords given to a program that takes one exactly there (sudo writes whole command lines)."""
    if "--" in line:
        line = _OPTION.sub(lambda m: m[1] + (m[2] or "") + HIDDEN + (m[2] or ""), line)
    for word, program, argument in _ARGUMENTS:
        if word not in low:
            continue
        found = program.search(line)
        if found:
            line = line[: found.end()] + argument.sub(lambda m: m[1] + HIDDEN, line[found.end() :])
    return line


# what a line has in it somewhere, in small letters, when sanitize_string could find anything to hide there
_SIGNS = (
    *("pass", "secret", "token", "cred", "auth", "jwt", "psk", "otp", "cookie", "key", "bearer", "basic", "cert"),
    *("claim", "webhook", "sess", "sid=", "_portal=", "_state=", "://", "eyj", "gho_", "ghp_", "ghr_", "ghs_"),
    *("ghu_", "github_pat", "akia", "abia", "acca", "asia", "bot", "zat_", "$argon2", "$2", "$6", "obscure", "_pwd="),
    *("ads", "rpc", "useradd", "usermod"),  # what "net" and "user" below stand for, which are in every other line
    *(word for word, _program, _argument in _ARGUMENTS if word not in ("net", "user")),
)


_WAITS = re.compile(rf"{_NAME}[\w.-]{{0,24}}(?:{_QUOTE})?\s{{0,8}}(?::|=>?)\s{{0,8}}\Z", re.I)


def waits_for_value(line: str) -> bool:
    """Whether a line ends with a secret's name, so that the next line is its value."""
    return _WAITS.search(line[-120:]) is not None


def may_hold(text: str) -> bool:
    """Whether there could be a secret in it: a quick look, right far more often than needed, never wrong
    the other way (a test holds it against everything the mask is tried with)."""
    low = text.lower()
    return any(sign in low for sign in _SIGNS)


def hide(text: str) -> str:
    """The text with those secrets replaced. Most lines hold none: each pattern waits for its own sign."""
    low = text.lower()
    if ('"' in text or "'" in text) and _ANY_NAME.search(low):
        text = _JSON.sub(r"\1\2" + HIDDEN + r"\2", text)
        text = _JSON_NUMBER.sub(r"\1" + HIDDEN, text)
        text = _QUOTED.sub(r"\1\2" + HIDDEN + r"\2", text)
    if "passphrase" in low:
        text = _PASSPHRASE.sub(r"\1" + HIDDEN, text)
        text = _PASSPHRASE_SET.sub(r"\1" + HIDDEN, text)
    if "cookie:" in low:
        text = _COOKIE_HEADER.sub(r"\1" + HIDDEN, text)
    if "authorization:" in low:
        text = _HEADER.sub(r"\1" + HIDDEN, text)
    if "_pwd=" in low:
        text = _PWD_SET.sub(r"\1" + HIDDEN, text)
    if "=" in text:
        text = _COOKIE_NAMED.sub(r"\1" + HIDDEN, text)
    if "eyJ" in text:
        text = _JWT.sub(HIDDEN, text)
    if any(start in text for start in _GITHUB_STARTS):
        text = _GITHUB.sub(r"\1" + HIDDEN, text)
    if " -" not in text and "--" not in text and "pass" not in low and "obscure" not in low:
        return text
    return "\n".join(_typed(line, line.lower()) for line in text.split("\n"))
