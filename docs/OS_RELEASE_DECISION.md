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
| `nightlies` | The latest seven scheduled nights at 03:17 UTC, oldest first. An unfinished run holds the decision. Each object needs a UTC `day` in YYYY-MM-DD form, the candidate `revision`, a distinct run ID as `record`, and `scheduled` and `passed` both true. A manual replay helps debugging but cannot replace a failed night. |
| `first_share` | Include all observed operators, at least six. Each entry needs an anonymous `operator` ID and booleans `unaided`, `wrong_disk` and `false_confidence`. At least five in six must complete the first share unaided. Nobody may select the wrong drive or believe missing data was protected. |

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
