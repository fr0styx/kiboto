# Kiboto OS release decision

Use this read-only check **before** asking a maintainer to remove the beta label.
It does not run the tests, validate the contents of an evidence reference, change
a channel or launch a release. Keep the original records private. A missing result,
open blocker or invalid document means **hold**. Do not enter a guessed value.

## Gather evidence for one image

Record the SHA-256 of the verified installer as `ISO_SHA256` and the source revision
used to build it. Create a private directory outside the checkout. Collect three
files for this image, using anonymous codes for people and private record IDs.

- `resources.json` is the completed [resource and interface worksheet](OS_RESOURCES.md).
- `pilot.json` is the [independent trial log](OS_PILOT.md).
- `review.json` is the reviewer checklist. Prepare a blank copy once and fill it
  with actual results. The preparation command refuses to overwrite a file.

```sh
umask 077
python3 scripts/os_release_check.py "$ISO_SHA256" "$PRIVATE_DIR" --prepare
```

Use lowercase letters, numbers, underscores and hyphens for identifiers, up to
40 characters. Do not put links, keys or logs in public CI output.

| Field | What the reviewer verifies |
| --- | --- |
| `candidate`, `revision` | Exact image SHA-256 and 40-character source commit, both in lowercase hexadecimal. Verify the release provenance independently. |
| `reviewer`, `blockers` | Name the responsible reviewer by private code. List unresolved issue IDs. Only after triage may the reviewer enter an empty list. |
| `checks` | Every named check needs an object with `passed` set to true and `record` set to its evidence ID. For regression, inspect all suites and account for skips. Test the actual published ISO, a physical restore, real database import, rebuild, thermal and power cases, interrupted upgrade and withdrawal. Verify the compatibility list, limitations and support contact. |
| `features` | Keep the scope from the [qualification register](OS_QUALIFICATION.md). Set a `record` for each entry. Required features need `passed` true. Preview features need `limitation_published` and `fallback_published` true with the published limitation as evidence. |
| `nightlies` | Copy the seven complete JSON records described below, oldest first. An unfinished or missed run holds the decision. |
| `first_share` | Include all observed operators, at least six. Each entry needs an anonymous `operator` ID and booleans `unaided`, `wrong_disk` and `false_confidence`. At least five in six must complete the first share unaided. Nobody may select the wrong drive or believe missing data was protected. |

## Qualify a fixed candidate for seven nights

Use **Kiboto OS candidate qualification** (`.github/workflows/os-candidate.yml`).
The regular Preview nightly follows main and may skip unchanged builds. Its green
runs cannot count here. This separate workflow only reads releases and packages.
It cannot hold a promotion. Before publishing a candidate that must stay on beta,
arrange a [release hold](RELEASING.md#stopping-a-release) with the release owner.

Choose the signed candidate and the highest published Stable version. Each night
checks that the pinned upgrade source still matches Stable. If Stable moves,
update the pin and start a new seven-night window. Obtain the full
image digests from each signed `install.sh` and the standard install ISO checksum
from the candidate's signed `SHA256SUMS`. Verify the source commit of the release
tag. Set the Actions repository variable `OS_QUALIFICATION_PIN` to one line with
these six space-separated fields, replacing the placeholders.

```text
vX.Y.Z COMMIT ISO_SHA256 sha256:FULL_DIGEST vA.B.C sha256:PREVIOUS_FULL_DIGEST
```

Use 40 lowercase hex digits for the commit and 64 for each hash. The workflow
skips all jobs while the pin is unset and writes no evidence. An invalid configured
pin fails the run. Clear the variable between qualification windows.

Each scheduled run at 02:40 UTC verifies the tag, signatures and checksums,
then starts fresh VMs. The pinned candidate commit supplies the install and
Revert, signed upgrade with data and Secure Boot checks. Unsupported checks
block qualification. The ISO job uses a separately pinned, reviewed checker
because older scripts silently rebuild the ISO. It must confirm the SHA-256
of the downloaded file it installed.

Copy the JSON from **Record a complete scheduled night** to the private review.
Check each positive decimal Actions run ID, UTC date, original attempt and all
jobs independently. A run created before 02:40 UTC cannot count for that day.
The workflow's own branch commit can differ from the candidate revision in the record.
Use the latest seven consecutive scheduled dates for one installer, revision,
full image and upgrade source. A failure, skip, cancellation or changed pin
requires a new complete week. Reruns cannot substitute for a scheduled pass.

## Decide and follow through

```sh
python3 scripts/os_release_check.py "$ISO_SHA256" "$PRIVATE_DIR"
```

A nonzero exit holds the candidate. Review the named gaps, correct problems and
repeat affected checks. Never carry a pass across a different candidate digest.
For a zero exit, an independent reviewer still needs to open the original records,
verify the exact build and dates, review incidents, and confirm the release owner
and rollback contact. Record a dated decision in the private release record.

Only an authorized maintainer may separately approve [the release](RELEASING.md).
During the initial rollout, hold further promotion for a confirmed wrong-disk,
boot, recovery or data integrity failure. Preserve affected copies and follow
[the withdrawal procedure](RELEASING.md#withdrawing-a-bad-release).
