"""hwidle-1: fewer wake-ups while nobody uses the box (idle budget: 1 % CPU, 1500 wake-ups a minute).

Each loop that woke on a timer with no work now sleeps until there is some, or looks less often while
nothing changes; fan control still reacts at once to heat."""

import pathlib
import signal
import socket
import subprocess
import sys
import threading
import time

import pytest

from backend.services.collector_pace import Pace as _REAL_PACE

ROOT = pathlib.Path(__file__).resolve().parents[1]


# ---------------------------------------------------------------------------
# uvicorn servers: one look a second, not ten
# ---------------------------------------------------------------------------


async def _hello(scope, receive, send):
    if scope["type"] != "http":
        return
    await send({"type": "http.response.start", "status": 200, "headers": [(b"content-type", b"text/plain")]})
    await send({"type": "http.response.body", "body": b"ok"})


def _serve(server_cls, **attrs):
    import uvicorn

    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    sock.listen(8)
    server = server_cls(uvicorn.Config(_hello, log_level="warning", lifespan="off", access_log=False))
    for k, v in attrs.items():
        setattr(server, k, v)
    ticks = []
    on_tick = server.on_tick

    async def counted(counter):
        ticks.append(counter)
        return await on_tick(counter)

    server.on_tick = counted
    thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
    thread.start()
    deadline = time.time() + 5
    while not server.started and time.time() < deadline:
        time.sleep(0.02)
    assert server.started
    return server, thread, sock.getsockname()[1], ticks


def _get(port):
    with socket.create_connection(("127.0.0.1", port), timeout=5) as c:
        c.sendall(b"GET / HTTP/1.1\r\nHost: x\r\nConnection: close\r\n\r\n")
        data = b""
        while chunk := c.recv(4096):
            data += chunk
    return data.decode("latin-1")


def test_an_idle_server_looks_once_a_second_and_still_answers():
    from backend.quiet_server import QuietServer

    server, thread, port, ticks = _serve(QuietServer)
    try:
        ticks.clear()
        time.sleep(1.6)
        assert len(ticks) <= 3  # uvicorn's own loop: 16 looks in 1.6 s
        reply = _get(port)
        assert reply.startswith("HTTP/1.1 200") and "\r\ndate: " in reply.lower() and "\r\nok\r\n" in reply
        assert all(c % 10 == 0 for c in ticks)  # each look refreshes the Date header (uvicorn: every tenth)
    finally:
        server.should_exit = True
        thread.join(5)
    assert not thread.is_alive()


def test_a_stop_wakes_the_loop_at_once():
    from backend.quiet_server import QuietServer

    server, thread, _port, _ticks = _serve(QuietServer, tick_s=30.0)
    t0 = time.monotonic()
    server.should_exit = True  # from another thread, as Front.stop() and the gates do
    thread.join(5)
    assert not thread.is_alive() and time.monotonic() - t0 < 2.0


def test_a_stop_signal_ends_an_idle_server_at_once():
    """docker stop: the signal must not wait for the next look (30 s apart here), nor for an open connection
    longer than the server's own limit."""
    code = (
        "import uvicorn\n"
        "from backend.quiet_server import QuietServer\n"
        "async def app(scope, receive, send):\n"
        "    await receive()\n"
        "    await send({'type': 'http.response.start', 'status': 200, 'headers': []})\n"
        "    await send({'type': 'http.response.body', 'body': b'x', 'more_body': True})\n"
        "    print('streaming', flush=True)\n"
        "    import asyncio; await asyncio.sleep(60)\n"
        "QuietServer.tick_s = 30.0\n"
        "s = __import__('socket').socket(); s.bind(('127.0.0.1', 0)); s.listen(8)\n"
        "print(s.getsockname()[1], flush=True)\n"
        "server = QuietServer(uvicorn.Config(app, lifespan='off', log_level='error', timeout_graceful_shutdown=1))\n"
        "server.run(sockets=[s])\n"
    )
    proc = subprocess.Popen([sys.executable, "-c", code], cwd=ROOT, stdout=subprocess.PIPE, text=True)
    try:
        port = int(proc.stdout.readline())
        with socket.create_connection(("127.0.0.1", port), timeout=10) as c:
            c.sendall(b"GET / HTTP/1.1\r\nHost: x\r\n\r\n")
            assert proc.stdout.readline().strip() == "streaming"
            t0 = time.monotonic()
            proc.send_signal(signal.SIGTERM)
            proc.wait(10)
        assert time.monotonic() - t0 < 5.0  # the one second an open answer gets, and a slow machine's margin
    finally:
        proc.kill()
        proc.wait()


def test_should_exit_without_a_running_loop():
    """ZettServer.__new__ without __init__ (tests) and a stop before the loop runs both work."""
    from backend.quiet_server import QuietServer

    server = QuietServer.__new__(QuietServer)
    assert server.should_exit is False
    server.should_exit = True
    assert server.should_exit is True


def test_every_server_in_the_backend_is_a_quiet_one():
    """The web port, HTTPS, the WebDAV front, the app gates, the peer listener and the federation pipes."""
    from backend import main
    from backend.quiet_server import QuietServer

    assert issubclass(main.ZettServer, QuietServer)
    plain = [
        str(p.relative_to(ROOT))
        for p in (ROOT / "backend").rglob("*.py")
        if "uvicorn.Server(" in p.read_text(encoding="utf-8") and p.name != "quiet_server.py"
    ]
    assert plain == []


# ---------------------------------------------------------------------------
# Front screen: an idle box draws moved readings at most every VALUES_IDLE_S
# ---------------------------------------------------------------------------

IDLE_STATS = {
    "name": "nas",
    "status": "3 OK",
    "cpu": {"temp": 41, "util": 2},
    "mem": {"pct": 30},
    "net": {"rx_bytes_sec": 900, "tx_bytes_sec": 300},
    "copy_state": {"active": False},
    "layout": {"clock_format": "24"},
}


def _drive_lcd(monkeypatch, steps, blanked=lambda i: False, minute=lambda i: "202612270800"):
    """Runs lcd_pil.run_loop with a clock that moves 2 s per wake (a stats sample each time); before each
    wake's frame `steps[i](state)` changes something. Returns the wakes on which a frame was drawn."""
    from backend.services import lcd_pil

    monkeypatch.setattr(lcd_pil, "seconds_to_next_minute", lambda: 60.0)
    clock = {"t": 1000.0, "i": 0}
    monkeypatch.setattr(lcd_pil.time, "strftime", lambda fmt, *a: minute(clock["i"]))
    drawn: list[int] = []
    waits: list[float] = []

    class State:
        shutting_down = False
        lock = threading.RLock()
        cached_stats = dict(IDLE_STATS)
        current_lcd_page = 0

    state = State()

    class Wake:
        def wait(self, timeout):
            waits.append(timeout)
            clock["t"] += 2.0
            clock["i"] += 1
            if clock["i"] >= len(steps):
                state.shutting_down = True
            else:
                steps[clock["i"]](state)
            return True

        def clear(self):
            pass

    state.lcd_wake = Wake()
    real = lcd_pil.render_frame
    monkeypatch.setattr(lcd_pil, "render_frame", lambda *a, **k: drawn.append(clock["i"]) or real(*a, **k))

    class FB:
        def write_image(self, img):
            pass

    lcd_pil.run_loop(FB(), 30.0, lambda fb, was: blanked(clock["i"]), state, clock=lambda: clock["t"])
    return drawn, waits


def _util(v):
    def step(state):
        state.cached_stats = {**state.cached_stats, "cpu": {"temp": 41, "util": v}}

    return step


def test_an_idle_front_screen_draws_moved_readings_every_ten_seconds(monkeypatch):
    """Before: a frame for every 2 s stats sample whose CPU percent moved (0.24 % CPU on a quiet box)."""
    same = lambda state: None  # noqa: E731
    steps = [same, _util(3), _util(4), _util(3), _util(5), _util(6), _util(3), same, same]
    drawn, waits = _drive_lcd(monkeypatch, steps)
    assert drawn == [0, 5]  # the first frame, then the readings of 10 s later; never more often
    assert min(waits) >= 2.0 - 1e-9  # a pending change waits out its turn, no faster polling


def test_a_page_turn_a_warning_or_a_busy_box_is_drawn_at_once(monkeypatch):
    def page(state):
        state.current_lcd_page = 1

    def warn(state):
        state.cached_stats = {**state.cached_stats, "status": "1 WARN"}

    def busy(state):
        state.cached_stats = {**state.cached_stats, "cpu": {"temp": 50, "util": 60}}

    def busier(state):
        state.cached_stats = {**state.cached_stats, "cpu": {"temp": 52, "util": 70}}

    drawn, _waits = _drive_lcd(monkeypatch, [lambda s: None, page, warn, busy, busier])
    assert drawn == [0, 1, 2, 3, 4]


def _put(**kw):
    def step(state):
        state.cached_stats = {**state.cached_stats, **kw}

    return step


def test_unseen_changes_do_not_wake_the_front_screen_for_a_redraw(monkeypatch):
    steps = [_put(docker=[{"status": f"up {i}s"}], events=[{"title": str(i)}]) for i in range(8)]
    steps.append(_put(lcd={"held": "warning", "warning": "Backup failed"}))
    drawn, _waits = _drive_lcd(monkeypatch, steps)
    assert drawn == [0, 8]


def test_formatted_network_rates_are_still_numbers_to_the_screen(monkeypatch):
    def rate(n):
        speed = f"{n} KB/s"
        return _put(
            net={"rx": speed, "rx_bytes_sec": n * 1024, "tx_bytes_sec": 300, "interfaces": {"eth0": {"rx": speed}}}
        )

    steps = [rate(i) for i in range(7)] + [rate(2048), rate(3072)]
    drawn, _waits = _drive_lcd(monkeypatch, steps)
    assert drawn == [0, 1, 6, 7, 8]  # a new interface, ten quiet seconds, busy rates at once


def test_a_screen_lit_again_is_drawn_at_once(monkeypatch):
    """Dark, the panel is cleared: a press that lights it a moment later must not find it black for ten seconds."""
    same = lambda state: None  # noqa: E731
    drawn, _waits = _drive_lcd(monkeypatch, [same] * 5, blanked=lambda i: i == 1)
    assert drawn == [0, 2]


def test_words_on_the_front_screen_change_at_once(monkeypatch):
    """A held warning, a card offered, a finished copy, a setting: none of them waits like a moving number."""
    steps = [
        lambda state: None,
        _put(lcd={"held": "warning", "warning": "Backup failed"}),
        _put(copy_state={"active": True, "status": "copying"}),
        _put(copy_state={"active": False, "status": "success"}),
        _put(copy_state={"active": False, "status": "", "pending_ingest": {"slot": "sd"}}),
        _put(client_preferences={"lcd_scale": 2}),
        _put(ups={"status": "On battery"}),
        _put(mem={"pct": 31}),
    ]
    drawn, _waits = _drive_lcd(monkeypatch, steps)
    assert drawn == [0, 1, 2, 3, 4, 5, 6]


def test_the_clock_turns_with_the_minute(monkeypatch):
    same = lambda state: None  # noqa: E731
    drawn, _waits = _drive_lcd(monkeypatch, [same] * 3, minute=lambda i: f"20261227080{int(i > 0)}")
    assert drawn == [0, 1]


# ---------------------------------------------------------------------------
# Stats collector: a full round (fan control included) when something moves, at least every 10 s
# ---------------------------------------------------------------------------


def _run_collector(
    monkeypatch,
    seconds,
    cpu_at=lambda t: 38,
    drives_at=lambda t: {},
    subscribers=0,
    woke_at=(),
    driven=True,
    at=lambda t: None,
    control=None,
):
    """Runs stats_collector_daemon on a fake clock (each look's wait moves it LOOK_S on) and returns the
    times at which fan control ran, with the CPU temperature it was given. `drives_at` gives what the
    drive poller keeps at a time ({dev: °C, None or (°C, health)}), `at` changes anything else."""
    from backend.services import collector_pace
    from backend.services import stats_collector as sc
    from backend.state import Z_STATE

    clock = {"t": 0.0}
    rounds: list[tuple[float, float]] = []
    monkeypatch.setattr(sc.collector_pace, "Pace", lambda: _REAL_PACE(clock=lambda: clock["t"]))

    def kept(now=None):
        return {d: v if isinstance(v, tuple) else (v, "ok") for d, v in drives_at(clock["t"]).items()}

    monkeypatch.setattr(sc, "read_cpu_temp", lambda: cpu_at(clock["t"]))
    monkeypatch.setattr(sc, "kept_readings", kept)
    monkeypatch.setattr(Z_STATE, "cached_stats", {})
    monkeypatch.setattr(Z_STATE, "event_log", [])
    monkeypatch.setattr(Z_STATE, "fan_state_tracker", {})
    monkeypatch.setattr(Z_STATE, "critical_temp_active", False)
    monkeypatch.setattr(Z_STATE, "thermal_watchdog_engaged", False)
    monkeypatch.setattr(Z_STATE, "zone_watchdog_engaged", {})
    monkeypatch.setattr(Z_STATE, "cpu_hot_since", 0.0)
    monkeypatch.setattr(Z_STATE, "nvme_fan_hold", False)
    monkeypatch.setattr(Z_STATE, "drive_unread_since", {})
    monkeypatch.setattr(Z_STATE, "critical_alert_at", 0.0)
    monkeypatch.setattr(Z_STATE, "fans_released", False)
    monkeypatch.setattr(Z_STATE, "fans_locked", False)
    monkeypatch.setattr(Z_STATE, "fan_driver_mode", "hwmon" if driven else "none")
    monkeypatch.setattr(Z_STATE, "shutting_down", False)
    monkeypatch.setattr(sc, "fans_ours", lambda: True)
    monkeypatch.setattr(sc, "last_ups_reading", lambda: {})
    monkeypatch.setattr(sc.broadcaster, "get_subscriber_count", lambda version=None: subscribers)
    monkeypatch.setattr(collector_pace, "_ASKED", {"at": float("-inf")})  # no reader of /api/stats
    monkeypatch.setattr(sc.front_screen, "tick", lambda now=None: 0)

    def disks():
        return [
            {"dev": d, "role": "data", "temp": t, "health": h, "standby": h == "standby", "usb": d == "sdu"}
            for d, (t, h) in kept().items()
        ]

    monkeypatch.setattr(sc, "read_disk_temps_and_io", disks)
    monkeypatch.setattr(sc, "read_network_rates", lambda: {})
    monkeypatch.setattr(sc, "read_fans", lambda: [])
    keys = ("active_pwm1", "active_pwm2", "active_pwm3", "nvme_over_ceiling", "storage_busy", "t_nvme")
    keys += ("t_zone1", "t_zone2", "z1_all_standby", "z1_eligible", "z1_rem", "z2_all_standby", "z2_eligible")

    def fan_control(*args, **kw):
        rounds.append((clock["t"], args[1]))
        if control:
            control(clock["t"], disks())
        return {**dict.fromkeys(keys + ("z2_rem",), 0), "now": clock["t"]}

    monkeypatch.setattr(sc, "_run_fan_control", fan_control)
    monkeypatch.setattr("backend.services.heat_guard.check", lambda disks: None)
    monkeypatch.setattr(sc, "get_effective_brightness", lambda: 0)
    monkeypatch.setattr(sc, "set_screen_brightness", lambda v, **kw: None)
    monkeypatch.setattr(sc, "_check_health", lambda *a, **k: {"is_crit": False, "is_warn": False})
    monkeypatch.setattr(sc, "_update_leds", lambda *a: None)
    monkeypatch.setattr(sc, "_build_payload", lambda *a: {"data": {}})
    monkeypatch.setattr(sc, "_publish", lambda *a: None)
    monkeypatch.setattr(sc, "_check_alert_levels", lambda data: None)

    def wait(timeout=None):
        assert timeout == collector_pace.LOOK_S  # one look every 2 s, never a faster poll
        clock["t"] += timeout
        at(clock["t"])
        if clock["t"] > seconds:
            Z_STATE.shutting_down = True
        return any(abs(clock["t"] - w) < 1e-6 for w in woke_at)

    monkeypatch.setattr(Z_STATE.ui_wake, "wait", wait)
    sc.stats_collector_daemon()
    return rounds


EVERY_LOOK = [float(t) for t in range(0, 22, 2)]


def _times(rounds):
    return [t for t, _ in rounds]


def test_a_steady_box_runs_fan_control_every_ten_seconds_not_every_two(monkeypatch):
    """Before: a full round (fan control, the live numbers, the alerts) every 2 s whatever happened."""
    drives = {"sda": 33, "nvme0n1": 47, "sdb": (30, "standby"), "sdu": None}  # sdu: a USB disk without a reading
    rounds = _run_collector(monkeypatch, 60, cpu_at=lambda t: 38 + (t % 4 == 0), drives_at=lambda t: drives)
    times = _times(rounds)
    assert len(times) <= 8  # 0, 10, 20 ... 60 (the old loop: 31)
    assert all(b - a <= 10.0 + 1e-6 for a, b in zip(times, times[1:], strict=False))  # the hard maximum holds


@pytest.mark.parametrize(
    "before, after",
    [
        ({"cpu": 38}, {"cpu": 52}),
        ({"cpu": 54}, {"cpu": 55}),  # one degree, over the CPU fan's step
        ({"cpu": 38}, {"cpu": 40}),
        ({"sda": 33}, {"sda": 34}),
        ({"nvme0n1": 49}, {"nvme0n1": 50}),
        ({"sda": 33}, {"sda": (33, "crit")}),  # judged anew
        ({"sda": (33, "standby")}, {"sda": (33, "ok")}),  # woke up
        ({"sda": 33}, {"sda": 33, "sdb": 41}),  # plugged in
        ({"cpu": 38}, {"cpu": None}),  # lost
        ({"sda": 33}, {"sda": None}),
    ],
)
def test_the_fans_hear_of_heat_on_the_next_look(monkeypatch, before, after):
    """Whatever drives a fan: from the change to fan control at most one look (2 s), as with the old loop."""
    drives = lambda v: {k: x for k, x in v.items() if k != "cpu"}  # noqa: E731
    now = lambda t: before if t < 13 else after  # noqa: E731 - 13 s falls between the looks at 12 and 14
    rounds = _run_collector(monkeypatch, 20, cpu_at=lambda t: now(t).get("cpu", 38), drives_at=lambda t: drives(now(t)))
    assert _times(rounds)[:3] == [0.0, 10.0, 14.0]


def test_fan_control_runs_every_look_while_warm(monkeypatch):
    from backend.services import collector_pace as cp

    assert _times(_run_collector(monkeypatch, 20, cpu_at=lambda t: cp.HOT_CPU_C)) == EVERY_LOOK
    assert _times(_run_collector(monkeypatch, 20, drives_at=lambda t: {"sda": 45})) == EVERY_LOOK
    assert _times(_run_collector(monkeypatch, 20, drives_at=lambda t: {"nvme0n1": 61})) == EVERY_LOOK


@pytest.mark.parametrize("limit, hot", [(None, 60), (85, 60), (100, 65), (105, 70), (110, 75)])
def test_warm_follows_the_processors_own_limit(monkeypatch, limit, hot):
    """A processor made for 110 °C that rests at 60 °C is not hot: it had a full round on every look."""
    from backend.services import collector_pace as cp

    monkeypatch.setattr("backend.hardware.cpu.read_cpu_limit", lambda: limit)
    assert cp.hot_cpu_c() == hot
    assert _times(_run_collector(monkeypatch, 20, cpu_at=lambda t: hot)) == EVERY_LOOK
    resting = _times(_run_collector(monkeypatch, 60, cpu_at=lambda t: hot - 1 - (t % 4 == 0)))
    assert len(resting) <= 14  # it wavers by a degree: about two rounds in ten seconds, not five
    assert not cp.busy({"cpu": {"temp": hot - 1}}) and cp.busy({"cpu": {"temp": hot}})
    # and a real rise is still heard on the next look, below that level too
    rounds = _run_collector(monkeypatch, 20, cpu_at=lambda t: hot - 9 if t < 13 else hot - 7)
    assert _times(rounds)[:3] == [0.0, 10.0, 14.0]


def test_a_sensor_that_cannot_be_trusted_is_never_steady(monkeypatch):
    """Missing, unreadable or stuck: the full round on every look, as before."""
    assert _times(_run_collector(monkeypatch, 20, cpu_at=lambda t: None)) == EVERY_LOOK
    assert _times(_run_collector(monkeypatch, 20, drives_at=lambda t: {"sda": None})) == EVERY_LOOK
    assert _times(_run_collector(monkeypatch, 20, drives_at=lambda t: {"sda": 33, "sdb": 0})) == EVERY_LOOK
    frozen = _times(_run_collector(monkeypatch, 80, cpu_at=lambda t: 38))
    assert [t for t in frozen if t >= 60] == [float(t) for t in range(60, 82, 2)]
    # where Kiboto drives no fan (a virtual machine without sensors) there is nothing to be late for
    assert _times(_run_collector(monkeypatch, 20, cpu_at=lambda t: None, driven=False)) == [0.0, 10.0, 20.0]


def test_a_look_that_fails_is_a_full_round(monkeypatch):
    from backend.services import stats_collector as sc

    monkeypatch.setattr(sc, "steering", lambda: (_ for _ in ()).throw(RuntimeError("odd")))
    assert _times(_run_collector(monkeypatch, 20)) == EVERY_LOOK


def test_a_round_that_fails_is_tried_again_on_the_next_look(monkeypatch):
    def broken(t, disks):
        if t < 6:
            raise RuntimeError("odd")

    assert _times(_run_collector(monkeypatch, 20, control=broken)) == [0.0, 2.0, 4.0, 6.0, 16.0]


def test_a_live_page_or_a_button_means_a_full_round(monkeypatch):
    from backend.state import Z_STATE

    assert _times(_run_collector(monkeypatch, 20, subscribers=1)) == EVERY_LOOK  # someone watches
    assert _times(_run_collector(monkeypatch, 14, woke_at=(4.0,))) == [0.0, 4.0, 14.0]

    def taken(t):  # another loop waits on the same event and cleared it first
        if t == 4.0:
            Z_STATE.ui_wake.set()
            Z_STATE.ui_wake.clear()

    assert _times(_run_collector(monkeypatch, 14, at=taken)) == [0.0, 4.0, 14.0]


def test_what_else_a_round_answers_to(monkeypatch):
    """The fan settings, a new event (the front screen's warning), a power cut, a card put in, the screen's
    brightness: a round on the next look, as before."""
    from backend.services import stats_collector as sc
    from backend.state import Z_STATE

    value = {}

    def changes(set_it):
        monkeypatch.setattr(sc, "steering", lambda: value.get("steer", 0))
        monkeypatch.setattr(sc, "_cards", lambda: value.get("cards"))
        value.clear()
        return _times(_run_collector(monkeypatch, 14, at=lambda t: set_it() if t == 4.0 else None))

    assert changes(lambda: None) == [0.0, 10.0]
    assert changes(lambda: value.update(steer=1)) == [0.0, 4.0, 14.0]
    assert changes(lambda: value.update(cards=(("sd", 1),))) == [0.0, 4.0, 14.0]
    assert changes(lambda: Z_STATE.event_log.insert(0, {"id": 9, "ts": 1})) == [0.0, 4.0, 14.0]
    cut = {"available": True, "status": "OB DISCHRG"}
    monkeypatch.setattr(sc, "read_ups_status", lambda: cut)
    on_battery = changes(lambda: monkeypatch.setattr(sc, "last_ups_reading", lambda: cut))
    assert on_battery == [0.0, 4.0, 6.0, 8.0, 10.0, 12.0, 14.0]  # and every look until the power is back


def test_a_spin_up_pulse_ends_on_time(monkeypatch):
    """The pulse is 2 s long: the round after it sets the fan's own speed, not one ten seconds on."""
    from backend.state import Z_STATE

    def control(t, disks):
        if t == 10.0:
            Z_STATE.fan_state_tracker["pwm1"] = {"current": 67, "kickstart_until": time.time() + 0.01}
            Z_STATE.critical_temp_active = False

    rounds = _run_collector(monkeypatch, 22, control=control, at=lambda t: time.sleep(0.02))
    assert _times(rounds) == [0.0, 10.0, 12.0, 22.0]


def test_the_steering_the_fans_follow(monkeypatch):
    """A changed fan setting and "Quieter at night" show in it at once; the storage's work is asked only
    while a disk fan stands still, where it must start the fan again."""
    from backend.services import fan_control
    from backend.state import Z_STATE

    cfg = {"profile": "auto"}
    asked = []
    monkeypatch.setattr(fan_control, "fan_settings", lambda: dict(cfg))
    monkeypatch.setattr(fan_control, "storage_at_work", lambda: asked.append(1) or len(asked) > 1)
    monkeypatch.setattr("backend.services.quiet_night.curve_temp", lambda t: t - cfg.get("shift", 0))
    monkeypatch.setattr(Z_STATE, "fan_state_tracker", {"pwm1": {"current": 67}, "pwm2": {"current": 67}})
    first = fan_control.steering()
    assert first == fan_control.steering() and not asked
    cfg["shift"] = 4
    night = fan_control.steering()
    cfg["profile"] = "quiet"
    assert len({repr(x) for x in (first, night, fan_control.steering())}) == 3
    Z_STATE.fan_state_tracker["pwm2"]["current"] = 0
    assert fan_control.steering() != fan_control.steering() and len(asked) == 2


def test_the_real_fans_follow_a_drive_that_heats_up(monkeypatch):
    """With the real fan control: a drive that jumps from 33 to 48 °C is answered with a faster fan within
    one look of the reading, and one at its limit with full speed."""
    from backend.config import FAN_MAX_PWM
    from backend.services import fan_control
    from backend.state import Z_STATE

    written = []
    monkeypatch.setattr(fan_control, "set_fan_pwm", lambda *a, custom_pwms=None, **k: written.append(custom_pwms))
    monkeypatch.setattr(fan_control, "storage_at_work", lambda: False)
    monkeypatch.setattr(fan_control, "add_event", lambda *a, **k: 0)
    speeds = []

    def control(t, disks):
        cfg = {"profile": "auto"}
        fan_control.run_fan_control(30, 38, False, 30, disks, cfg, "auto", 37, 50, False, 55, 60, 34)
        speeds.append((t, written[-1]["pwm1"]))

    heat = lambda t: {"sda": 33 if t < 13 else 48 if t < 17 else 56}  # noqa: E731
    _run_collector(monkeypatch, 18, drives_at=heat, control=control)
    by_time = dict(speeds)
    assert by_time[14.0] > by_time[10.0] and by_time[18.0] == FAN_MAX_PWM
    assert Z_STATE.critical_temp_active is True


def test_the_pace_rules():
    from backend.services import collector_pace as cp

    clock = {"t": 0.0}
    pace = cp.Pace(clock=lambda: clock["t"])
    steady = {"sda": (30, "ok"), "sdz": (50, "standby")}

    def why(cpu=40, drives=steady, **kw):
        return pace.why_full(cp.Look(cpu=cpu, drives=drives, **kw))

    assert why() == "first"
    pace.full_done(cp.Look(cpu=99, drives=steady), 40, [{"dev": "sda"}, {"dev": "sdb"}])
    clock["t"] = 2.0
    assert why() == "" and why(41) == "" and why(39, {"sda": (29, "ok"), "sdz": (50, "standby")}) == ""
    assert why(42) == "cpu" and why(None) == "cpu"  # the round's own reading counts, not the look's 99
    assert why(drives={"sda": (31, "ok")}) == "drive" and why(drives={"sda": (None, "ok")}) == "drive"
    assert why(drives={"sda": (30, "standby")}) == "drive"  # asleep: the fans may stop as soon as before
    assert why(driven=True) == "blind"  # sdb has no reading at all yet
    assert why(urgent=True) == "urgent" and why(watched=True) == "watched" and why(woke=True) == "asked"
    assert why(signals=(1,)) == "changed"
    pace.full_done(cp.Look(cpu=40, drives=steady), 40, [{"dev": "sda"}], hurry=True)
    assert why() == "urgent"  # once more after a hurry
    pace.full_done(cp.Look(cpu=40, drives=steady), 40, [{"dev": "sda"}, {"dev": "sdu", "usb": True}])
    assert why(driven=True) == ""
    clock["t"] = 12.0
    assert why() == "due"


def test_urgent_and_watched(monkeypatch):
    import time as _time
    from types import SimpleNamespace

    from backend.services import collector_pace as cp

    monkeypatch.setattr(cp, "_ASKED", {"at": float("-inf")})
    calm = SimpleNamespace(critical_temp_active=False, thermal_watchdog_engaged=False, fan_state_tracker={})
    assert not cp.urgent(calm, {"status": "OL"})
    assert cp.urgent(calm, {"status": "OB DISCHRG"})  # on battery
    assert cp.urgent(calm, calibrating=True)
    assert cp.urgent(SimpleNamespace(critical_temp_active=True))
    assert cp.urgent(SimpleNamespace(fans_released=True))  # the watchdog gave them back: taken again at once
    assert not cp.urgent(SimpleNamespace(fans_released=True, fans_locked=True))  # shutting down
    kick = SimpleNamespace(fan_state_tracker={"pwm1": {"kickstart_until": _time.time() + 5}})
    assert cp.urgent(kick)
    lit = SimpleNamespace(lcd_renderer_active=True, lcd_blanked=False, cached_stats={"cpu": {"util": 50}})
    assert cp.watched(lit, 0) and cp.watched(calm, 2) and not cp.watched(calm, 0)
    cp.note_asked(now=100.0)  # GET /api/stats: fresh numbers for the next ten seconds
    assert cp.watched(calm, 0, now=105.0) and not cp.watched(calm, 0, now=111.0)
    # the same clock as above: the real one is the machine's uptime, which on a new CI runner is about 100 s
    dark = SimpleNamespace(lcd_renderer_active=True, lcd_blanked=True, cached_stats={})
    assert not cp.watched(dark, 0, now=111.0)
    assert cp.busy({"copy_state": {"active": True}}) and cp.busy({"net": {"rx_bytes_sec": 2e6}})
    assert cp.busy({"cpu": {"temp": 70}}) and not cp.busy({"cpu": {"util": "n/a"}})


def test_cards_are_looked_at_only_where_there_is_a_reader(monkeypatch):
    from backend.services import stats_collector as sc
    from backend.state import Z_STATE

    slots = {"sd": {"size": 0, "dev": "sdc"}, "tf": {"size": 0, "dev": None}}
    monkeypatch.setattr(sc, "read_media_slots", lambda: slots)
    monkeypatch.setattr(Z_STATE, "cached_stats", {"media_slots": {"sd": {"size": 0, "dev": None}}})
    assert sc._cards() is None
    monkeypatch.setattr(Z_STATE, "cached_stats", {"media_slots": slots})
    empty = sc._cards()
    slots["sd"] = {"size": 64, "dev": "sdc"}
    assert empty is not None and sc._cards() != empty


# ---------------------------------------------------------------------------
# Drive poller: a virtual or removable disk is not queued again every 10 s
# ---------------------------------------------------------------------------


def test_a_virtual_disk_waits_for_its_own_schedule(monkeypatch, tmp_path):
    """Before: a disk without SMART (a VM's virtio disk, a USB stick) never got a scan time, so every
    10 s poller tick queued it on the pool again (about 850 wake-ups a minute on an 8-disk VM)."""
    from backend.hardware import disks
    from backend.state import Z_STATE

    monkeypatch.setattr(Z_STATE, "cached_smart_data", {})
    monkeypatch.setattr(Z_STATE, "cached_smart_time", {})
    monkeypatch.setattr(Z_STATE, "last_smart_scan", {})
    monkeypatch.setattr(Z_STATE, "cached_disk_list", None)
    monkeypatch.setattr(disks, "HOST_SYS", str(tmp_path / "sys"))
    monkeypatch.setattr(disks, "virtual_disk", lambda name, *_a, **_kw: name.startswith("vd"))
    monkeypatch.setattr(disks, "_discover_disks", lambda: [{"dev": "vdb", "role": "data"}])
    monkeypatch.setattr(disks, "_idle_for", lambda dev, now: 0.0)
    monkeypatch.setattr(disks, "_sleep_checks", lambda due, idle, now: [])
    ran = []
    real = disks.poll_disk_smart
    monkeypatch.setattr(disks, "poll_disk_smart", lambda dev, nv: ran.append(dev) or real(dev, nv))
    monkeypatch.setattr(disks.smart_read, "run", lambda *a, **k: (_ for _ in ()).throw(AssertionError("no smartctl")))
    disks.poll_all_disks_smart()
    assert ran == ["vdb"] and Z_STATE.cached_smart_data["vdb"] == (None, "ok")
    for _ in range(3):  # the next poller ticks
        disks.poll_all_disks_smart()
    assert ran == ["vdb"]


def test_a_real_disk_that_takes_a_sticks_name_is_read_on_the_next_tick(monkeypatch, tmp_path):
    """A USB stick was sdb, then a hard disk is plugged in as sdb: its health is read at once, not half an
    hour later. A disk whose controller names itself like a virtual one, but which answers with its own
    model, is a real disk."""
    from backend.hardware import disks
    from backend.state import Z_STATE

    block = tmp_path / "block" / "sdb"
    (block / "device").mkdir(parents=True)
    (block / "removable").write_text("1\n")
    (block / "device" / "vendor").write_text("Generic\n")
    (block / "device" / "model").write_text("Flash Disk\n")
    monkeypatch.setattr(disks, "HOST_SYS", str(tmp_path))
    for name in ("cached_smart_data", "cached_smart_time", "last_smart_scan"):
        monkeypatch.setattr(Z_STATE, name, {})
    monkeypatch.setattr(disks, "_discover_disks", lambda: [{"dev": "sdb", "role": "data"}])
    monkeypatch.setattr(disks, "_sleep_checks", lambda due, idle, now: [])
    asked = []

    def smartctl(args, timeout=8):
        asked.append(args[-1])
        return subprocess.CompletedProcess(args, 0, '{"temperature": {"current": 34}}', "")

    monkeypatch.setattr(disks.smart_read, "run", smartctl)
    monkeypatch.setattr(disks, "log_smart_metrics", lambda *a: None)
    monkeypatch.setattr(disks, "_evaluate_smart_trends", lambda *a: None)
    disks.poll_all_disks_smart()
    disks.poll_all_disks_smart()
    assert asked == [] and Z_STATE.cached_smart_data["sdb"] == (None, "ok")
    (block / "removable").write_text("0\n")
    (block / "device" / "vendor").write_text("VMware\n")
    disks.poll_all_disks_smart()
    assert asked == []  # still a virtual machine's disk
    (block / "device" / "vendor").write_text("ATA\n")
    (block / "device" / "model").write_text("WDC WD80EFAX\n")
    disks.poll_all_disks_smart()
    assert len(asked) == 1 and Z_STATE.cached_smart_data["sdb"][0] == 34


def test_kept_readings_drop_what_is_too_old(monkeypatch):
    """The fans' look must see a drive whose reads stopped as one without a temperature."""
    from backend.hardware import disks
    from backend.state import Z_STATE

    now = 100_000.0
    monkeypatch.setattr(disks, "_idle_for", lambda dev, at: 0.0)
    kept = {"sda": (35, "ok"), "sdb": (36, "ok"), "sdc": (40, "standby"), "nvme0n1": (44, "ok"), "sdd": (None, "ok")}
    monkeypatch.setattr(Z_STATE, "cached_smart_data", kept)
    ages = {"sda": 60, "sdb": 45 + 181, "sdc": 9000, "nvme0n1": 60 + 179}
    monkeypatch.setattr(Z_STATE, "cached_smart_time", {d: now - a for d, a in ages.items()})
    assert disks.kept_readings(now) == {
        "sda": (35, "ok"),
        "sdb": (None, "ok"),
        "sdc": (40, "standby"),
        "nvme0n1": (44, "ok"),
        "sdd": (None, "ok"),
    }
    monkeypatch.setattr(disks, "_idle_for", lambda dev, at: 3600.0)  # an idle drive is read every half hour
    assert disks.kept_readings(now)["sdb"] == (36, "ok")
