from typing import Literal

from pydantic import BaseModel, Field


class LoginRequest(BaseModel):
    password: str
    username: str | None = None
    remember_me: bool = False
    mfa_code: str | None = None
    recovery_code: str | None = None
    mfa_token: str | None = None


class MfaChallengeRequest(BaseModel):
    mfa_token: str
    mfa_code: str | None = None
    code: str | None = None
    recovery_code: str | None = None


class MfaEnableRequest(BaseModel):
    secret: str
    code: str
    recovery_codes: list[str] = []
    current_password: str = ""
    current_code: str = ""  # needed when replacing an authenticator that is already on


class MfaDisableRequest(BaseModel):
    password: str | None = None
    code: str | None = None


class UserCreateRequest(BaseModel):
    # no leading dot: the username names the private folder <pool>/homes/<username>
    username: str = Field(..., min_length=2, max_length=32, pattern=r"^[a-zA-Z0-9_\-][a-zA-Z0-9_\-\.]*$")
    display_name: str | None = None
    # no min_length: the handler's password_problem says why a short one is refused, in the reader's language
    password: str
    email: str | None = None
    role_id: str = "share_user"
    storage_quota_bytes: int = 0
    # SET-19: the person chooses their own password when they first sign in
    must_change_password: bool = False
    # Kiboto OS: a new administrator is confirmed with the creating administrator's own password
    current_password: str | None = Field(default=None, max_length=1024)


class UserUpdateRequest(BaseModel):
    display_name: str | None = None
    email: str | None = None
    role_id: str | None = None
    status: str | None = None
    storage_quota_bytes: int | None = None
    preferences: dict | None = None
    # COMP-13: {"days": [0-6], "start": "HH:MM", "end": "HH:MM"}; {} removes the limit
    signin_hours: dict | None = None
    # Kiboto OS: making someone an administrator is confirmed with your own password
    current_password: str | None = Field(default=None, max_length=1024)


class UserPasswordChangeRequest(BaseModel):
    # no min_length: the handler's password_problem says why a short one is refused, in the reader's language
    new_password: str
    # required when changing your own password; on Kiboto OS also your own when resetting an administrator's
    current_password: str | None = None
    revoke_tokens: bool = False  # also revoke your own API tokens (SEC-36); always done for someone else


class SecurityUpdateRequest(BaseModel):
    current_password: str
    new_password: str | None = None
    username: str | None = None
    email: str | None = None


class FanConfigRequest(BaseModel):
    profile: str | None = None
    manual_pct: int | None = None
    ctrl_cpu_fan: bool | None = None
    temp_min: int | None = None
    temp_max: int | None = None
    zero_rpm_enabled: bool | None = None
    zero_rpm_nvme_ceiling: int | None = Field(default=None, ge=40, le=70)
    zero_rpm_stop_temp: int | None = Field(default=None, ge=25, le=45)
    zero_rpm_start_temp: int | None = Field(default=None, ge=30, le=55)
    zero_rpm_stop_delay: int | None = Field(default=None, ge=10, le=600)
    disk_hold_secs: int | None = Field(default=None, ge=5, le=300)
    cpu_hold_secs: int | None = Field(default=None, ge=5, le=300)
    curve_points: list[list[int]] | None = Field(default=None, max_length=12)
    nvme_curve_points: list[list[int]] | None = Field(default=None, max_length=12)
    cpu_curve_points: list[list[int]] | None = Field(default=None, max_length=12)
    zone1_curve_points: list[list[int]] | None = Field(default=None, max_length=12)
    zone2_curve_points: list[list[int]] | None = Field(default=None, max_length=12)


class FanPresetCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=40, pattern=r"^[a-zA-Z0-9_\-\s]+$")
    curve_points: list[list[int]] = Field(..., min_length=2, max_length=12)
    nvme_curve_points: list[list[int]] | None = Field(default=None, max_length=12)
    cpu_curve_points: list[list[int]] | None = Field(default=None, max_length=12)


class FanAcousticSweepRequest(BaseModel):
    step_duration: float | None = Field(default=5.0, ge=0.01, le=30.0)
    pwm_step: int | None = Field(default=25, ge=5, le=50)


class LedConfigRequest(BaseModel):
    power: str | None = None
    brightness: int | None = None
    color: str | None = None
    color2: str | None = None
    mode: str | None = None
    speed: int | None = None
    blend: bool | None = None  # Breathe, Flow, Chase and Flashing move into the second colour
    reactive: bool | None = None
    night_mode: bool | None = None
    night_start: str | None = None
    night_end: str | None = None


class ScreenConfigRequest(BaseModel):
    power: bool | str | None = None
    brightness: int | None = Field(default=None, ge=0, le=100)
    night_mode: bool | None = None
    night_start: str | None = Field(default=None, pattern=r"^\d{1,2}:\d{2}$")
    night_end: str | None = Field(default=None, pattern=r"^\d{1,2}:\d{2}$")
    night_brightness: int | None = Field(default=None, ge=0, le=100)
    # the Front screen app (frontcv-a, backend/services/front_screen.py): the pages that turn, in order,
    # those taken off, and whether a drive or backup warning holds the screen until someone has looked
    page_order: list[str] | None = Field(default=None, max_length=12)
    pages_off: list[str] | None = Field(default=None, max_length=12)
    warnings_front: bool | None = None
    # frontcv-b: turn the screen off after this many quiet seconds (0: never; hardware/screen.py IDLE_CHOICES)
    idle_off: Literal[0, 600, 1800, 3600] | None = None


class ButtonConfigRequest(BaseModel):
    enabled: bool | None = None
    action: str | None = None
    source: str | None = None
    dest: str | None = None
    use_exif: bool | None = None
    on_collision: str | None = None
    auto_ingest: bool | None = None
    require_confirmation: bool | None = None
    verify_checksum: bool | None = None


class StartCopyRequest(BaseModel):
    source: str | None = None
    dest: str | None = None
    use_exif: bool | None = None


class EjectMediaRequest(BaseModel):
    slot: str = "sd"


class CopyConfirmRequest(BaseModel):
    # anything but skip or cancel used to mean overwrite, so a typo replaced files
    action: str = Field(..., pattern="^(skip|overwrite|cancel)$", description="'skip', 'overwrite', or 'cancel'")


class WallpaperSelectRequest(BaseModel):
    # The UI historically sent `filename`; accept either. Empty/None clears.
    name: str | None = Field(default=None, max_length=255)
    filename: str | None = Field(default=None, max_length=255)


class WallpaperRenameRequest(BaseModel):
    old_name: str = Field(..., max_length=255)
    new_name: str = Field(..., max_length=255)
    # one of the person's own pictures, not the shared set (per-person wallpaper, 3 Dec)
    own: bool = False


class MkdirRequest(BaseModel):
    path: str = Field(..., max_length=4096)


class ScreenPreset(BaseModel):
    """A front-screen layout someone saved as their own preset (#71)."""

    order: list[str] = Field(default_factory=list, max_length=32)
    vis: dict[str, bool] = Field(default_factory=dict)
    sizes: dict[str, str] = Field(default_factory=dict)


class LayoutRequest(BaseModel):
    order: list[str] = Field(default_factory=list, max_length=32)
    vis: dict[str, bool] = Field(default_factory=dict)
    sizes: dict[str, str] = Field(default_factory=dict)
    clock_format: str = Field(default="24", pattern=r"^(12|24)$")
    timezone: str = Field(default="America/New_York", max_length=64, pattern=r"^[A-Za-z0-9_+\-/]+$")
    style: str = Field(default="classic", pattern=r"^(classic|streamline)$")
    my_preset: ScreenPreset | None = None  # left out: the one saved before stays


class StateRequest(BaseModel):
    fb: bool | None = None


class LcdPageRequest(BaseModel):
    page: int | None = Field(default=None, ge=0, le=4)  # 4: the clock page (front_screen.PAGES)
    cycle_seconds: int | None = Field(default=None, ge=0, le=300)
    hold: bool | None = None  # the Front screen app's pause: the page stays a while, or turns again


class SystemProfileRequest(BaseModel):
    profile: str = Field(..., pattern=r"^(auto|quiet|balanced|performance)$")


class DockerActionRequest(BaseModel):
    action: str = Field(..., pattern=r"^(start|stop|restart|pause|unpause)$")


class DiskSmartTestRequest(BaseModel):
    dev: str = Field(default="sda", max_length=64)
    test_type: str = Field(default="short", pattern=r"^(short|long|conveyance|offline)$")
