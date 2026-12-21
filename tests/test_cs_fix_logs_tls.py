"""Code scanning fixes (4 Dec): file and folder names reach the log on one line, and the TLS
connections Kiboto opens never allow anything older than TLS 1.2."""

import logging
import socket
import ssl
import threading

import pytest

from backend.services import app_access, cast_chromecast, media_sidecars


class _Ctx:
    """Records the TLS contexts a function makes."""

    def __init__(self, monkeypatch, name):
        self.made = []
        real = getattr(ssl, name)

        def make(*a, **k):
            ctx = real(*a, **k)
            self.made.append(ctx)
            return ctx

        monkeypatch.setattr(ssl, name, make)


def _not_http_server():
    """A local port that answers neither HTTP nor TLS: it sends five bytes and closes."""
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(4)

    def serve():
        for _ in range(2):
            try:
                c, _ = srv.accept()
            except OSError:
                return
            try:
                c.sendall(b"xxxxx")
            finally:
                c.close()

    threading.Thread(target=serve, daemon=True).start()
    return srv


def test_the_app_address_probe_asks_for_tls_1_2_at_least(monkeypatch):
    rec = _Ctx(monkeypatch, "create_default_context")
    srv = _not_http_server()
    try:
        assert app_access.probe(srv.getsockname()[1]) is None
    finally:
        srv.close()
    assert rec.made and rec.made[0].minimum_version == ssl.TLSVersion.TLSv1_2


def test_casting_asks_for_tls_1_2_at_least(monkeypatch):
    made = []

    class Raw:
        closed = False

        def close(self):
            self.closed = True

    raw = Raw()
    monkeypatch.setattr(cast_chromecast.socket, "create_connection", lambda *a, **k: raw)

    def record(ctx, _sock, *a, **k):
        made.append(ctx.minimum_version)
        raise ssl.SSLError("no device here")

    monkeypatch.setattr(ssl.SSLContext, "wrap_socket", record)
    with pytest.raises(ssl.SSLError):
        cast_chromecast._tls("192.0.2.10", 8009, 1.0)
    assert made == [ssl.TLSVersion.TLSv1_2]
    assert raw.closed


def test_a_folder_name_with_a_line_break_stays_on_one_log_line(tmp_path, monkeypatch, caplog):
    folder = tmp_path / "a\nfake entry"
    folder.mkdir()

    def broken(_path):
        raise OSError("gone")

    monkeypatch.setattr(media_sidecars.os, "scandir", broken)
    with caplog.at_level(logging.DEBUG, logger=media_sidecars.logger.name):
        assert media_sidecars.listing(str(folder)) == []
    lines = [r.getMessage() for r in caplog.records if "Could not list" in r.getMessage()]
    assert lines and "\n" not in lines[0] and "a\\nfake entry" in lines[0]


def test_an_unreadable_nfo_with_a_line_break_stays_on_one_log_line(tmp_path, caplog):
    nfo = tmp_path / "film\nfake.nfo"
    nfo.write_bytes(b"<movie><title>unclosed")
    with caplog.at_level(logging.DEBUG, logger=media_sidecars.logger.name):
        assert media_sidecars._nfo_fields(str(nfo)) == {}
    lines = [r.getMessage() for r in caplog.records if "Unreadable .nfo" in r.getMessage()]
    assert lines and "\n" not in lines[0] and "film\\nfake.nfo" in lines[0]


def test_a_video_name_with_a_line_break_stays_on_one_log_line(tmp_path, monkeypatch, caplog):
    from backend.services import video_compat

    tries = []

    def once(path, start, sink, opts, fragmented, on_origin, stop, chip_ok=False):
        tries.append(chip_ok)
        if chip_ok:
            raise video_compat.ChipFailed("the chip\nrefused")

    monkeypatch.setattr(video_compat, "_convert_once", once)
    with caplog.at_level(logging.INFO, logger=video_compat.logger.name):
        video_compat._convert(str(tmp_path / "clip\nfake.mkv"), 0.0, str(tmp_path / "out.mp4"))
    lines = [r.getMessage() for r in caplog.records if "on the processor" in r.getMessage()]
    assert tries == [True, False]
    assert lines and "\n" not in lines[0] and "clip\\nfake.mkv" in lines[0] and "chip\\nrefused" in lines[0]
