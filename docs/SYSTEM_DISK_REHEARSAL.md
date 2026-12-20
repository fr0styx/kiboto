# Rehearsing recovery after a system disk fails

From the repository root, run the test in the isolated development image.

```sh
docker compose -f docker-compose.dev.yml --profile test run --rm kiboto-test tests/test_system_disk_recovery.py
```

The test creates an encrypted settings copy on a synthetic pool, takes the original data directory offline and discovers the copy from a fresh installation. It checks the pre-restore snapshot, staging, startup application, account password, removal of old sessions, share permissions, pool record and unchanged sample file. A second startup must keep later edits and leave forced pool adoption off.

## Checks on a disposable machine

Use dedicated test disks and synthetic data. Keep the original system disk disconnected during recovery. Follow [A new system disk](KIBOTO_OS.md#a-new-system-disk) and record the build and outcomes without recording passwords or keys.

1. Verify that setup boots from the replacement system disk and finds the existing pool without initializing it. Test plain and encrypted pools separately, including the pool's own recovery key when required.
2. Verify administrator confirmation, key adoption on the target hardware and automatic pool mounting after restart. Compare the pool ID and sample file hash with the originals.
3. Sign in to Kiboto and check access from a separate SMB client. Confirm read-only, write and denied access for different accounts. Check that apps start with the original data.
4. Change a setting, restart again and confirm the setting remains and the pool returns normally.

The automated test substitutes host services, hardware key storage, drive discovery and mounts. It calls startup functions directly, so boot, hardware and network share checks still require the disposable machine.
