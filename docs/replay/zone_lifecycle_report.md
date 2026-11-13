# Replay report: Zone lifecycle fixture

Generated 2026-11-13T11:50:38.042249+00:00

## Settings

- source: `tests/fixtures/replay/zone_lifecycle.json`
- fps: `10`
- confirmation_seconds: `2.0`
- exit_confirmation_seconds: `1.0`
- detector: `fixed detections (no model)`
- python: `3.11.2`
- platform: `Linux-6.1.158+-x86_64-with-glibc2.36`
- ultralytics: `8.4.200`

## Timing

Frames processed: 340

| Stage | mean ms | p50 ms | p95 ms | max ms |
|---|---|---|---|---|
| Detection | 0.0 | 0.0 | 0.0 | 0.0 |
| Track + zone rules + persistence | 0.49 | 0.32 | 0.69 | 5.54 |

## Expected versus observed

| Actor | Zone | Expected states | Observed states | Confirmed (exp/obs) | Rows | Status |
|---|---|---|---|---|---|---|
| A | zone-a | pending_confirmation → pending_clearance → ended | pending_confirmation → pending_clearance → ended | False/False | 1 | PASS |
| B | zone-a | pending_confirmation → active → pending_clearance → ended | pending_confirmation → active → pending_clearance → ended | True/True | 1 | PASS |
| C | zone-a | pending_confirmation → active → pending_clearance → ended | pending_confirmation → active → pending_clearance → ended | True/True | 1 | PASS |
| D | zone-a | pending_confirmation → active → pending_clearance → ended | pending_confirmation → active → pending_clearance → ended | True/True | 1 | PASS |
| E | zone-a | pending_confirmation → active → pending_clearance → ended | pending_confirmation → active → pending_clearance → ended | True/True | 1 | PASS |
| E | zone-b | pending_confirmation → active → pending_clearance → ended | pending_confirmation → active → pending_clearance → ended | True/True | 1 | PASS |

Result: 6/6 expected incidents matched.

## Incidents

| Incident | Zone | Actor | Track | Final state | Confirmed | Review |
|---|---|---|---|---|---|---|
| `inc_5de5581addf54e1b9e25d8ce7f19e81b` | zone-a | A | 1 | ended | False | new |
| `inc_58cf5b7b70814b14af6a3297d001add7` | zone-a | B | 2 | ended | True | new |
| `inc_ef701c62f8a44ab992a3026edd178607` | zone-a | C | 3 | ended | True | new |
| `inc_e6391cf4eafb463a9f9ac008b89d27c0` | zone-a | D | 4 | ended | True | new |
| `inc_8d90b6cb71204f60be335ca15e30d0c2` | zone-a | E | 5 | ended | True | new |
| `inc_eb53df1d865443ba96e01f5284c427cf` | zone-b | E | 5 | ended | True | new |

## Zone events

| Frame | t (s) | Actor | Track | Zone | Condition |
|---|---|---|---|---|---|
| 4 | 0.4 | A | 1 | zone-a | pending_confirmation |
| 20 | 2.0 | A | 1 | zone-a | pending_clearance |
| 30 | 3.0 | A | 1 | zone-a | ended |
| 48 | 4.8 | B | 2 | zone-a | pending_confirmation |
| 68 | 6.8 | B | 2 | zone-a | active |
| 111 | 11.1 | B | 2 | zone-a | pending_clearance |
| 121 | 12.1 | B | 2 | zone-a | ended |
| 130 | 13.0 | C | 3 | zone-a | pending_confirmation |
| 130 | 13.0 | D | 4 | zone-a | pending_confirmation |
| 150 | 15.0 | C | 3 | zone-a | active |
| 150 | 15.0 | D | 4 | zone-a | active |
| 200 | 20.0 | E | 5 | zone-a | pending_confirmation |
| 200 | 20.0 | E | 5 | zone-b | pending_confirmation |
| 220 | 22.0 | E | 5 | zone-a | active |
| 220 | 22.0 | E | 5 | zone-b | active |
| 241 | 24.1 | C | 3 | zone-a | pending_clearance |
| 241 | 24.1 | D | 4 | zone-a | pending_clearance |
| 251 | 25.1 | C | 3 | zone-a | ended |
| 251 | 25.1 | D | 4 | zone-a | ended |
| 291 | 29.1 | E | 5 | zone-a | pending_clearance |
| 291 | 29.1 | E | 5 | zone-b | pending_clearance |
| 301 | 30.1 | E | 5 | zone-a | ended |
| 301 | 30.1 | E | 5 | zone-b | ended |
