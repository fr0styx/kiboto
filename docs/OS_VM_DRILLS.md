# Offline OS release trials

**Both trials still need to be run.** The automated tests use simulated firmware, release files
and guest messages. They supply no release evidence. Keep the results private with the candidate
digest, fixture details, trial date and reviewer. A missing checkpoint, timeout or failure holds the
candidate. Use a new evidence directory for each attempt.

Use a dedicated offline lab account without root or device privileges. Install Python 3.12 or newer,
QEMU for x86-64 with TCG and cosign with its trusted roots cached in advance. Obtain the original
public release files before disconnecting the lab. Keep each tag's `SHA256SUMS` and
`SHA256SUMS.sigstore.json` beside its assets under `releases/<tag>/`. The tools verify the exact
tag's CI identity and the checksum of each private copy. Neither guest has a network adapter.
Allow temporary space for all assets and a full copy of the raw disk under `/tmp`.

## Published installer with Secure Boot

Install Debian's OVMF package with the 4M Secure Boot firmware and Microsoft key template,
and Tesseract with English text recognition. Put the published `kiboto-<tag>-install.iso`
in the tag directory. Set `CANDIDATE` to the actual release tag including the leading v.

```sh
python3 scripts/public_iso_check.py "$CANDIDATE" evidence-boot \
    --secure-boot-offline "releases/$CANDIDATE"
```

The VM boots the unchanged read-only CD through OVMF and its own menu. It has no system disk,
extra kernel, initrd or supplied installation answers. The check requires the keyboard question,
then switches to the installer's second console to read the kernel's Secure Boot status.
Inspect both screenshots and the JSON report. A positive kernel message is required even when
the firmware looks correct. This covers boot to the installer. Installation, boot from the
installed disk and key enrollment for ZFS still need their separate checks.

## Interrupted upgrade and revert

Use two published release tags in increasing order. Each directory needs the corresponding
`kiboto-<tag>-native-amd64.tar.zst`. The source must support native bundles. The candidate
must support checked reverts and the guard against starting during restore. An older candidate
without those safeguards cannot pass this trial.

Prepare a **new, disposable BIOS VM** with a single raw virtio system disk, a normal installation
of the source release, synthetic data only, the default port 8082, Zstandard, tar, and all
Debian dependencies already installed, including systemd and `busctl`. Turn off health reporting and automatic updates in this
fixture. Use a controlled lab image with no credentials or production copies. Only inside the
fixture, place `scripts/signed_update_guest.py` at `/root/signed_update_guest.py` and enable
this guest unit as `kiboto-drill.service` before shutting down the fixture.

```ini
[Unit]
Description=Disposable Kiboto recovery trial
After=kiboto-door.service systemd-udev-trigger.service
ConditionPathExists=/dev/virtio-ports/org.kiboto.drill

[Service]
WorkingDirectory=/opt/kiboto/current
EnvironmentFile=-/opt/kiboto/current/build.env
EnvironmentFile=-/etc/kiboto/kiboto.env
Environment=DATA_DIR=/var/lib/kiboto POOL_PATH=/mnt/storage PYTHONPATH=/opt/kiboto/current
ExecStart=/opt/kiboto/current/venv/bin/python /root/signed_update_guest.py

[Install]
WantedBy=multi-user.target
```

Set `SOURCE` and `CANDIDATE` to the tags and use the powered-off fixture's regular raw file.

```sh
python3 scripts/signed_update_drill.py "$SOURCE" "$CANDIDATE" releases fixture.raw \
    evidence-cuts --disposable-vm
```

The harness boots a fresh private copy four times. A private virtio port connects the guest to
the process that started it. The guest checks its virtual machine identity, matches installed
updater files to the signed bundles, then runs the release's actual prepare, apply and back
helpers. It pauses the helper at the release link switch. At each cut the guest flushes writes
and the harness kills only that QEMU child. The next boot exercises the installed recovery service.

1. Cut after the update changes the release link, with the recovery record still present.
2. Require the candidate, an updated result and the original test file. Change that file, then
   interrupt Revert after it restores old data and before it changes the link, with startup blocked. The guest verifies
   the loaded systemd conditions for both markers and checks that the web service is inactive.
3. Require the candidate and the changed file back, with a not_reverted result. Retry Revert to completion.
4. Require the original release and file, a reverted result, a healthy web service and root service reporting the original version,
   and both recovery markers gone.

Check all four stages and both bundle digests in `result.json`. This isolates recovery at durable
boundaries. It does not cover interrupted storage writes, a physical power loss, registry downloads,
or the web request that starts the update. Keep those trials separate.
