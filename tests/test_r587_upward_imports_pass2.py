"""Regression tests for r587 upward-import cleanup (core drive_* modules & disks/users_db hooks)."""


def test_core_aliases_for_drive_modules():
    from backend import drive_acks as core_acks
    from backend import drive_health as core_health
    from backend import drive_notes as core_notes
    from backend.services import drive_acks as svc_acks
    from backend.services import drive_health as svc_health
    from backend.services import drive_notes as svc_notes

    assert core_health is svc_health
    assert core_notes is svc_notes
    assert core_acks is svc_acks


def test_disks_and_users_db_hook_wiring():
    from backend import users_db
    from backend.hardware import disks
    from backend.services import drive_alerts, notifications, samba_engine, security_alerts

    assert disks._VERDICT_ALERT_HOOK is drive_alerts._dispatch_drive_verdict
    assert disks._SEND_NOTIFICATION_HOOK is notifications._disk_notify_dispatch
    assert disks._ALERT_TEXT_HOOK is notifications._disk_alert_text
    assert security_alerts._dispatch_security_alert in users_db._SECURITY_EVENT_HOOKS
    assert users_db._SAMBA_ENGINE_GETTER is samba_engine._users_db_samba_engine
    assert users_db._SAMBA_REFRESH_HOOK is samba_engine._users_db_refresh_access

    # Safe no-op behavior when hooks are unset
    orig_send = disks._SEND_NOTIFICATION_HOOK
    try:
        disks.register_notification_hooks(None, None)
        assert disks.send_notification("title", "msg") is None
    finally:
        disks.register_notification_hooks(orig_send, notifications._disk_alert_text)

    orig_smb, orig_ref = users_db._SAMBA_ENGINE_GETTER, users_db._SAMBA_REFRESH_HOOK
    try:
        users_db.register_samba_hooks(None, None)
        assert users_db._samba_engine() is None
        users_db._refresh_samba_access()
    finally:
        users_db.register_samba_hooks(orig_smb, orig_ref)
