# Independent Kiboto OS pilot

This is a proposed qualification protocol. No observations ship in the repository.
Obtain explicit consent before recording a result. Use independent systems,
disposable disks and non-personal trial files. Do not ask anyone to run a beta on
their only copy of a file. Allow withdrawal at any time.

## Procedure

1. Freeze a candidate and record its ISO SHA-256. Recruit at least 20 independent
   operators across three hardware families, including a non-reference DIY build.
   Use one machine per operator. Keep contacts separate from the private log.
2. Before offering help, observe the first installation. Record the outcome as
   `unaided`, `assisted`, `failed` or `abandoned`. Include failed starts. Do not
   replace a first outcome with a successful retry or count retries as new systems.
3. Verify the first share from another device, reboot, back up and restore a file
   into a clean folder. Compare contents. Review interruptions weekly. After at
   least 30 elapsed days, repeat the checks and retain one private record per system.
4. Pause the pilot for a wrong-disk action, lost data, inability to boot or a failed
   recovery. Preserve the original. Route sensitive issues through [private
   reporting](../SECURITY.md). Only close incidents after retesting. A changed
   candidate gets its own log. Do not pool observations across builds.

## Private log

Create a JSON object with `candidate` set to the 64-character lowercase ISO digest
and `systems` set to a list. Each system needs the following fields.

| Fields | Values |
| --- | --- |
| `system`, `family`, `record` | An anonymous system code, a consistent hardware family code and a private evidence reference. Use short lowercase letters, digits, underscores or hyphens. Never include serial numbers. |
| `independent`, `consent`, `diy` | Boolean flags. An operator must confirm independence and consent. |
| `started`, `checked` | UTC dates as YYYY-MM-DD. Leave the latter empty until the final visit. |
| `first_install` | One of the four outcomes above. |
| `reboot`, `share`, `backup`, `restore`, `contents_match` | True for each successful check. Leave unobserved values null. |
| `blockers` | Private issue references. An empty list means a reviewer found no unresolved blockers. |

Run `python3 scripts/os_pilot.py "$ISO_SHA256" pilot.json` locally. The output contains
aggregate counts and unmet checks only. Require 20 completed observations across
the hardware mix and at least 95% unaided first installations across **all attempts**.
For 20 systems this allows one assisted installation. Failed and abandoned attempts
count against that rate and cannot satisfy a completed observation.

A reviewer must still verify independence, source records and consent. A passing
report neither enrolls anyone nor releases a build.
