# Releasing Kiboto

**Every release is the latest as soon as its checks pass** (since 1 Dec 2026; before, a release
spent three days on beta and Stable was a weekly train). The release job starts the **Promote
release** workflow for its own version: it installs Kiboto OS from the release's install image in
a fresh virtual machine, verifies the image signature and moves `:latest`, `:stable` and `:X.Y` to
the same signed digest (it never rebuilds), then marks the GitHub release as the latest. Until
that run finishes, the release is a pre-release (its image is tagged `:beta`).

| Image tag | What it is | Who gets it |
|---|---|---|
| `:edge`, `:main` | every commit on `main` that passes CI | the Edge channel |
| `:preview` | once a day, the newest commit on `main` that passed every check, the Kiboto OS install, update and Secure Boot tests included (`.github/workflows/os-nightly.yml`) | the Preview channel |
| `:beta`, `:X.Y.Z` | the newest version tag while promotion checks run (once approved) | legacy Beta installs from before Preview until they switch to Stable or Preview |
| `:latest`, `:stable`, `:X.Y` | the newest release whose promotion passed | the Stable channel (default) and Compose files that pin `:latest` |

Each tag also exists with `-core` for the core image. The channel is chosen under Settings →
System → Updates and kept on the server; until someone chooses, `UPDATE_CHANNEL`
decides.

## Channel checks and staged offers

Stable ignores drafts and prereleases. If the registry reports different digests for the
channel and that version, Kiboto waits for them to agree.

Preview replaced Beta on 22 Dec 2026 (Beta offered a release only about an hour before
Stable). Each night `.github/workflows/os-nightly.yml` installs main's newest build in
virtual machines (a fresh install, the update from the last release, Secure Boot). When
every job passed and the commit's own CI run passed, its last job verifies the build's
signature (CI on `main`, as for `:edge`), moves `:preview` and `:preview-core` to that
digest and the git tag `preview` (lightweight, never backwards: the commit must be ahead of
the one it named) to the commit; otherwise nothing moves and the run summary says why. A
version tag never moves it, and no workflow runs on it. Kiboto's check reads the `preview`
tag (no token needed; there is no `preview` branch, the branch list stays `main` only),
offers its commit when it differs from the running one and is not older, and installs
only that commit's build, by digest; `:preview` must be the very build CI published for
that commit (`:sha-<commit>`). A Beta choice is read and kept as Preview. Kiboto OS
installs only releases, so it offers Stable only. Download and signature
verification at installation still apply.

The optional [Stable delay](KIBOTO_OS.md#updates) is local to each machine. For a fix
that needs immediate attention, begin the changelog entry directly under the version
heading with `### Urgent security update`. This first heading in the published notes
makes the offer immediate on delayed machines at their next check. It never skips
promotion, signature verification or approval to install.

For Kiboto OS beta exit, review the [qualification register](OS_QUALIFICATION.md) before cutting a candidate.

## Version numbers and changelog entries

- **A release bundles a couple of days of commits**, never a single one: commits land on main
  (and on test servers) as they are ready, and a release is cut once a few days of them have
  piled up.
- **Each release bumps the patch number** (2.0.0 → 2.0.1 → 2.0.2), features included. A minor
  or major number changes only when the maintainer decides to mark a bigger step.
- Anything users must act on (a stricter default, a removed option, a changed URL or API) is
  listed under "Before you upgrade" in the changelog entry, whatever the number.
- **Changelog headings** are `## vX.Y.Z (date)`, without a channel. A release is a beta
  until promotion marks it Stable on GitHub; the changelog doesn't change when it is
  promoted. A test checks this for entries after v1.9.4.

## Cutting a release

1. Refresh the app catalog's image pins (`python scripts/pin_catalog_images.py`, which writes
   `backend/services/catalog_digests.json`; it pins Kiboto's own helpers too: the remote desktop
   relay guacd, ClamAV, the image scanner and the AI model servers). `python
   scripts/pin_catalog_images.py --check` must then name no image as UNPINNED. Then update `CHANGELOG.md` and the version, commit, and push a tag such as `v2.1.3`. Only
   repository admins can create `v*` tags, and tags can't be moved or deleted (GitHub
   rulesets).
2. CI builds, scans and tests the images, and installs Kiboto OS from the build in a fresh
   Debian 13 virtual machine (`scripts/os_install_check.sh`, which also runs by hand: Actions,
   **Kiboto OS install check**, with a build's digest), updates a machine on the release before to
   it, and installs it once more with Secure Boot on. Only when all three passed does it wait for
   the owner's approval (the `release` environment: Actions, the run, **Review deployments**; the
   job is **Sign & publish release image tags**). Once approved it signs them for the
   tag and publishes `:X.Y.Z` (and legacy `:beta`). The GitHub release is created as a pre-release
   while promotion checks run. A machine Kiboto runs installs only images signed for a version tag,
   so a push to main alone cannot sign what it installs (`KIBOTO_ACCEPT_MAIN_BUILDS=1` lets a test
   machine take main builds).
3. The release job starts **Promote release**. It records the full and core version digests,
   installs the full build from a rebuilt ISO and the published files, and checks the signed
   upgrade from the highest published Stable version. Drafts, prereleases and tags without
   a release cannot supply the baseline. The previous image must match the digest in its
   signed installer and carry that version's signature. A missing baseline, missing images
   or a failed registry lookup blocks promotion. Manual and scheduled runs only move forward.
4. Promotion checks the version tags under both image names against those recorded digests
   and verifies all four signatures for this release. Immediately before copying, it checks
   that the prerelease still exists and Stable still matches the tested upgrade source.
   All three install checks must agree on the signed checksum list, including when it
   omits the fast ISO. Promotion checks the upload state, asset ID and SHA-256 digest of
   that list, its signature, the install script, the native bundle and each listed ISO.
   It copies by digest and reads back `:latest`, `:stable` and `:X.Y` for both variants
   under both image names. Immediately before marking the GitHub release latest, it
   checks the prerelease and all those assets again against the same evidence.
   If a copy or final check fails, some registry tags may already have moved. Check them
   and make sure the complete release is available before starting a fresh promotion.
   A new run can finish a partial copy of the same digests. If Stable has moved, the
   new run tests the upgrade from that version.
   The daily scheduled run retries the newest eligible prerelease and warns when nothing has
   reached Stable for 21 days.

## The lowest version Kiboto OS installs

`LOWEST_VERSION` in `backend/services/release_floor.py` is the release floor: the oldest version a
Kiboto OS machine installs as an update; the root service reads the version from inside the
downloaded image. When a release fixes something in the root service, raise it to that release's
version in the release commit, so no machine can be talked into installing the version with the bug
again. It may be at most one patch above the version in `backend/__init__.py` (a test checks): until
the release raises that version, the running version counts as the floor, so a build of main still
installs itself.

The root service also asks for an administrator's password, which it checks against its own copy,
before anything older:

- installing a signed version older than the one running (one below the floor is never installed);
- going back, in the app, to a kept release below the floor;
- starting once from, or making permanent, a copy of the system holding a Kiboto below the floor.

`kiboto revert` at the console and an update's own way back are not limited.

## What a release carries

Beside the images, the GitHub release has `install.sh` (the install script for a machine of its
own, naming this release's image by its digest and its native bundle by its checksum), the native
bundle `kiboto-vX.Y.Z-native-amd64.tar.zst` (Kiboto's files packed from the same image, ADR 0027),
the install image `kiboto-vX.Y.Z-install.iso`, and `SHA256SUMS` with its signature for all of them. Before it starts the promotion, the release job asks
the release whether the install image is there. If it is not (Debian's servers were down, or the
upload failed), the release stays, because the container does not need the image, but the job is
red and the promotion does not start: run that job again, and it builds and attaches the image
and then starts the promotion.

Beside it goes the image-based install image, `kiboto-vX.Y.Z-install-fast.iso` (ADR 0027, not yet the one
to recommend). Its finished system is built in a job of its own, **Finished system for the install image**,
which can neither sign nor write. The release job puts the image together, signs the list of its files
(`kiboto/stick.sums` on it, keyless, as it signs `SHA256SUMS`), and checks that signature and every file
against the list (`scripts/stick_signature.sh check`). It runs nothing out of the finished system, because
this job can sign and publish. Only an image that passes is listed in `SHA256SUMS`; it is uploaded last,
after the promotion was started. If the fast image cannot be built or signed, the job can omit it before
signing the checksum list. Once listed, a missing or broken upload blocks promotion. Restore the
exact file matching the signed checksum or fix forward with a new version. Rerunning the release
job replaces assets and sets the release back to beta.

One step of it can stop the release job, and only when the job is run again: an image-based install image of
the run before is taken off the release first, since its checksum is no longer the listed one. If it cannot
be, the job stops before it changes anything on the release; run it again.

## Check the public installer

Run **Public install image smoke test** in Actions with `latest` for GitHub’s current stable
release or a specific tag such as `v2.1.3` to check a published version, including a prerelease.
It checks the signature of `SHA256SUMS` against that exact tag, checks the public ISO download
against the signed digest and boots the unchanged image as a read-only CD in a networkless VM
with no system disk. A pass means Debian’s graphical installer reached the keyboard question.

The run keeps the release and asset IDs, digest, last stage, signed checksums and available
screen and VM log for 30 days, including on failure. Check the screen if text recognition
missed the prompt. Promotion is separate and still tests a full installation using a rebuilt
image with answers supplied for the VM.

**Install from the published file**, a job of the promotion run, installs from the very files on the
release page, the image-based one too when the release lists it, with the answers given from outside the
image. It checks the signature of `SHA256SUMS` first, and waits up to 15 minutes for an image that is listed
but not uploaded yet. It is also the first time that the installing machine's own check is run on the signed
image: the release job, which can sign, does not run it. Promotion waits for this job. A missing standard image, a listed image that fails to arrive,
or a failed installation blocks Stable. Only an unlisted fast image may be omitted.

## Stopping a release

Set the repository variable `HOLD_RELEASES` (Settings > Secrets and variables > Actions >
Variables) to the version, for example `v2.1.3`, or to `all`. Promotion skips it and says so
in the workflow summary. **Cancel any queued or running promotion for that version**
when you add a hold. A first attempt already in progress can still publish because
the workflow reads holds only when selecting a release. Cancellation cannot undo
writes that have already started.

After removing the hold or fixing a failed check, choose **Promote release > Run workflow**
or wait for the next scheduled run. **Re-run jobs** cannot promote a release. A fresh run
checks the current hold and repeats the install and upgrade tests.

## Withdrawing a bad release

Tags cannot be moved or deleted, and promotion only goes forward, so a bad release is withdrawn by
pointing the channels back at the release before it and fixing forward. Every image keeps its
signature: moving a tag to an older digest needs no new signing, and Kiboto checks the digest it is
given. `vBAD` is the bad release, `vGOOD` the one before it; run the image commands for both
images (`ghcr.io/fr0styx/kiboto` and, until 2.2, the name from before the rebrand, `OLD_IMAGE_REPO` in
`backend/legacy_names.py`) and both
variants (no suffix and `-core`).

1. **Stop it going further.** Set the repository variable `HOLD_RELEASES` to `vBAD` (see above),
   then cancel any queued or running promotion for that version.
2. **Point the channel back.** Find the good digest and move the channel's tag to it:

   ```bash
   docker buildx imagetools inspect ghcr.io/fr0styx/kiboto:GOOD --format '{{json .Manifest}}' | jq -r .digest
   docker buildx imagetools create -t ghcr.io/fr0styx/kiboto:beta ghcr.io/fr0styx/kiboto@sha256:<good digest>
   ```

   For a release that already reached Stable, move `:latest`, `:stable` and `:MAJOR.MINOR` the same
   way, and make the good release the latest on GitHub again:
   `gh release edit vGOOD --latest` and `gh release edit vBAD --prerelease`.
3. **Say so.** Begin the bad release's title on GitHub with "Withdrawn:" and say why in its notes;
   take its install images off the release page (`gh release delete-asset vBAD kiboto-vBAD-install.iso`, and
   the same for `kiboto-vBAD-install-fast.iso`).
4. **Fix forward** with the next patch version. If the bad release has a bug in the root service,
   raise `LOWEST_VERSION` to the fixed version in that release, so no Kiboto OS machine can be
   asked to install the bad one again (or start a copy holding it without an administrator's
   password).

Machines that already updated stay on the bad version until the fixed one reaches their channel.
Revert, in the app, takes one back to the version it had before the last update.

## Promoting by hand

Actions > **Promote release** > Run workflow: enter the version (the **skip_soak** box makes no
difference now that there is no soak). The same checks run: the install from the
release's image, the signature and the hold. Use it when a release's own promotion failed and the
cause is fixed on main (the workflow uses main's tools with the release's own files).
