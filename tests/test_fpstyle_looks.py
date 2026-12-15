"""The front screen's looks (fpstyle-a): seven whole-screen looks beside Cards and Big and clear, drawn
by Kiboto itself. Each draws exactly the overview cards ticked under More, in their order; one that
cannot hold them all shows them a part at a time, turned with the page speed; each follows the screen's
theme and "Your own colour"; warnings keep their colours; a bad value never blanks the screen; the pixel
pet's face follows the NAS; nothing changes for anyone until a look is chosen."""

from __future__ import annotations

import io
from datetime import datetime

import pytest
from PIL import Image, ImageDraw

from backend.hardware import screen
from backend.services import front_screen as fs
from backend.services import lcd_looks, lcd_pil
from backend.state import Z_STATE

AT = datetime(2026, 12, 15, 10, 23)  # a weekday morning: the pet is awake
NIGHT = datetime(2026, 12, 15, 23, 30)
NEW_LOOKS = ("splitflap", "retro", "paper", "pet", "scope", "horizon", "swiss")
OWN = "#ff4fa3"
STATS = {
    "name": "Sam's NAS",
    "status": "5 OK",
    "ip": "192.0.2.10",
    "storage": {"used": "15TB", "total": "23TB", "pct": 65},
    "cpu": {"temp": 52, "util": 31, "load_avg": [0.8]},
    "mem": {"used_gb": 34.5, "total_gb": 64, "pct": 59},
    "fans": [1180, 960],
    "uptime": "3d 4h",
    "net": {"rx_bytes_sec": 5_000, "tx_bytes_sec": 46_000, "interfaces": {"eth0": {}}},
    "disks": [
        {"name": "sda", "temp": 41, "health_label": "ok", "health_score": 100},
        {"name": "sdb", "temp": None, "standby": True, "health_label": "ok"},
        {"name": "nvme0", "temp": 33, "health_label": "ok", "health_score": 100},
    ],
    "unraid": {"available": False},
    "copy_state": {"active": True, "status": "Copying DCIM", "progress": 40},
    "media_slots": {},
    "layout": {"clock_format": "24"},
    "lcd": {"page": 0, "pages": [0, 1, 2, 3]},
}
ONLY = {"metric-cpu": False, "metric-mem": False, "metric-fans": False, "metric-net": False}


def frame(look, stats=None, page=0, prefs=None, part=0, now=AT):
    return lcd_pil.render_frame(stats or STATS, page, now=now, prefs=prefs or {}, part=part, look=look)


def colours(img):
    return {"#{:02x}{:02x}{:02x}".format(*px) for px in img.get_flattened_data()}


@pytest.fixture
def scenes(monkeypatch):
    """Each look's drawing records the scene it was given (and still draws)."""
    seen: list[lcd_looks.Scene] = []
    for key, look in list(lcd_looks.LOOKS.items()):

        def record(draw, sc, _draw=look.draw):
            seen.append(sc)
            _draw(draw, sc)

        monkeypatch.setitem(lcd_looks.LOOKS, key, lcd_looks.Look(look.id, record, look.rows, look.units, look.scenery))
    return seen


# --- every look draws ---------------------------------------------------------------------------------


@pytest.mark.parametrize("look", lcd_pil.LOOK_IDS)
@pytest.mark.parametrize("page", range(5))
def test_every_look_draws_every_page_as_one_640_by_172_frame(look, page):
    img = frame(look, page=page)
    assert img.size == (640, 172) and img.mode == "RGB"
    assert len(colours(img.crop((0, 30, 640, 172)))) > 3  # something beyond a header


def test_the_gallery_has_nine_looks_and_the_registry_draws_seven():
    assert lcd_pil.LOOK_IDS[:2] == ("cards", "big") and lcd_pil.LOOK_IDS[2:] == NEW_LOOKS
    assert tuple(lcd_looks.LOOKS) == NEW_LOOKS
    assert len({frame(look).tobytes() for look in lcd_pil.LOOK_IDS}) == 9  # each its own picture
    assert lcd_looks._FONT_FILES["serif_bold"] == "LiberationSerif-Bold.ttf"  # fonts-liberation, in the image


def test_nothing_changes_until_a_look_is_chosen():
    assert lcd_pil.look_of({}, {}) == "cards"
    assert lcd_pil.look_of({"layout": {"style": "streamline"}}, None) == "big"
    assert lcd_pil.look_of({}, {"lcd_screen_look": "pet"}) == "pet"
    assert lcd_pil.look_of({"layout": {"style": "streamline"}}, {"lcd_screen_look": "cards"}) == "big"
    assert lcd_pil.look_of({}, {"lcd_screen_look": "bogus"}) == "cards"
    before = lcd_pil.render_frame(STATS, 0, now=AT, prefs={})
    assert before.tobytes() == frame("cards").tobytes()
    chosen = lcd_pil.render_frame(STATS, 0, now=AT, prefs={"lcd_screen_look": "swiss"})
    assert chosen.tobytes() == frame("swiss").tobytes()
    big = lcd_pil.render_frame({**STATS, "layout": {"style": "streamline"}}, 0, now=AT, prefs={})
    assert big.tobytes() == frame("big", {**STATS, "layout": {"style": "streamline"}}).tobytes()


# --- the cards ticked under More, in their order ---------------------------------------------------------


@pytest.mark.parametrize("look", NEW_LOOKS)
def test_each_look_draws_only_the_ticked_cards_in_their_order(look, scenes):
    layout = {"vis": ONLY, "order": ["metric-disks", "metric-storage"]}
    img = frame(look, {**STATS, "layout": layout})
    keys = [i.key for i in scenes[-1].all_items]
    assert keys == ["disks", "storage"]
    assert sorted(i.key for i in scenes[-1].items) == ["disks", "storage"]  # one part holds both
    assert img.tobytes() != frame(look).tobytes()
    every = frame(look, {**STATS, "layout": {"vis": {**ONLY, "metric-cpu": True}}})
    assert [i.key for i in scenes[-1].all_items] == ["storage", "cpu", "disks"]
    assert every.tobytes() != img.tobytes()


def test_the_rows_say_what_each_card_says():
    rows = {i.key: i for i in lcd_pil.page_items(STATS, "overview", AT)}
    assert [*rows] == ["storage", "cpu", "mem", "fans", "net", "disks"]
    assert (rows["storage"].label, rows["storage"].value, rows["storage"].detail) == ("STORAGE", "65%", "8TB FREE")
    assert rows["storage"].free == "8TB" and rows["cpu"].detail == "52°C" and rows["fans"].value == "1180 RPM"
    assert rows["disks"].detail == "OK, 1 ASLEEP" and [s[0] for s in rows["disks"].stars] == ["sda", "sdb", "nvme0"]
    assert rows["net"].value == "5 KB/s" and rows["net"].series == "tx"  # the scope draws network out
    drives = lcd_pil.page_items(STATS, "drives", AT)
    assert [(i.label, i.value, i.detail) for i in drives][:2] == [
        ("SDA", "41°C", "HEALTHY 100"),
        ("SDB", "--°C", "ASLEEP"),
    ]
    assert [i.key for i in lcd_pil.page_items(STATS, "network", AT)] == ["rx", "tx"]
    array, copy = lcd_pil.page_items(STATS, "copy", AT)
    assert (array.value, array.detail, copy.value, copy.pct) == ("N/A", "STANDALONE", "40%", 40.0)
    (clock,) = lcd_pil.page_items(STATS, "clock", AT)
    assert (clock.value, clock.detail) == ("10:23", "TUE 15 DEC")
    assert lcd_pil._free({"used": "900GB", "total": "1TB"}) == "100GB" and lcd_pil._free({"used": "?"}) == ""


def test_compact_cards_fit_more_columns_where_a_look_has_columns():
    full = lcd_pil.page_items(STATS, "overview", AT)
    compact = lcd_pil.page_items(
        {**STATS, "layout": {"sizes": {"metric-cpu": "compact", "metric-mem": "compact"}}}, "overview", AT
    )
    paper = lcd_looks.LOOKS["paper"]
    assert [len(p) for p in lcd_looks.split(full, paper)] == [3, 3]
    assert [len(p) for p in lcd_looks.split(compact, paper)] == [3, 3]
    swiss = lcd_looks.LOOKS["swiss"]
    assert [len(p) for p in lcd_looks.split(full, swiss)] == [3, 3]
    assert [len(p) for p in lcd_looks.split(compact, swiss)] == [4, 2]  # 1 + 0.6 + 0.6 + 1 fits 3.6
    assert (
        frame("paper").tobytes()
        != frame("paper", {**STATS, "layout": {"sizes": {"metric-storage": "compact"}}}).tobytes()
    )


# --- too many to fit: parts, turned with the page speed ---------------------------------------------------


@pytest.mark.parametrize(
    ("look", "parts"),
    [("splitflap", 2), ("retro", 2), ("paper", 2), ("pet", 2), ("scope", 2), ("horizon", 2), ("swiss", 2)],
)
def test_a_look_that_cannot_hold_every_card_shows_them_in_parts(look, parts, scenes):
    assert lcd_pil.parts_for(STATS, 0, {"lcd_screen_look": look}, AT) == parts
    first, second = frame(look, part=0), frame(look, part=1)
    got = [[i.key for i in sc.items] for sc in scenes]
    shown = {k for keys in got for k in keys}
    assert shown == {"storage", "cpu", "mem", "fans", "net", "disks"}  # every card, across the parts
    assert (first.tobytes() != second.tobytes()) == (parts > 1)
    assert scenes[-1].part == (1 if parts > 1 else 0) and scenes[-1].parts == parts
    assert frame(look, part=parts).tobytes() == first.tobytes()  # past the last part: the first again


def test_cards_and_big_and_clear_have_one_part_and_so_does_a_held_warning():
    assert lcd_pil.parts_for(STATS, 0, {}) == 1
    assert lcd_pil.parts_for(STATS, 0, {"lcd_screen_look": "big"}) == 1
    held = {**STATS, "lcd": {"page": 0, "held": "warning", "warning": "Drive sdb needs a look"}}
    assert lcd_pil.parts_for(held, 0, {"lcd_screen_look": "splitflap"}) == 1
    assert lcd_pil.parts_for(STATS, 1, {"lcd_screen_look": "splitflap"}, AT) == 1  # three drives fit


@pytest.fixture
def screen_state(tmp_path, monkeypatch):
    monkeypatch.setattr(screen, "SCREEN_STATE_FILE", str(tmp_path / "screen_state.json"))
    monkeypatch.setattr(screen, "set_screen_brightness", lambda *_a, **_k: True)
    monkeypatch.setattr(screen, "_cached_screen_state", None)
    monkeypatch.setattr(screen, "_screen_checked_at", float("-inf"))
    for name in ("current_page", "part", "parts", "last_cycle_time", "cycle_seconds"):
        monkeypatch.setattr(Z_STATE.lcd, name, getattr(Z_STATE.lcd, name))
    monkeypatch.setattr(Z_STATE, "event_log", [])
    screen.save_screen_state({"cycle_seconds": 10})


def test_the_page_speed_turns_the_parts_before_the_page(screen_state):
    now = 1_800_000_000.0
    Z_STATE.set_lcd_page(0, count=len(fs.PAGES))
    with Z_STATE.lcd.lock:
        Z_STATE.lcd.parts = 2
        Z_STATE.lcd.last_cycle_time = now - 11
    assert fs.tick(now) == 0 and Z_STATE.lcd.part == 1  # the overview's second part
    assert fs.lcd_stats(now=now)["part"] == 1 and fs.lcd_stats(now=now)["parts"] == 2
    with Z_STATE.lcd.lock:
        Z_STATE.lcd.last_cycle_time = now - 11
    assert fs.tick(now) == 1 and Z_STATE.lcd.part == 0  # then the next page, from its first part
    Z_STATE.set_lcd_page(0, count=len(fs.PAGES))
    with Z_STATE.lcd.lock:
        Z_STATE.lcd.parts = 2
    assert fs.turn_page(1) == 0 and Z_STATE.lcd.part == 1  # the front button too
    assert fs.turn_page(1) == 1 and Z_STATE.lcd.part == 0
    assert fs.turn_page(-1) == 0  # back goes to the page before


def test_the_device_loop_tells_the_page_turner_how_many_parts(monkeypatch):
    class Lcd:
        def __init__(self):
            import threading

            self.lock = threading.Lock()
            self.part, self.parts = 3, 1

    class State:
        def __init__(self):
            import threading

            self.lock = threading.Lock()
            self.cached_stats = {**STATS, "client_preferences": {"lcd_screen_look": "retro"}}
            self.current_lcd_page = 0
            self.shutting_down = False
            self.lcd = Lcd()
            self.ui_wake = threading.Event()

    state = State()
    drawn: list[int] = []
    real = lcd_pil.render_frame

    def spy(stats, page=None, now=None, prefs=None, part=0, look=None):
        drawn.append(part)
        state.shutting_down = True
        return real(stats, page, now, prefs, part, look)

    monkeypatch.setattr(lcd_pil, "render_frame", spy)

    class FB:
        def write_image(self, img):
            assert img.size == (172, 640)

    lcd_pil.run_loop(FB(), 0.01, lambda fb, blanked: False, state)
    assert state.lcd.parts == 2 and drawn == [1]  # part 3 of 2 wraps to the second
    assert lcd_pil._note_parts(object(), STATS, 0) == 0  # a state without parts: the first


# --- colours: the theme, your own colour, warnings ---------------------------------------------------------


@pytest.mark.parametrize("look", NEW_LOOKS)
def test_each_look_follows_your_own_colour(look):
    mine = frame(look, prefs={"lcd_theme": "cyber", "lcd_custom_accent": OWN})
    assert OWN in colours(mine)
    assert OWN not in colours(frame(look, prefs={"lcd_theme": "cyber"}))


@pytest.mark.parametrize("look", NEW_LOOKS)
def test_each_look_follows_the_screens_theme(look):
    assert frame(look, prefs={"lcd_theme": "amber"}).tobytes() != frame(look, prefs={"lcd_theme": "cyber"}).tobytes()


def test_the_light_looks_keep_their_paper_and_take_the_accent():
    for look, paper in (("paper", lcd_looks.PAPER), ("swiss", lcd_looks.POSTER)):
        img = frame(look, prefs={"lcd_theme": "crimson"})
        assert img.getpixel((320, 150)) == Image.new("RGB", (1, 1), paper).getpixel((0, 0))
        assert lcd_pil.THEMES["crimson"]["brand"] in colours(img)


@pytest.mark.parametrize("look", NEW_LOOKS)
def test_a_held_warning_shows_in_every_look_in_its_colour(look, scenes):
    held = {**STATS, "status": "1 WARN", "lcd": {"page": 0, "held": "warning", "warning": "Drive sdb needs a look"}}
    img = frame(look, held, part=1)
    crit = lcd_pil.THEMES["cyber"]["crit"]
    assert scenes[-1].part == 0 and scenes[-1].warning == "Drive sdb needs a look"  # the first part, where it is
    assert scenes[-1].all_items[0].key == "alert"
    assert any(c in colours(img) for c in (crit, lcd_looks.mix(crit, lcd_looks.PAPER_INK, 0.8)))


@pytest.mark.parametrize("look", NEW_LOOKS)
def test_a_drive_that_needs_a_look_keeps_the_warning_colour(look):
    sick = [{"name": "sda", "temp": 58, "health_label": "soon_replace", "health_score": 40}]
    bad = {**STATS, "disks": sick, "layout": {"order": ["metric-disks"]}}  # the drives first: in the first part
    warn = lcd_pil.THEMES["cyber"]["warn"]
    img = frame(look, bad, prefs={"lcd_theme": "cyber", "lcd_custom_accent": OWN})
    assert any(
        c in colours(img)
        for c in (warn, lcd_looks.mix(warn, lcd_looks.PAPER_INK, 0.8), lcd_looks.mix(warn, lcd_looks.POSTER_INK, 0.8))
    )


# --- a bad value never blanks the screen ----------------------------------------------------------------


@pytest.mark.parametrize("look", NEW_LOOKS)
def test_odd_readings_still_draw(look):
    odd = {
        "storage": {"pct": "x", "used": None},
        "cpu": {"temp": "n/a", "util": float("nan")},
        "disks": [None, 3, {"name": None, "temp": "hot"}],
        "fans": [{"rpm": None}, "fast"],
        "net": {"rx_bytes_sec": -5},
        "layout": {"vis": "nonsense", "order": "x", "sizes": []},
        "lcd": {"held": "warning", "warning": 7},
    }
    for stats in (odd, {"name": "x"}):
        for page in range(5):
            assert len(colours(lcd_pil.render_frame(stats, page, now=AT, prefs={}, look=look))) > 2
    assert lcd_pil.render_frame(None, None, prefs={"lcd_screen_look": look}).size == (640, 172)


def test_a_look_that_fails_says_so_on_the_screen(monkeypatch):
    def broken(_draw, _scene):
        raise ValueError("a bad reading")

    monkeypatch.setitem(lcd_looks.LOOKS, "retro", lcd_looks.Look("retro", broken, 5))
    img = frame("retro")
    assert lcd_pil.THEMES["cyber"]["crit"] in colours(img)  # "Display error: a bad reading"


# --- the pixel pet's face ------------------------------------------------------------------------------


def _scene(stats, now=AT):
    return lcd_pil.scene_for({**STATS, **stats}, 0, lcd_pil.palette({}), now, 0, "pet")


def test_the_pet_is_happy_sleepy_worried_or_sick():
    assert lcd_looks.mood(_scene({})) == "happy"
    assert lcd_looks.mood(_scene({}, NIGHT)) == "sleepy"
    assert lcd_looks.mood(_scene({"lcd": {"held": "night", "page": 4}})) == "sleepy"
    asleep = [{"name": "sda", "standby": True, "health_label": "ok"}]
    assert lcd_looks.mood(_scene({"disks": asleep})) == "sleepy"  # every drive resting
    assert lcd_looks.mood(_scene({"status": "1 WARN"})) == "worried"
    assert lcd_looks.mood(_scene({"lcd": {"held": "warning", "warning": "Backup failed"}})) == "worried"
    assert lcd_looks.mood(_scene({"storage": {"pct": 85}})) == "worried"
    assert lcd_looks.mood(_scene({"status": "2 ALERT"}, NIGHT)) == "sick"
    assert lcd_looks.mood(_scene({"cpu": {"util": 97, "temp": 60}})) == "sick"
    faces = {
        frame("pet", {**STATS, **extra}, now=when).tobytes()
        for extra, when in (({}, AT), ({}, NIGHT), ({"status": "1 WARN"}, AT), ({"status": "1 ALERT"}, AT))
    }
    assert len(faces) == 4
    assert lcd_pil.THEMES["cyber"]["warn"] in colours(frame("pet", {**STATS, "status": "1 WARN"}))


# --- the pieces ---------------------------------------------------------------------------------------


def test_the_oscilloscope_keeps_ten_minutes_in_memory():
    scope = lcd_looks._Scope()
    for n in range(200):
        scope.note({"cpu": float(n)}, at=1000.0 + n * 5)
    scope.note({"cpu": 999.0}, at=1000.0 + 199 * 5 + 1)  # within five seconds: not kept
    points = scope.series("cpu")
    assert len(points) == 121 and points[-1] == (0.0, 199.0) and points[0][0] == 600.0
    assert scope.series("mem") == [] and lcd_looks._Scope().series("cpu") == []
    assert scope.series("cpu", at=1000.0 + 199 * 5 + 700) == []  # ten minutes later, nothing is left
    import copy

    assert copy.copy(scope).series("cpu") == []
    scope.clear()
    assert scope.series("cpu") == []
    lcd_pil.render_frame(STATS, 0, now=AT, prefs={})
    assert lcd_looks.SCOPE.series("cpu")[-1][1] == 31.0  # every drawing keeps the readings


def test_the_oscilloscope_draws_its_lines(monkeypatch):
    import time

    start = time.monotonic() - 300  # the scope's clock: the last five minutes
    for n in range(40):
        lcd_looks.SCOPE.note({"cpu": 10.0 + n * 2, "tx": 50.0}, at=start + n * 5)
    before = frame("scope")
    monkeypatch.setattr(lcd_looks, "SCOPE", lcd_looks._Scope())  # no history
    assert before.tobytes() != frame("scope").tobytes()


def test_seven_segments_pixel_text_and_words():
    img = Image.new("RGB", (200, 80), "#000000")
    draw = ImageDraw.Draw(img)
    right = lcd_looks.seven_segment(draw, 4, 4, "8:8 -", 30, 60, "#ffffff", "#111111")
    assert right > 70 and "#ffffff" in colours(img) and "#111111" in colours(img)
    assert lcd_looks.pixel_width("AB", 2) == 22 and lcd_looks.pixel_width("", 2) == 0
    end = lcd_looks.pixel_text(draw, 0, 70, "ok ~", 1, "#ff0000", max_w=12)
    assert end == 11 and "#ff0000" in colours(img)  # two letters fit; an unknown one is a "?"
    assert lcd_looks._spill("DRIVE SDB NEEDS A LOOK", 8) == ("DRIVE", "SDB NEEDS A LOOK")
    assert lcd_looks._clock_parts("3:07 PM") == ("3:07", "PM")
    assert lcd_looks._on("#ffffff", "w", "k") == "k" and lcd_looks._on("#000000", "w", "k") == "w"


def test_the_morning_papers_headline_in_plain_words():
    def said(stats, page=0, now=AT):
        return lcd_looks.headline(lcd_pil.scene_for({**STATS, **stats}, page, lcd_pil.palette({}), now, 0, "paper"))

    five = [{"name": f"d{n}", "health_label": "ok"} for n in range(5)]
    assert said({"disks": five}) == "All five drives are healthy"
    assert (
        said({"disks": five[:2]}) == "Both drives are healthy" and said({"disks": five[:1]}) == "The drive is healthy"
    )
    assert said({"disks": [*five[:2], {"name": "x", "health_label": "now_replace"}]}) == "One drive needs a look"
    assert said({"disks": [{"name": "x", "health_label": "soon_replace"}] * 2}) == "Two drives need a look"
    assert said({"lcd": {"held": "warning", "warning": "Backup failed"}}) == "Backup failed"
    assert said({"status": "1 WARN", "disks": []}) == "Sam's NAS says 1 warn"
    assert said({"storage": {"pct": 95}, "disks": []}) == "Storage is nearly full"
    assert said({"storage": {"pct": 85}, "disks": []}) == "Storage is filling up"
    assert said({"disks": []}, 2) == "5 KB/s in, 45 KB/s out"
    assert said({"disks": []}, 3) == "A card copy is under way"
    assert said({"disks": [], "copy_state": {}}, 3) == "The array is quiet"
    assert said({}, 4) == "Good morning, it is Tuesday 15 December"
    assert said({}, 4, NIGHT) == "Good night, it is Tuesday 15 December"
    assert said({"disks": []}) == "All is well on Sam's NAS"


# --- the app's gallery: the preview route draws a look ---------------------------------------------------


def test_the_preview_route_draws_a_look_and_the_screens_part(client, auth_headers, monkeypatch):
    monkeypatch.setattr(lcd_pil, "_PREVIEWS", {})
    with Z_STATE.lock:
        before = Z_STATE.cached_stats
        Z_STATE.cached_stats = {**STATS, "client_preferences": {"lcd_screen_look": "splitflap"}}
    monkeypatch.setattr(Z_STATE.lcd, "current_page", 0)
    monkeypatch.setattr(Z_STATE.lcd, "part", 0)
    asked: list[tuple] = []
    real = lcd_pil.cached_preview

    def spy(stats, page, prefs, now=None, part=0, look=None):
        asked.append((page, part, look))
        return real(stats, page, prefs, now, part, look)

    monkeypatch.setattr(lcd_pil, "cached_preview", spy)
    try:
        png = client.get("/api/lcd/preview.png?page=0&look=retro", headers=auth_headers)
        assert png.status_code == 200 and Image.open(io.BytesIO(png.content)).size == (640, 172)
        Z_STATE.lcd.part = 1
        client.get("/api/lcd/preview.png?page=0", headers=auth_headers)  # Showing now: the part on the screen
        client.get("/api/lcd/preview.png?page=2", headers=auth_headers)  # another page: its first part
        client.get("/api/lcd/preview.png?page=0&look=zzz", headers=auth_headers)  # an unknown look: as chosen
        assert asked == [(0, 0, "retro"), (0, 1, None), (2, 0, None), (0, 1, None)]
        assert client.get("/api/lcd/preview.png?look=Not-A-Look", headers=auth_headers).status_code == 422
    finally:
        with Z_STATE.lock:
            Z_STATE.cached_stats = before


def test_the_preview_is_kept_per_look_and_part(monkeypatch):
    calls: list[tuple] = []
    monkeypatch.setattr(lcd_pil, "_PREVIEWS", {})
    monkeypatch.setattr(
        lcd_pil,
        "preview_png",
        lambda stats, page=None, prefs=None, part=0, look=None: calls.append((part, look)) or b"png",
    )
    for part, look in ((0, "pet"), (0, "pet"), (1, "pet"), (0, "swiss"), (0, None)):
        lcd_pil.cached_preview(STATS, 0, {}, now=50.0, part=part, look=look)
    assert calls == [(0, "pet"), (1, "pet"), (0, "swiss"), (0, None)]
