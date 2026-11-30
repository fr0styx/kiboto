"""Regression tests for r588 upward-import cleanup (generic_linux Samba/NFS provider hooks)."""

import pytest


def test_generic_linux_samba_and_nfs_providers_registered():
    from backend.hardware.pal import generic_linux as gl
    from backend.services import nfs_engine, samba_engine

    assert gl._SAMBA_PROVIDER["get_engine"] is samba_engine._users_db_samba_engine
    assert gl._SAMBA_PROVIDER["share_config_cls"] is samba_engine.SambaShareConfig
    assert gl._NFS_PROVIDER["get_engine"] is nfs_engine._pal_nfs_engine
    assert gl._NFS_PROVIDER["export_rule_cls"] is nfs_engine.NfsExportRule
    assert isinstance(gl._nfs_can_serve(), bool)
    assert isinstance(gl._nfs_home_network(), str)
    assert gl._nfs_export_rule_cls() is nfs_engine.NfsExportRule
    assert gl._samba_share_config_cls() is samba_engine.SambaShareConfig


def test_generic_linux_provider_unregistered_fallbacks():
    from backend.hardware.pal import generic_linux as gl

    orig_smb = dict(gl._SAMBA_PROVIDER)
    orig_nfs = dict(gl._NFS_PROVIDER)
    try:
        gl._SAMBA_PROVIDER.clear()
        gl._NFS_PROVIDER.clear()
        assert gl._nfs_can_serve() is False
        assert gl._nfs_home_network() == "192.168.0.0/16"
        assert gl._samba_validate_share_path("/mnt/storage/a") == "/mnt/storage/a"
        with pytest.raises(RuntimeError, match="NFS provider"):
            gl._nfs_engine()
        with pytest.raises(RuntimeError, match="NFS provider"):
            gl._nfs_export_rule_cls()
        with pytest.raises(RuntimeError, match="Samba provider"):
            gl._samba_engine()
        with pytest.raises(RuntimeError, match="Samba provider"):
            gl._samba_share_config_cls()
    finally:
        gl._SAMBA_PROVIDER.update(orig_smb)
        gl._NFS_PROVIDER.update(orig_nfs)
