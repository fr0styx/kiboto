# Resource and interface checks for Kiboto OS

Use a disposable installation of the exact candidate. Keep the worksheet and
hardware report private. Record the ISO SHA-256, machine type and date with the
original evidence. The worksheet links a reviewer-supplied digest to results.
It cannot attest which image a machine ran.

1. Run the [hardware suite](HARDWARE_RUNNER.md) with process counters enabled on
   an idle system for at least five minutes. A missing process counter, restart, active viewer, unreadable TCP table or skipped
   budget needs another sample. Use the JSON file from that run. This review also
   checks wakeups, which the nightly job treats as advisory.
2. From the repository root, create a private worksheet in a protected directory.
   Replace the arguments with the candidate digest and your paths.

   ```sh
   umask 077
   python3 scripts/os_qualification.py "$ISO_SHA256" hardware.json --prepare resources.json
   ```

3. Run `npm run lint:i18n`, `npm run build` and `npm run budget`. Enter each
   first-load figure in kB, including the sign-in words. Use the default figure
   for English. Verify wording and substitutions in that language before setting
   `translated` to true.
4. Repeat the first-share, upload, backup, restore and error-recovery journeys in
   each listed language at 1280 × 820 and 390 × 844. Check both themes for clipped
   controls, contrast and readable text. Check keyboard focus, escape, return and
   touch operation. Use the axe checks from `tests/test_e2e_a11y.py` on the same
   screens. Record true only for completed checks without serious or critical
   issues. Keep screenshots and issue references with the private report.
5. Run `python3 scripts/os_qualification.py "$ISO_SHA256" resources.json`. Missing,
   skipped and over-budget results return a nonzero exit. Only the names of
   missing checks are printed. A completed worksheet still needs human review.
