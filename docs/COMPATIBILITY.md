# Compatibility with each Unraid and TrueNAS release

Kiboto reads Unraid's and TrueNAS's own state: on Unraid the emhttp files `var.ini`, `disks.ini` and
`shares.ini`; on TrueNAS the JSON-RPC or legacy REST answers for pools, datasets, SMB and NFS shares, and snapshots. A
release that changes those can break Kiboto quietly, so a verified line needs a **recording** of what a real machine answered. The tests replay those recordings on each commit. Mocked responses alone do not qualify a release line.

## Recordings

They live in `tests/compat/<platform>/<version>/` and are made with:

```bash
python scripts/compat_capture.py unraid            # on the Unraid box, or with --emhttp <folder>
python scripts/compat_capture.py truenas --url https://truenas.local
```

For TrueNAS use a consenting test system with sample pools, filesystem datasets, SMB and NFS
shares and snapshots with a numeric creation property. Use the project Python dependencies, a trusted server certificate and a
read-only account. Supply `TRUENAS_USER` and `TRUENAS_API_KEY` privately through the environment.
The recorder uses JSON-RPC over WSS at `/api/current`. For older releases with the REST API
use `--legacy-rest` over HTTPS. The recorder refuses empty result groups and existing recording
directories. Use `--out` to check a new capture privately before adding reviewed fixtures.

Each folder must match the captured version in TrueNAS `version.json` or Unraid `emhttp/var.ini`.
The release check rejects symlinked folders and recording files. Capture a fresh recording for
each release. TrueNAS capture rejects unrecognized pool status text before writing any files.

The recorder keeps the release number and the fields Kiboto reads. The host name
becomes `tower`, serial numbers stable fakes (`DISK-1A2B3C4D`), shares, pools and datasets `share_1`,
`pool_1`, `pool_1/ds_1`, comments go, and sizes, usage, temperatures and counters are replaced with
neutral numbers that keep their relations. Read a recording before committing it.

`tests/test_b9_compat_recordings.py` runs the Unraid parsers (array state, disk roles, pools, shares)
over each Unraid recording; `tests/test_b9_compat_capture.py` replays each TrueNAS recording through
Kiboto's TrueNAS client. The standalone release check uses the same offline replay and requires
the project Python dependencies when TrueNAS recordings are present. The release counts only when
the client parses pools, filesystem datasets, both share types and snapshots with creation times.

## New releases

Each night, **Nightly compatibility recordings** (`scripts/compat_trains.py`) reads Unraid's release
list and TrueNAS's release tags and lists the two newest lines of each with or without a recording.
An empty release feed or a missing Unraid recording fails the check. Missing TrueNAS recordings
are **unverified** and produce a warning. Simulated tests cannot qualify a release. Once reviewed
recordings cover both current TrueNAS lines, set the repository variable
`REQUIRE_TRUENAS_RECORDINGS` to `true` to enforce coverage every night. For a release check, run
`python scripts/compat_trains.py --require-truenas` to fail on either platform's missing evidence.
