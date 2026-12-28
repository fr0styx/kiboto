# Storage and power qualification

The automated checks use synthetic drives, tool output, temperatures and UPS readings. Physical qualification is still open. A passing test alone cannot establish that a particular board, drive bridge or UPS behaves correctly.

## Before a lab run

Use a dedicated, disposable NAS with no connection to household storage or shared UPS clients. Use only test drives and generated files. Keep a second copy and a hash manifest off the NAS. Verify a restore before testing failure paths. Record the build, kernel, board, controllers, filesystem profiles, drive sizes, firmware and UPS model. Stop if device identity, backup integrity, cooling or power isolation is uncertain.

## Evidence to collect

| Scenario | Simulated coverage in tests/ | Lab pass criteria |
| --- | --- | --- |
| Replacement and interrupted rebuild | test_drive_replace.py, test_drive_replace_erase_md.py | Verify slot and serial before confirmation. On a redundant test pool, follow the hardware vendor's supported replacement procedure. Record progress across a service restart. A paused, canceled or degraded rebuild must never announce that the old drive is safe to remove. Require healthy membership and matching file hashes after completion. |
| Mixed capacities | test_pool_grow.py | Compare preview and usable space on unequal drives before and after allocation. Record filesystem overhead and actual redundancy. A changed drive list or unknown minimum must block unsafe confirmation. |
| Scrub and file recovery | test_pool_check_progress.py, test_mkt_b_damaged_files.py | Use disposable fault fixtures on two pools. Preserve scrub output and exact file paths. A correction on one pool must leave the other pool's damage visible. Restore a known good version to a separate location and verify its hash. |
| Sleep and cooling | test_fan_floor.py, test_fan_curves.py, test_cpu_limit.py, test_stats_collector.py | Confirm standby without polling that wakes disks. Record fan RPM and drive state through standby and wake. The CPU fan must keep spinning. Inject synthetic sensor readings through a lab harness for the processor heat clamp (5 °C under its own limit, 90 °C when it reports none) and verify maximum PWM 183 on the first control tick. Never heat a device to trigger an alarm. Check the host watchdog and return of firmware control. |
| UPS and power loss | test_set08_power_rule.py, test_appcv_d_leftovers.py | Identify the shutdown owner and check isolation of every outlet and client. Use a manufacturer-approved battery transfer test with a synthetic copy active. Record warning, copy pause, guest and app shutdown, sync, and a single powerdown request. With a shutdown underway, repeated mains readings must keep the copy paused. Verify boot, app state, pool health and hashes of completed files. Simulate an app failing to start. Check that Activity identifies the app, the next retry starts only unresolved apps and a practice run never issues a start. |

For abrupt-loss testing, use a separate fault-injection rig with disposable media and an approved lab procedure. Check recovery of interrupted writes separately from a graceful UPS shutdown. Record partial files and any discrepancy from the last acknowledged durable writes. Keep the hardware gate open until each scenario has dated observations, before and after hashes, and a reviewer.
