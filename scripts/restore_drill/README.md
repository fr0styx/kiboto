# Restore a private Gitea attachment

Run this opt-in integration test on a disposable Linux runner with Python 3.12+, local Docker Engine, and a writable temporary directory visible to Docker. Use a trusted checkout. Run commands from the repository root.

## Prepare the runner

The build and pulls require network access on a cold runner. Skip this step if the images are available. The test uses the catalogue digest for Gitea and fixed image digests for PostgreSQL 16 and MariaDB 11.4.

```sh
set -eu
docker compose -f docker-compose.dev.yml --profile test build kiboto-test
python3 scripts/restore_drill/run.py --images | while read -r image; do
    docker pull "$image"
done
```

## Run offline

```sh
python3 scripts/restore_drill/run.py --run
```

For a CI matrix, append `--engine postgres` or `--engine mariadb` to both Python commands. The process exits nonzero on a missing image or a failed check. A successful run prints a PASS line for each engine. Allow several minutes for setup, database migrations and recovery. Ordinary pytest runs only the mocked safety checks in `tests/test_restore_drill.py`.

## What the drill proves

1. A synthetic Gitea user creates a private repository and uploads a tiny PNG to a release. Anonymous download must fail. An HTML form login with a fresh cookie jar must allow the download.
2. The harness stops Gitea and leaves its database running. Kiboto discovers the database on a folder-backed named volume and app files on a bind mount. It runs the real export command, backs up with Restic and restores the app folder to an empty directory. The test checks the settings snapshot, database export status, recovery coverage, unreadable files, SQL bytes and application configuration.
3. The harness removes both source containers, imports the restored SQL into a new database on tmpfs and starts a new Gitea container from the recovered data folder. The restored server must authenticate the original database account and reject an incorrect password. The original Gitea identity must sign in again. The SQL attachment UUID, release and attachment IDs, private link and image bytes must match.

The harness supplies synthetic Compose labels, translates Docker mount paths into the worker's view and relays the selected dump through the host Docker CLI. Containers receive no Docker socket or published ports. Gitea and the HTTP client share the database's disconnected loopback interface. The test generates credentials for each run and removes the temporary directory, named volume and containers on exit. A forced runner shutdown can bypass cleanup, so use disposable runners.

Kiboto performs the backup and file restore. Stopping and relaunching Gitea and importing SQL are explicit harness steps. This exercise does not cover an unattended OS reinstall, recovery from raw database files or writes during backup.
