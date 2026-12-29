"""What the diagnostics file, the service log and "Services that failed" hide, and what they leave alone."""

import time

import pytest

from backend.logging_config import sanitize_string
from backend.services import host_failed_units, host_services

SECRET = "Hunter2 is-long"
WORD = "Hunter2-is-long"
JWT = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.c2lnbmF0dXJl"

HIDDEN = [
    ('{"password": "%s", "user": "sam"}', SECRET),
    ("{'client_secret': '%s', 'user': 'sam'}", SECRET),
    ('msg="sent {\\"password\\": \\"%s\\", \\"user\\": \\"sam\\"}"', SECRET),
    ('{"password": "a \\" %s", "user": "sam"}', SECRET),
    ('"api_key" => "%s"', SECRET),
    ('{"access_token": "%s and then the line was cut', SECRET),
    ('password="%s" user=sam', SECRET),
    ('msg="Enter password:" password="%s"', SECRET),
    ("passphrase: %s", "correct horse battery staple"),
    ("passphrase=%s user=sam", WORD),
    ("Cookie: theme=dark; sid=%s", WORD),
    ("set-cookie: kiboto_session=%s; Path=/", WORD),
    ("bad kiboto_session=%s from 192.0.2.7", "0123456789abcdef0123456789abcdef"),
    ("session %s refused", JWT),
    ("remote said: %s", "ghp_0123456789abcdefghijklmnopqrstuvwxyz"),
    ("remote said: %s", "github_pat_11ABCDEFG0123456789_abcdefghijklmnop"),
    ('token = {"access_token":"%s","token_type":"Bearer","expiry":"2026-12-28"}', "ya29.a0Example"),
    ('token = {"access_token":"x","refresh_token":"%s","expiry":"2026-12-28"}', "1//0gExample"),
    ("sam : USER=root ; COMMAND=/usr/bin/mysql -u root -p%s db", WORD),
    ("COMMAND=/usr/bin/mariadb-dump -p%s db", WORD),
    ("COMMAND=/usr/bin/sshpass -p %s ssh nas", WORD),
    ("COMMAND=/usr/bin/curl -s -u sam:%s https://example.org/x", WORD),
    ("COMMAND=/usr/bin/curl --user sam:%s https://example.org/x", WORD),
    ("COMMAND=/usr/bin/smbclient //nas/x -U sam%%%s", WORD),
    ("COMMAND=/usr/bin/docker login -u sam -p %s", WORD),
    ("COMMAND=/usr/bin/tool --admin-password %s --now", WORD),
    ("ran ['tool', '--password', '%s', 'go']", SECRET),
    ("COMMAND=/usr/bin/rclone obscure %s", WORD),
    ("--password %s", WORD),
    ("https://example.org/cb?u=https://i&key=%s", WORD),
    ("token: uid=%s", WORD),
    ("bypassword=%s", WORD),
    ("key -----BEGIN RSA-PSS PRIVATE KEY-----\n%s\n-----END RSA-PSS PRIVATE KEY-----", WORD),
    ("key -----BEGIN PRIVATE KEY-----\n%s\n-----BEGIN PRIVATE KEY-----\nx\n-----END PRIVATE KEY-----", WORD),
    ("COMMAND=/usr/bin/net ads join -U sam%%%s", WORD),
    ("COMMAND=/usr/sbin/useradd -p %s sam", WORD),
    ("COMMAND=/usr/bin/env MYSQL_PWD=%s mysql", WORD),
    ('COMMAND=/usr/bin/curl -H "Authorization: token %s" https://example.org', WORD),
]


@pytest.mark.parametrize(("line", "secret"), HIDDEN)
def test_a_secret_is_hidden_and_the_line_still_says_what_happened(line, secret):
    text = sanitize_string(line % secret)
    assert "REDACTED" in text
    for part in secret.split():
        assert part not in text
    assert text[:3] == (line % secret)[:3]
    assert sanitize_string(text) == text  # a second look changes nothing


@pytest.mark.parametrize(
    "line",
    [
        "Speculative Store Bypass: Mitigation: Speculative Store Bypass disabled via prctl",
        "chdir_current_service: failed: Permission denied. Current token: uid=1000, gid=100, 3 groups: 100 4 27",
        "3 tests passed: 2 of them new",
        '{"passed": "yes", "tokens": 55, "max_tokens": 4096, "author": "Sam"}',
        "Cookie: 200 g of flour, 1 egg",
        "TCP: request_sock_TCP: Possible SYN flooding on port 443. Sending cookies.",
        "sam : TTY=pts/0 ; PWD=/root ; USER=root ; COMMAND=/usr/bin/tar -pxf a.tar",
        "COMMAND=/usr/bin/docker run -p 8080:80 web",
        "COMMAND=/usr/bin/mysql -u root -p db",
        "COMMAND=/usr/bin/net ads info -U sam",
        "COMMAND=/usr/bin/restic --password-file /root/key snapshots",
        "/mnt/storage/homes/sam/Letter to the bank.pdf could not be read",
        "Accepted publickey for sam from 192.0.2.7 port 50122 ssh2: ED25519 SHA256:abcdefabcdefabcdefabcdef",
    ],
)
def test_an_ordinary_line_is_left_alone(line):
    assert sanitize_string(line) == line


def test_the_user_of_a_command_and_the_rest_of_a_setting_stay_readable():
    assert sanitize_string("curl -u sam:x1 https://example.org") == "curl -u sam:[REDACTED] https://example.org"
    assert sanitize_string('token = {"access_token":"ya29.x","expiry":"2026-12-28"}') == (
        'token = {"access_token":"[REDACTED]","expiry":"2026-12-28"}'
    )


@pytest.mark.parametrize(
    "piece",
    [
        "a",
        "_key",
        "http://a/",
        "-----BEGIN PRIVATE KEY-----",
        'password:"',
        "passphrase:",
        "eyJaaaaaa.",
        "eyJ-",
        "-----BEGIN A PRIVATE KEY-----\n",
        "--a-",
        "curl -u a:",
        "authorization: token ",
        "x_pwd=",
        "net ads -U a%",
        "useradd -p ",
    ],
)
def test_a_line_made_to_be_slow_is_not(piece):
    """Anyone who can sign in over SSH can put a line in the log; a slow pattern would hold the root service."""
    line = piece * (150_000 // len(piece)) + "\x01"
    began = time.perf_counter()
    sanitize_string(line)
    assert time.perf_counter() - began < 3  # a third of a second; it was minutes for some of these


def _journal(line):
    return lambda cmd: (
        0,
        f"2026-12-28T10:00:00+00:00 nas app[1]: {line}\n" if cmd[0].endswith("journalctl") else "[]",
        "",
    )


def test_the_log_of_a_service_hides_secrets_before_it_leaves_the_root_service():
    lines = host_services.service_logs_here("docker", do=_journal('{"password": "Hunter2 is-long"}'))["lines"]
    assert len(lines) == 1 and "Hunter2" not in lines[0] and "is-long" not in lines[0]


def test_a_secret_over_several_lines_is_hidden_in_both_logs():
    key = "-----BEGIN PRIVATE KEY-----\nHunter2abc\nHunter2def\n-----END PRIVATE KEY-----"
    split = '{"password":\n  "Hunter2 is-long"}'
    for text in (key, split):
        lines = host_services.service_logs_here("docker", do=_journal(text))["lines"]
        assert lines and "Hunter2" not in " ".join(lines)
        errors = host_failed_units.get_failed_units_here(do=_journal(text))["boot_errors"]
        assert errors and "Hunter2" not in " ".join(errors)


def test_two_lines_with_begin_hide_nothing_that_happened_in_between():
    """SSH writes the name a stranger tries: with two of them the sign-ins between were gone from the page."""
    text = "\n".join(
        "2026-12-28T10:00:00+00:00 nas " + line
        for line in (
            "sshd[1]: Invalid user -----BEGIN A PRIVATE KEY----- from 198.51.100.7",
            "sshd[2]: Accepted password for sam from 192.0.2.7",
            "kernel: I/O error, dev sda, sector 5",
            "sshd[3]: Invalid user -----BEGIN x from 198.51.100.7",
            "sshd[4]: -----BEGIN PRIVATE KEY-----",
            "sshd[4]: Hunter2abcdefghijklmnopqrstuvwxyz",
            "sshd[4]: Hunter2short=",
            "sshd[4]: -----END PRIVATE KEY-----",
        )
    )
    do = lambda cmd: (0, text if cmd[0].endswith("journalctl") else "[]", "")  # noqa: E731
    logs = host_services.service_logs_here("docker", do=do)["lines"]
    errors = host_failed_units.get_failed_units_here(do=do)["boot_errors"]
    for shown in ("\n".join(logs), "\n".join(errors)):
        assert "Accepted password for sam" in shown and "I/O error, dev sda" in shown
        assert "Hunter2" not in shown


def test_a_question_for_a_passphrase_leaves_the_next_line_alone():
    text = "Enter passphrase:\n2026-12-28T10:00:00 nas kernel: I/O error, dev sda"
    assert sanitize_string(text) == text
    assert "Hunter2" not in sanitize_string("passphrase: Hunter2 is long\nnext")


def test_an_error_of_the_log_reader_hides_secrets_too():
    with pytest.raises(RuntimeError) as failed:
        host_services.service_logs_here("docker", do=lambda _cmd: (1, "", "refused: password=Hunter2"))
    assert "Hunter2" not in str(failed.value)


def test_services_that_failed_hide_secrets_also_where_the_line_is_cut():
    got = host_failed_units.get_failed_units_here(do=_journal("curl -u sam:Hunter2-is-long https://example.org"))
    assert "Hunter2" not in got["boot_errors"][0]
    far = "x" * 180 + ' "password": "Hunter2 is-long ' + "y" * 200 + '"'
    got = host_failed_units.get_failed_units_here(do=_journal(far))
    assert "Hunter2" not in got["boot_errors"][0] and len(got["boot_errors"][0]) <= 260
