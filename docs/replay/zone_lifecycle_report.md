# Replay report: Zone lifecycle fixture

Generated 2026-11-13T12:39:31.162970+00:00

## Settings

- source: `tests/fixtures/replay/zone_lifecycle.json`
- fps: `10`
- frame_size: `640x360`
- confirmation_seconds: `2.0`
- exit_confirmation_seconds: `1.0`
- max_gap_seconds: `1.0`
- detector: `fixed detections (no model)`
- python: `3.11.2`
- platform: `Linux-6.1.158+-x86_64-with-glibc2.36`
- ultralytics: `not installed`

## Timing

Frames processed: 756

| Stage | mean ms | p50 ms | p95 ms | max ms |
|---|---|---|---|---|
| Detection | 0.0 | 0.0 | 0.0 | 0.0 |
| Track + zone rules + persistence | 0.53 | 0.39 | 0.67 | 5.48 |

## Expected versus observed

| Actor | Zone | # | Expected states | Observed states | Confirmed (exp/obs) | Gaps (exp/obs) | Status |
|---|---|---|---|---|---|---|---|
| A | zone-a | 1 | pending_confirmation → pending_clearance → ended | pending_confirmation → pending_clearance → ended | False/False | 0/0 | PASS |
| B | zone-a | 1 | pending_confirmation → active → pending_clearance → ended | pending_confirmation → active → pending_clearance → ended | True/True | 0/0 | PASS |
| C | zone-a | 1 | pending_confirmation → active → pending_clearance → ended | pending_confirmation → active → pending_clearance → ended | True/True | 0/0 | PASS |
| D | zone-a | 1 | pending_confirmation → active → pending_clearance → ended | pending_confirmation → active → pending_clearance → ended | True/True | 0/0 | PASS |
| E | zone-a | 1 | pending_confirmation → active → pending_clearance → ended | pending_confirmation → active → pending_clearance → ended | True/True | 0/0 | PASS |
| E | zone-b | 1 | pending_confirmation → active → pending_clearance → ended | pending_confirmation → active → pending_clearance → ended | True/True | 0/0 | PASS |
| K | zone-a | 1 | pending_confirmation → active → pending_clearance → ended | pending_confirmation → active → pending_clearance → ended | True/True | 0/0 | PASS |
| L | zone-a | 1 | pending_confirmation → active → observation_unavailable | pending_confirmation → active → observation_unavailable | True/True | 1/1 | PASS |
| L | zone-a | 2 | pending_confirmation → active → pending_clearance → ended | pending_confirmation → active → pending_clearance → ended | True/True | 0/0 | PASS |
| M | zone-a | 1 | pending_confirmation → observation_unavailable | pending_confirmation → observation_unavailable | False/False | 1/1 | PASS |

Result: 10/10 expected incidents matched.

## Incidents

| Incident | Zone | Actor | Track | Final state | Confirmed | Interruptions | Review |
|---|---|---|---|---|---|---|---|
| `inc_787856428fb74ac2982d7376892caeee` | zone-a | A | replay-fixture-cam:replay1:1 | ended | False | 0 | new |
| `inc_0b22eb5eebc04816892751f482dda0f6` | zone-a | B | replay-fixture-cam:replay1:2 | ended | True | 0 | new |
| `inc_1dcecaa566754201a1206ec45f9b4c1e` | zone-a | C | replay-fixture-cam:replay1:3 | ended | True | 0 | new |
| `inc_5566a60009e242fbb68ee9788fe8186d` | zone-a | D | replay-fixture-cam:replay1:4 | ended | True | 0 | new |
| `inc_b03eb79514444b5c9642e68a0118f749` | zone-a | E | replay-fixture-cam:replay1:5 | ended | True | 0 | new |
| `inc_ef9b11b37612488bb7e6becafd8b7579` | zone-b | E | replay-fixture-cam:replay1:5 | ended | True | 0 | new |
| `inc_a29799de89c043ee82e6d65b0dc7e3d5` | zone-a | K | replay-fixture-cam:replay1:6 | ended | True | 0 | new |
| `inc_ae7eac4e338c42d08f917502af24bf6d` | zone-a | L | replay-fixture-cam:replay1:7 | observation_unavailable | True | 1 | new |
| `inc_6889dfd296af415fb1fd3af3c57fa3aa` | zone-a | L | replay-fixture-cam:replay2:1 | ended | True | 0 | new |
| `inc_642abd9bcd3d43819878cbeabfaebdb4` | zone-a | M | replay-fixture-cam:replay2:2 | observation_unavailable | False | 1 | new |

## Zone events

| Frame | t (s) | Actor | Track | Zone | Condition |
|---|---|---|---|---|---|
| 4 | 0.4 | A | replay-fixture-cam:replay1:1 | zone-a | pending_confirmation |
| 20 | 2.0 | A | replay-fixture-cam:replay1:1 | zone-a | pending_clearance |
| 30 | 3.0 | A | replay-fixture-cam:replay1:1 | zone-a | ended |
| 48 | 4.8 | B | replay-fixture-cam:replay1:2 | zone-a | pending_confirmation |
| 68 | 6.8 | B | replay-fixture-cam:replay1:2 | zone-a | active |
| 111 | 11.1 | B | replay-fixture-cam:replay1:2 | zone-a | pending_clearance |
| 121 | 12.1 | B | replay-fixture-cam:replay1:2 | zone-a | ended |
| 130 | 13.0 | C | replay-fixture-cam:replay1:3 | zone-a | pending_confirmation |
| 130 | 13.0 | D | replay-fixture-cam:replay1:4 | zone-a | pending_confirmation |
| 150 | 15.0 | C | replay-fixture-cam:replay1:3 | zone-a | active |
| 150 | 15.0 | D | replay-fixture-cam:replay1:4 | zone-a | active |
| 200 | 20.0 | E | replay-fixture-cam:replay1:5 | zone-a | pending_confirmation |
| 200 | 20.0 | E | replay-fixture-cam:replay1:5 | zone-b | pending_confirmation |
| 220 | 22.0 | E | replay-fixture-cam:replay1:5 | zone-a | active |
| 220 | 22.0 | E | replay-fixture-cam:replay1:5 | zone-b | active |
| 241 | 24.1 | C | replay-fixture-cam:replay1:3 | zone-a | pending_clearance |
| 241 | 24.1 | D | replay-fixture-cam:replay1:4 | zone-a | pending_clearance |
| 251 | 25.1 | C | replay-fixture-cam:replay1:3 | zone-a | ended |
| 251 | 25.1 | D | replay-fixture-cam:replay1:4 | zone-a | ended |
| 291 | 29.1 | E | replay-fixture-cam:replay1:5 | zone-a | pending_clearance |
| 291 | 29.1 | E | replay-fixture-cam:replay1:5 | zone-b | pending_clearance |
| 301 | 30.1 | E | replay-fixture-cam:replay1:5 | zone-a | ended |
| 301 | 30.1 | E | replay-fixture-cam:replay1:5 | zone-b | ended |
| 400 | 40.0 | K | replay-fixture-cam:replay1:6 | zone-a | pending_confirmation |
| 420 | 42.0 | K | replay-fixture-cam:replay1:6 | zone-a | active |
| 531 | 53.1 | K | replay-fixture-cam:replay1:6 | zone-a | pending_clearance |
| 540 | 54.0 | L | replay-fixture-cam:replay1:7 | zone-a | pending_confirmation |
| 541 | 54.1 | K | replay-fixture-cam:replay1:6 | zone-a | ended |
| 560 | 56.0 | L | replay-fixture-cam:replay1:7 | zone-a | active |
| 610 | 57.9 | L | replay-fixture-cam:replay1:7 | zone-a | observation_unavailable |
| 610 | 61.0 | L | replay-fixture-cam:replay2:1 | zone-a | pending_confirmation |
| 630 | 63.0 | L | replay-fixture-cam:replay2:1 | zone-a | active |
| 712 | 71.2 | L | replay-fixture-cam:replay2:1 | zone-a | pending_clearance |
| 722 | 72.2 | L | replay-fixture-cam:replay2:1 | zone-a | ended |
| 735 | 73.5 | M | replay-fixture-cam:replay2:2 | zone-a | pending_confirmation |
| 760 | 74.5 | M | replay-fixture-cam:replay2:2 | zone-a | observation_unavailable |
