import time
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Path
from pydantic import BaseModel, Field, model_validator

from backend.auth import AuthenticatedPrincipal, get_current_principal, refuse_unless_person, require_scope
from backend.services.notifications import (
    load_notification_config,
    mask_notification_config,
    person_language,
    save_notification_config,
    switch_sending,
    test_notification,
    test_single_channel,
    who_is_told,
)

router = APIRouter(prefix="/notifications", tags=["Notifications & Alerts"])


class NotificationConfigModel(BaseModel):
    enabled: bool = False
    unraid_notify: bool = True

    # Discord
    discord_enabled: bool = False
    discord_webhook_url: str = Field(default="", max_length=512)

    # Telegram
    telegram_enabled: bool = False
    telegram_bot_token: str = Field(default="", max_length=256)
    telegram_chat_id: str = Field(default="", max_length=128)

    # SMTP / Email
    email_enabled: bool = False
    smtp_host: str = Field(default="", max_length=256)
    smtp_port: int = Field(default=587, ge=1, le=65535)
    smtp_user: str = Field(default="", max_length=256)
    smtp_pass: str = Field(default="", max_length=256)
    smtp_tls: bool = True
    email_from: str = Field(default="", max_length=256)
    email_to: str = Field(default="", max_length=256)

    # ntfy
    ntfy_enabled: bool = False
    ntfy_url: str = Field(default="https://ntfy.sh", max_length=256)
    ntfy_topic: str = Field(default="", max_length=128)
    ntfy_token: str = Field(default="", max_length=256)

    # Generic Webhook
    webhook_enabled: bool = False
    webhook_url: str = Field(default="", max_length=512)

    # Raw Apprise URLs; on unless switched off, so addresses saved before the switch keep sending (SET-14)
    apprise_enabled: bool = True
    apprise_urls: list[str] = Field(default_factory=list)
    # older setup wizards sent the address as "urls"; it is folded into apprise_urls (REL-6)
    urls: list[str] = Field(default_factory=list, exclude=True)

    @model_validator(mode="after")
    def _fold_urls(self):
        for u in self.urls:
            if u and u.strip() and u.strip() not in self.apprise_urls:
                self.apprise_urls.append(u.strip())
        return self

    # Event triggers
    notify_on_smart: bool = True
    notify_on_temp: bool = True
    notify_on_fan: bool = True
    notify_on_ups: bool = True
    notify_on_copy: bool = True
    notify_on_container: bool = True
    notify_on_backup: bool = True
    # Drive Health's switch per kind of drive alert, under notify_on_smart ("All drive alerts")
    drive_alert_verdict: bool = True
    drive_alert_check: bool = True
    drive_alert_hot: bool = True
    drive_alert_life: bool = True
    drive_alert_list: bool = False

    # Thresholds & Cooldown
    hdd_temp_threshold: int = Field(default=50, ge=30, le=80)
    cpu_temp_threshold: int = Field(default=80, ge=40, le=105)
    cooldown_seconds: int = Field(default=1800, ge=60, le=86400)

    # Daily summary (Batch 6) and the weekly health report (B12a, FEAT-05)
    digest_mode: Literal["off", "daily"] = "off"
    digest_hour: int = Field(default=8, ge=0, le=23)
    weekly_report: bool = True
    drive_digest: bool = False  # the monthly drive report (off unless turned on)
    # the language alerts are written in (NUX-3)
    language: Literal["en", "de", "es", "fr", "zh"] = "en"
    # somebody used the switch "Send alerts" itself: turned off, phones are not told either. Never part of what
    # GET answers, so a form that is sent back whole does not say it.
    switched_by_hand: bool = Field(default=False, exclude=True)


class TestChannelRequest(BaseModel):
    channel: str = Field(..., description="Channel name: discord, telegram, email, ntfy, webhook, apprise_raw, unraid")
    config: dict[str, Any] = Field(default_factory=dict, description="Configuration parameters for the channel")


@router.get("/config", dependencies=[Depends(require_scope("system:config"))])
def get_notifications():
    """Retrieve current notification settings with sensitive credentials masked."""
    return _shown()


def _shown() -> dict[str, Any]:
    cfg = load_notification_config()
    return {**mask_notification_config(cfg), "told": who_is_told(cfg)}


@router.post("/config", dependencies=[Depends(require_scope("system:config"))])
def update_notifications(req: NotificationConfigModel):
    """Save notification settings, preserving existing secrets when masked."""
    from backend.services.ssrf_guard import validate_apprise_url

    for url_val, label in [
        (req.discord_webhook_url, "Discord Webhook"),
        (req.webhook_url, "Webhook"),
        (req.ntfy_url, "ntfy"),
    ]:
        if url_val and url_val.strip() and url_val.strip() != "https://ntfy.sh":
            ok, err = validate_apprise_url(url_val.strip())
            if not ok:
                raise HTTPException(status_code=400, detail=f"Invalid {label} URL: {err}")

    for u in req.apprise_urls:
        if u and u.strip():
            ok, err = validate_apprise_url(u.strip())
            if not ok:
                raise HTTPException(status_code=400, detail=f"Invalid Apprise URL '{u}': {err}")
    _check_mail_host(req.smtp_host)

    data = req.model_dump()
    # the switches for a kind of alert are changed on Alerts too (notification_alerts.py): one that was not sent
    # stays as it is
    kept = [k for k in data if k.startswith("notify_on_") and k not in req.model_fields_set]
    phones = switch_sending(req.enabled, req.switched_by_hand) if "enabled" in req.model_fields_set else {}
    save_notification_config({**{k: v for k, v in data.items() if k not in kept}, **phones})
    return {"status": "ok", "config": _shown()}


def _check_mail_host(host: Any) -> None:
    """The mail server must not be this machine or a cloud's metadata service (ssrf_guard)."""
    from backend.services.ssrf_guard import validate_mail_host

    ok, err = validate_mail_host(str(host or ""))
    if not ok:
        raise HTTPException(status_code=400, detail=f"Invalid mail server: {err}")


def _check_urls(cfg: dict[str, Any] | None) -> None:
    """The addresses a test sends to pass the same check as saved ones (ssrf_guard)."""
    from backend.services.ssrf_guard import validate_apprise_url

    _check_mail_host((cfg or {}).get("smtp_host"))
    for key, value in (cfg or {}).items():
        values = value if isinstance(value, list) else [value]
        if not (str(key).endswith("_url") or str(key).endswith("_urls")):
            continue
        for url in values:
            url = str(url or "").strip()
            if url and url != "https://ntfy.sh":
                ok, err = validate_apprise_url(url)
                if not ok:
                    raise HTTPException(status_code=400, detail=f"Invalid URL in {key}: {err}")


@router.post("/test", dependencies=[Depends(require_scope("system:config"))])
def trigger_test_notification(
    custom_cfg: dict[str, Any] | None = None, principal: AuthenticatedPrincipal = Depends(get_current_principal)
):
    """Dispatch an immediate test alert across all configured channels, in the language of who
    sent it (else the household's)."""
    _check_urls(custom_cfg)
    res = test_notification(custom_cfg, lang=person_language(principal.username))
    return res


@router.post("/test-channel", dependencies=[Depends(require_scope("system:config"))])
def trigger_test_channel(req: TestChannelRequest, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Test a specific notification channel with latency telemetry and detailed diagnostic feedback."""
    _check_urls(req.config if isinstance(req.config, dict) else None)
    return test_single_channel(req.channel, req.config, lang=person_language(principal.username))


class MyAlertsIn(BaseModel):
    ntfy_topic: str = ""
    email: str = ""
    events: list[str] = []
    min_level: str = "warning"


@router.get("/notifications/me")
def get_my_alerts(principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """This person's own alerts: where they go and which kinds (Batch 6). `events` lists only the
    kinds their rights allow: alerts about the machine need a role that can see the system."""
    from backend.services.notifications import get_route, kinds_for

    kinds = kinds_for(list(principal.scopes or []))
    route = get_route(principal.username)
    route = {**route, "events": [e for e in route.get("events") or [] if e in kinds]}
    return {"route": route, "events": kinds}


@router.put("/notifications/me")
def put_my_alerts(req: MyAlertsIn, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    from backend.services.notifications import kinds_for, set_route

    refuse_unless_person(principal)  # where a person's alerts go is theirs to choose, not an API token's
    kinds = kinds_for(list(principal.scopes or []))
    try:
        return {
            "route": set_route(principal.username, req.ntfy_topic, req.email, req.events, req.min_level, allowed=kinds)
        }
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from None


class MyTestOut(BaseModel):
    sent: dict[str, bool] = Field(description="Each of the person's own ways tried (phone, ntfy, email): delivered")


@router.post("/notifications/me/test", response_model=MyTestOut)
def test_my_alerts(principal: AuthenticatedPrincipal = Depends(get_current_principal)) -> MyTestOut:
    """Notification Center › Settings › Send me a test: a test to the person's own phones with the
    Kiboto app, their ntfy topic and their e-mail (never the household's channels)."""
    from backend.services.notifications import test_person

    refuse_unless_person(principal)
    return MyTestOut(sent=test_person(principal.username))


class MyNewsDetails(BaseModel):
    alert: str = Field(description="The kind: files_shared or files_upload")
    title_key: str = ""
    msg_key: str = ""
    params: dict[str, Any] = {}


class MyNewsItem(BaseModel):
    id: str
    ts: float
    level: str
    link: str = Field(description="The place it opens (files)")
    title: str
    message: str
    read: bool
    group: str = Field(description="What it is about: lines with the same one are one card")
    about: str = Field(default="", description="The folder it is about")
    details: MyNewsDetails


class MySignins(BaseModel):
    new_devices: list[dict[str, Any]] = Field(description="As in GET /api/activity/mine/attention")
    wrong_passwords: dict[str, Any] | None = None


class SilenceOut(BaseModel):
    at: float = Field(description="When it was silenced")
    until: float = Field(description="Until when; 0: until the person turns it back on")
    rank: int = Field(description="How serious what was silenced is: 0 news, 1 warning, 2 error, 3 critical")
    week: bool = Field(description="An alert that can be silent for a week at most")
    title: str = Field(description='Its English name ("" for the person\'s own sign-ins)')
    text: dict[str, Any] = Field(default={}, description="The message key and values of that name")
    about: str = Field(default="", description='The one it is about ("Jellyfin"), where the kind has several')
    exact: bool = Field(default=False, description="Only the same alert word for word")


class MyNewsOut(BaseModel):
    items: list[MyNewsItem] = Field(description="The person's own news of the last 30 days, newest first")
    events_seen: float = Field(description="Everything in the bell reported up to then is read (Mark all read)")
    events_read: dict[str, float] = Field(description="Cards marked read: an entry's group to its newest read report")
    signins: MySignins = Field(description="The person's own sign-ins that need a look and are not marked as theirs")
    silenced: dict[str, SilenceOut] = Field(description="What the person silenced, by an entry's group")


class MyNewsReadIn(BaseModel):
    ids: list[str] = Field(default=[], max_length=200, description="The lines to mark read")
    all: bool = Field(default=False, description="Mark every line read")


class MyNewsReadOut(BaseModel):
    changed: int


@router.get("/notifications/me/news", response_model=MyNewsOut)
def my_news_list(principal: AuthenticatedPrincipal = Depends(get_current_principal)) -> MyNewsOut:
    """The person's own news in their bell (notifcv-d): a folder shared with them, files that came in
    through their upload link; what they marked read or silenced in the bell, on whichever device; and their own
    sign-ins that need a look, which the bell counts. Only the caller's own: there is no way to name another person."""
    from backend.services import activity_timeline, my_news, notif_prefs, silences

    refuse_unless_person(principal)
    prefs = my_news.read_marks(principal.username)
    user = notif_prefs.user_of(principal.username) or {}
    return MyNewsOut(
        items=[MyNewsItem.model_validate(i) for i in my_news.mine(principal.username)],
        signins=MySignins.model_validate(activity_timeline.attention_left(user, time.time())),
        silenced=_silenced(silences.of(user)),
        **prefs,
    )


@router.post("/notifications/me/news/read", response_model=MyNewsReadOut)
def my_news_read(
    req: MyNewsReadIn, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> MyNewsReadOut:
    """Marks the person's own news read: the lines named, or all (Mark all read)."""
    from backend.services import my_news

    refuse_unless_person(principal)
    return MyNewsReadOut(changed=my_news.mark_read(principal.username, None if req.all else req.ids))


def _silenced(kept: dict[str, dict[str, Any]]) -> dict[str, SilenceOut]:
    return {group: SilenceOut.model_validate(s) for group, s in kept.items()}


class SilenceListed(SilenceOut):
    group: str = Field(description="What it is about: an entry's group, signin.device or signin.wrong")
    since: int | None = Field(description="How often it was reported since; none for the person's own sign-ins")


class SilencedOut(BaseModel):
    silenced: dict[str, SilenceOut]


class SilencedListOut(BaseModel):
    items: list[SilenceListed] = Field(description="What the person silenced, the newest first")


class SilenceIn(BaseModel):
    span: Literal["hour", "day", "week", "ever"] = Field(description='How long; "ever": until it is turned back on')


SilenceGroup = Annotated[str, Path(pattern=r"^([0-9a-f]{16}|signin\.(device|wrong))$")]


@router.get("/notifications/me/silenced", response_model=SilencedListOut)
def my_silences(principal: AuthenticatedPrincipal = Depends(get_current_principal)) -> SilencedListOut:
    """What the person silenced in their bell (Settings › For me › Silenced for me). Only the caller's own."""
    from backend.services import my_silences

    refuse_unless_person(principal)
    return SilencedListOut(items=[SilenceListed.model_validate(s) for s in my_silences.listed(principal.username)])


@router.put("/notifications/me/silenced/{group}", response_model=SilencedOut)
def silence_mine(
    group: SilenceGroup, req: SilenceIn, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> SilencedOut:
    """Silences what a card in the person's bell is about, for them alone: not counted, no push, no e-mail;
    it stays in History, and comes through when it gets worse. A failing drive, trouble with a pool, a
    strange sign-in and a power cut: for a week at most."""
    from backend.services import my_silences

    refuse_unless_person(principal)
    try:
        return SilencedOut(silenced=_silenced(my_silences.silence(principal.username, group, req.span)))
    except LookupError:
        raise HTTPException(status_code=404, detail="That alert is not in your notifications.") from None
    except my_silences.TooLong:
        raise HTTPException(status_code=400, detail="This alert can be silent for a week at most.") from None
    except my_silences.TooMany as e:
        detail = f"{e} silenced alerts are the most there can be. Turn one back on in the notification settings."
        raise HTTPException(status_code=409, detail=detail) from None


@router.delete("/notifications/me/silenced/{group}", response_model=SilencedOut)
def tell_me_again(
    group: SilenceGroup, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> SilencedOut:
    """Ends one of the person's silences: the alert counts and is sent to them again."""
    from backend.services import my_silences

    refuse_unless_person(principal)
    return SilencedOut(silenced=_silenced(my_silences.tell_again(principal.username, group)))


class FrigateEventsIn(BaseModel):
    enabled: bool | None = None
    url: str | None = Field(default=None, max_length=200)
    labels: list[str] | None = Field(default=None, max_length=10)
    cameras: list[str] | None = Field(default=None, max_length=64)
    min_score: float | None = Field(default=None, ge=0, le=1)
    cooldown_min: int | None = Field(default=None, ge=1, le=240)


@router.get("/frigate", dependencies=[Depends(require_scope("system:config"))])
def get_frigate_events() -> dict[str, Any]:
    """Frigate's detections as camera alerts (COMP-11): on or off, which objects and cameras."""
    from backend.services import frigate_events

    return {**frigate_events.public(), "choices": list(frigate_events.LABELS), "installed": frigate_events.installed()}


@router.put("/frigate", dependencies=[Depends(require_scope("system:config"))])
def put_frigate_events(req: FrigateEventsIn) -> dict[str, Any]:
    from backend.services import frigate_events

    try:
        return frigate_events.save_settings(**req.model_dump(exclude_none=True))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


class FrigateTestIn(BaseModel):
    url: str | None = Field(default=None, max_length=200)


@router.post("/frigate/test", dependencies=[Depends(require_scope("system:config"))])
def test_frigate_events(req: FrigateTestIn | None = None) -> dict[str, Any]:
    """Whether Frigate answers at the given or saved address, its version and its cameras."""
    from backend.services import frigate_events

    if req is not None and req.url is not None:
        return frigate_events.check_connection(url=req.url)
    return frigate_events.check_connection()
