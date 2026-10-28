# 07 — Reference Implementation

Status: Phase 0 · Owner: engineering

A working implementation of the **reasoning layer** — the part that turns per-frame observations
into confirmed, deduplicated, evidence-backed events, and the part that decides when *not* to alert.

It exists because the design makes a strong claim (`docs/01` §2: precision comes from reasoning, not
from detection) and a claim like that should be executable, not just asserted. About 3,000 lines of
Python, standard library only, no models, no footage, no network: reasoning, calibration geometry and
a durable, tamper-evident event store.

```bash
make test        # 260 behavioural tests
make validate    # check rules + site configuration
make replay      # run the scenario, print events and declines
make calibrate   # solve the example camera calibration
make store       # replay into SQLite, then verify the audit chain
make seed-demo   # seed a SYNTHETIC pilot week (for the report format only)
make report      # write out/report.md from the pilot store
make triage      # export dismissals to out/triage/ as a routed annotation queue
make ingest      # validate the shipped observation-stream sample
make ingest-demo # generate a full stream and run it through the engine
make demo        # regenerate demo/index.html
```

---

## 1. What is implemented, and what is not

| Layer | Status | Where |
|---|---|---|
| Three-valued compliance logic + observability gating | **Implemented** | `engine/compliance.py` |
| Persistence, hysteresis, dedupe, cooldown | **Implemented** | `engine/engine.py` |
| Metric rules with asymmetric error handling | **Implemented** | `engine/engine.py` |
| Event lifecycle, audit trail, escalation | **Implemented** | `engine/model.py`, `engine/engine.py` |
| Rules and site configuration as validated data | **Implemented** | `engine/rules.py`, `engine/site.py`, `config/` |
| Configuration audit (dead rules, bad calibration) | **Implemented** | `engine/site.py` |
| Coverage / abstention reporting | **Implemented** | `engine/compliance.py` |
| Ground-plane calibration (DLT, held-out error) | **Implemented** | `engine/geometry.py`, `tools/calibrate.py` |
| Metric distances: point-to-edge, zone polygons | **Implemented** | `engine/geometry.py` |
| Durable event store, audit chain, retention | **Implemented** | `engine/store.py` |
| Precision proxy with Wilson intervals, response stats | **Implemented** | `engine/metrics.py` |
| Weekly operating report with an action list | **Implemented** | `tools/report.py`, `docs/10` |
| Triage export with reason-code validation | **Implemented** | `engine/triage.py`, `tools/triage.py` |
| Perception contract: versioned stream, unit guards | **Implemented** | `engine/observations.py`, `tools/ingest.py`, `docs/11` |
| Synthetic scenario harness + operator board | **Implemented** | `engine/scenarios.py`, `tools/build_demo.py` |
| Video ingest, decode, RTSP/WebRTC | Not implemented | see `docs/01` §4 |
| Any neural network (detector, pose, PPE classifier) | Not implemented | see `docs/03` §1 |
| API, auth, multi-tenancy, central aggregation | Not implemented | see `docs/01` §7–8 |
| Alert delivery (push, SMS, radio) | Not implemented | see `docs/01` §6 |

The missing pieces are the ones that need a camera, a GPU, or a cloud account. The implemented piece
is the one that decides whether the product is usable.

---

## 2. Layout

```
engine/
  model.py        Track, Frame, Event, Compliance, Suppressed, audit entries
  compliance.py   observability envelopes, three-valued assessment, coverage
  geometry.py     homography solve, held-out error, ground-plane distances
  store.py        SQLite event store, hash-chained audit trail, retention
  metrics.py      precision proxy, Wilson intervals, response times, alert load
  triage.py       dismissal routing, reason-code conflict detection, deterministic sampling
  observations.py the perception->reasoning wire contract and its validators
  rules.py        typed rule schema + strict validation
  site.py         cameras, calibration, zones, configuration audit
  engine.py       the state machine: evaluate -> persist -> confirm -> dedupe
  scenarios.py    synthetic site scenarios with explicit expectations
  runner.py       run a scenario, report alerts *and* declines
  report.py       payload for the operator board
  miniyaml.py     tiny YAML subset parser (stdlib only)
config/
  rules/mvp.yaml          the six MVP rules, each with an evidence basis and note
  site/example-site.yaml  cameras, calibration state, zones and their policies
tools/
  obsidian.py     CLI: validate | rules | replay | store | demo
  build_demo.py   generates demo/index.html
  calibrate.py    solve a camera's calibration, report its error, emit site config
  camera_audit.py decide what each existing camera can be used for
  report.py       weekly operating report from the store
  triage.py       export the annotation queue
  ingest.py       validate / run an observation stream from any detector
  seed_pilot.py   SYNTHETIC pilot week, for the report format only
tests/
  test_engine.py         reasoning layer behaviour
  test_geometry.py       calibration maths, honest error reporting
  test_camera_audit.py   capability grades and standoff arithmetic
  test_store.py          persistence, audit chain, tampering, retention
  test_metrics.py        precision classification, intervals, response, coverage
  test_report.py         report honesty: denominators, intervals, decision rules
  test_triage.py         routing, contradicted labels, deterministic selection
  test_observations.py   unit guards, zone validation, round-trip fidelity
```

---

## 3. The decisions the code forced

Building this changed four things in the design documents. They are worth recording, because each
was invisible on paper and obvious in code.

**3.1 A distance tier the error model cannot support.** The edge rule was specified as P2 at 1.5 m
plus P1 at 0.6 m. With ±0.35 m calibration error, the 0.6 m threshold is *inside the noise*: the
assertion `distance + sigma ≤ 0.6` can never hold, so the rule silently never fires. Now there is one
rule, it declares `max_sigma_m`, and when a camera cannot meet the requirement the system reports
`calibration_too_coarse` instead of pretending. Silent never-firing rules are the worst failure mode
in a safety product: the site believes it is covered. (`docs/02` D04.)

**3.2 Two rules over one predicate duplicate alerts.** The same tiered design produced two alerts for
one situation the moment a worker stepped to the edge line. Urgency belongs in the acknowledge SLA,
not in a second threshold. Enforced in the docs as "one rule per condition".

**3.3 Ambiguous readings need a *reason*, not just a state.** "Unknown" is not enough for a supervisor
or for a retraining queue. Every abstention carries a code — `occluded`, `too_small_part`,
`absent_low_confidence`, `within_error_band`, `calibration_too_coarse`, `no_geometry`, `truncated`,
`too_dark`, `motion_blur`, `region_not_visible`, `no_reading` — and the board groups by it. Those codes
became the coverage report, which became the camera-audit feedback loop.

**3.4 The order of the observability checks is a design decision.** "No reading at all" is not the
same failure as "region too small", and reporting the former as the latter sends engineers to fix
camera placement when the model was not run. Trivial in code, material in triage.

**3.5 A held-out error estimate is not the same as a fit residual, and the gap is large.** The
calibration tool reports leave-one-out error, and on a realistic eight-point survey with ~2 px of
measurement noise the in-sample residual is 0.04 m while the held-out error is 0.21 m — and the worst
corner is 0.56 m. That gap is the difference between "the edge rule works everywhere" and "the edge
rule is only trustworthy on three sides of the yard". Any tool that reports only the fit residual is
reporting the number that is guaranteed to look good (`engine/geometry.py`, `docs/09` §5).

**3.6 Least squares hides a bad control point instead of exposing it.** Perturbing one survey point
by 40 px raised the residual of *every* point, and the bad point was not the one with the largest
residual. What it does do is poison the fit: drop it, and the others collapse to near-zero error. The
outlier test is therefore a collapse test, and it declines to name a suspect unless the collapse is
unambiguous — a tool that confidently names the wrong point costs an installer an hour on a ladder.

**3.7 An audit chain is only worth having if you test the attacks.** Half of `tests/test_store.py` is
tampering: edit an actor, delete an entry, reorder, recompute one entry's own hash. Each is detected,
and the last one is the interesting case — a careful attacker can fix a single entry, which is
exactly why the head hash has to be copied somewhere else on a schedule.

Two smaller ones: metric rules must be zone-scoped (an earlier build evaluated edge distance for
tracks with no edge zone, producing thousands of meaningless `no_geometry` abstentions), and the
engine must never close an event itself — closure requires an actor, because an auto-closed alert is
a fiction and the audit trail is the product.

---

## 3a. Calibration: `engine/geometry.py`

The distance rules are the ones a customer will argue about, so the error behind them is measured
rather than declared. `tools/calibrate.py` takes a survey sheet (image pixel ↔ site metres) and
prints, in this order:

1. the per-point table with **fit** and **held-out** error;
2. the honest number: leave-one-out RMS, labelled as a lower bound when only four points exist;
3. any suspect control point, or nothing at all if the evidence is not clear;
4. the verdict against the rule's `max_sigma_m`, and the site-config fragment to paste in.

```text
fit residual (in-sample)  : 0.038 m   <- always optimistic
calibration error         : 0.210 m   (held out)
worst point               : 0.560 m
verdict                   : excellent

NOTE: the worst control point is out by 0.56 m, above the +/-0.5 m requirement. The error is not
uniform across the frame: add a control point near that corner if the rule matters there.

METRIC RULES: enabled. Error is within the +/-0.5 m requirement of the edge-proximity rule.
```

The point of that last note is that a single RMS hides the thing that matters. An installer who sees
"0.21 m, excellent" ships; an installer who sees "0.56 m in that corner" walks 30 m and measures one
more point. The engine then consumes the measured error: the edge rule refuses to assert when
`distance + sigma` crosses the threshold, and the site audit refuses to bind a metric rule to a camera
whose `sigma_m` exceeds the rule's `max_sigma_m`.

Geometry also owns the ground-plane predicates the rules need — point-to-polyline distance for the
leading edge, point-in-polygon for exclusion zones (with the safe default that a person straddling
the line counts as inside).

## 3b. Persistence: `engine/store.py`

SQLite, because an edge node should not need a database service to be running for the audit trail to
exist. Three tables matter:

- **`runs`** records the site, the `ruleset_hash`, and the model version. This is the answer to "which
  policy and which model produced this alert in March", which is the question an insurer or a
  regulator will actually ask.
- **`events`** are keyed on `(run_id, event_id)`. An edge process restarts its counter every time, so
  `EV-000001` recurs on every run; keying on the event id alone would silently drop the second run's
  first alert. That is the sort of defect that shows up as "the dashboard lost an event" months later.
- **`audit`** is the hash chain, and `verify_chain()` walks it in one pass.

Two rules are enforced in code rather than in documentation:

- **The engine may not disposition.** `record_disposition` raises for `actor="engine"`. Creation and
  escalation are the system's; acknowledgement, action, closure and dismissal are a human's. An alert
  that closes itself is a fiction, and the audit trail is the product.
- **A dismissal needs a reason code.** Without one the call raises. The reason taxonomy is the
  training signal (`docs/01` §5.4), so it cannot be optional.

Retention is implemented as `purge_before()`, which deletes closed events older than the cutoff **and
writes an audit entry saying so**. Deletion is a legal obligation (`docs/05` §6); an unaudited deletion
is indistinguishable from tampering.

### What the chain does and does not prove

It proves that no single row can be altered, deleted or reordered without detection. It does **not**
stop someone with write access from rewriting the whole chain consistently, which is why the head hash
should be copied to a second system on a schedule (a customer receipt log, a notary, an S3 object lock).
Say this to a customer plainly. A vendor who implies "immutable" and is asked how by a competent
auditor loses the room.

## 3c. Measurement: `engine/metrics.py` and `tools/report.py`

The reporting layer exists to stop the project quoting a number it cannot defend. Three decisions
carry most of that weight.

**Precision is a proxy, and the code says so in the artefact, not in a footnote.** It is computed
from operator dispositions: actioned or closed counts as correct, a dismissal with a
`false_positive_*` code counts as wrong, `legitimate_exception` and `already_corrected` count as
correct-but-not-actionable, and duplicates are excluded. Everything still open is *unresolved* and
never enters the denominator. The report prints the caveat above the numbers and states that recall
cannot be estimated from this data at all.

**Intervals, not point estimates, drive the decisions.** The report's action list is generated from
the Wilson interval: only when the upper bound falls below the 85% floor is a rule called a
demonstrated failure. A rule at 100% precision over five alerts gets "do not quote a figure yet",
because with five alerts the interval runs from 57% to 100%. This replaced an arbitrary
"fewer than five judgements, say nothing" rule, which hid a rule that was 0 for 2 — statistically
already below the floor.

**Coverage is never averaged.** Per camera, with the gate applied per camera. An estate average of
31% would have reported the failing camera as "acceptable on average", which is precisely the failure
mode `docs/09` exists to prevent.

A third, from seeding the demo data: **the report faithfully reported a lie.** The seed generator
inferred each event's run from its hour offset, and the comparison was written against itself, so all
22 events landed in the first run. The report then computed an 8-hour period and a 2.8 alerts/hour
rate, and was right about the store it was given. The generator was the defect — but the fact that the
report's arithmetic (period from run records, rate from events) made the error visible within a minute
is the argument for keeping those two numbers derived from different places.

**"Acknowledged" is the wrong definition of response.** The first version counted only
  `acknowledged` dispositions and reported 21 of 22 alerts as ignored — because supervisors acted on
  them directly and never pressed acknowledge. Response now counts any human action.
- **A run starting at `t=0` contributed zero hours.** `if run["started_ts"]` silently halved the
  reporting period and doubled the computed alert rate. It is `is not None` now, and there is a test.

## 3d. Triage: `engine/triage.py`

The store accumulates the only free labelled data the system will ever see, and a queue that says
"2,400 dismissals" is not work. The export routes each dismissal to the person who can act on it,
and — more usefully — **argues with the reason code**:

```
pilot-day3-EV-003  ppe.helmet.absent_in_zone  (false_positive_occlusion)
    - dismissed as occlusion, but the engine measured occlusion=0.12:
      either the reason code or the occlusion estimate is wrong
```

Three contradictions are checked, and each maps to a distinct real defect:

| Dismissed as | Contradicted by | What it usually means |
|---|---|---|
| `false_positive_occlusion` | recorded occlusion < 0.25 | the reason code is a mis-click, or the occlusion estimate is broken |
| `false_positive_lighting` | recorded lux above the operating minimum | same, one button over |
| `false_positive_model` | subject below the resolvability envelope | **the observability gate failed** — the reading should never have been asserted, so this is not a model problem at all |

That third one matters commercially: without it, a pilot would send a month of "model errors" to the
ML team when the real fix is an envelope in `engine/compliance.py`.

Two properties make the export trustworthy as a record:

- **Deterministic.** Near-identical frames collapse into buckets, and survivors are chosen by a hash
  of `(run_id, event_id)`. The same store always yields the same dataset, and the manifest's
  `dataset_hash` identifies it. Exporting again next week does not reshuffle history.
- **Conflicts are excluded from the default path.** Flagged items are exported (a human needs to see
  them) but counted separately in the manifest, so "how much of this dataset is unresolved" has an
  answer.

## 3e. The perception contract: `engine/observations.py`

The boundary between "a model thinks" and "the system asserts" is a versioned JSONL stream
(`docs/11`). It exists so the reasoning layer could be built before any model did, and so a detector
can be swapped without touching policy.

Validation is the point, not the format. Seven checks reject the mistakes that real integrations
actually make — normalised boxes, percentage confidences, millimetre distances, backwards timestamps,
unknown zone ids, unknown attributes, duplicate track ids. Each one is a silent failure mode if it
gets through: an unmatched zone id means the rule evaluates *in zone* as false for ever, so the site
looks covered and nothing fires.

Building it caught two defects in **my own** fixtures, which is the argument for the checks:

- **A duplicate track id in the scenario.** A worker's zone membership was modelled by appending the
  same person twice for a 80-second window. The engine tolerated it — dedupe keys on
  `(rule, track, zone)` and the two copies agreed — but every assessment was counted twice, which
  inflated the abstention totals the coverage report is built from.
- **A distance that lost its error bar in transit.** The serialiser emitted `edge_distance_m` but not
  `world_sigma_m`, so a re-ingested stream fell back to the camera-level sigma. That changed which
  edge observations the rule could assert on, and the round-trip test is what caught it. A distance
  without its uncertainty is a different number.

The round-trip test is the one that matters: run a scenario, serialise it, decode it, run it again,
and require **identical events and identical abstention counts**. If the wire format loses anything,
that test says so.

## 4. How to read the code against the design

| Design claim | Enforced by |
|---|---|
| P2 — uncertainty is never an accusation | `compliance.check_observability` + tests in `TestThreeValuedLogic` |
| P2 — only `non_compliant` alerts | `engine._eval_ppe` (UNKNOWN → suppress, never confirm) |
| P2 — abstention is measured and reported | `compliance.coverage`, `Engine.coverage_report`, board panel |
| P3 — distance is a probability band | `engine._eval_edge` (near-bound test, `max_sigma_m` guard) |
| §5.4 — one condition, one event | `Engine._confirm` + `_event_by_key`; `TestPersistenceAndDedupe` |
| §5.4 — gaps freeze, they do not forgive | `max_gap_s` semantics; `test_short_gap_does_not_break_persistence` |
| P6 — every alert ends in a recorded disposition | `Event` lifecycle, `Engine.close_event`, `TestEventLifecycle` |
| P6 — an ignored P1 escalates | `Event.maybe_escalate`, `Engine.escalate_due` |
| Coverage gaps are alerts | `Engine._scene_event`, `TestCoverageGap` |
| §5.3 — a misconfigured rule fails loudly | `rules.RuleSpec.validate`, `TestRuleValidation` |
| `docs/02` §8 — observations, not legal conclusions | `RuleSpec.basis`, `_describe`, board rendering |
| P3 — the error behind a distance is measured, not declared | `tools/calibrate.py`, `Calibration.sigma_m` |
| P6 — closure requires a human, with a reason code | `EventStore.record_disposition`, `TestDispositions` |
| `docs/05` §8 — the audit trail survives the process | `EventStore`, `verify_chain`, `TestAuditChain` |
| `docs/05` §6 — retention is enforced *and* audited | `EventStore.purge_before`, `TestRetention` |
| P4 — alert fatigue is measured, not hoped away | `metrics.alert_load`, report §1, `docs/10` §3 |
| `docs/01` §2 — 85% floor with a stated sample | `metrics.wilson_interval`, report `_actions` |
| `docs/09` §8 — a failing camera is a finding, not an average | `report` §4, per-camera gate |
| `docs/08` §8 — a contradicted label is worse than none | `triage._conflicts`, `TestConflicts` |
| `docs/03` §7 — datasets are versioned and reproducible | `TriageQueue.dataset_hash` |
| `docs/03` §1 — the model never decides compliance | contract rejects a compliance verdict field; state+confidence only |
| `docs/11` — units, provenance and clock discipline are enforced | `observations.validate_record`, `StreamReader.read` |

---

## 5. The operator board

`demo/index.html` is generated, self-contained, and has no network dependencies. It shows:

- the alert queue with evidence, observability metrics, and a **disposition flow that refuses to let
  you dismiss without a reason code** (that code is the training signal);
- a **"what the system declined to alert on"** panel, grouped by reason, with a plain-language
  explanation of each. This is the panel every vendor demo omits and every safety team needs;
- **per-camera coverage** against the 60% gate, colour-coded when a camera fails it;
- the **rules in force**, with legal basis and reviewer notes, including the disabled harness rule;
- the **configuration audit** findings.

The two scenarios are chosen to make the point:

| Scenario | Alerts | Declined | What it demonstrates |
|---|---|---|---|
| `riverside-morning` | 6 (3 × P1) | 4,503 | Real alerts plus four honest abstentions and a camera failure |
| `quiet-site` | 0 | 0 | The system can stay silent when the site is compliant |

`quiet-site` is the more important test. A system that cannot be quiet has no chance of being trusted.

---

## 6. Extending it

**Adding a detection** is a rule plus, if it needs a new signal, a predicate:

1. Decide the `kind`. If it is genuinely new (e.g. blocked egress), add a branch to
   `Engine._evaluate` and a corresponding `kind` to `VALID_KINDS`.
2. Add the rule to `config/rules/mvp.yaml` with `basis`, `zone_class`, `persistence_s` and a note
   explaining the regulatory or policy basis.
3. If it involves a metric, declare `max_sigma_m`.
4. Add a scenario case that must alert **and** one that must abstain. The abstention case is not
   optional — it is the regression test for alert fatigue.

**Adding an attribute** (e.g. `harness`) needs an entry in `ENVELOPES` with its own resolution
thresholds, derived from the site's actual camera geometry rather than guessed. `docs/03` §9 lists the
failure modes to check first.

**Tuning for a site** should be *configuration*, not code: zone classes, envelopes, persistence
windows and cooldowns are all data. If a change requires touching `engine/`, it is a product change
and should go through the design docs.

---

## 7. Deliberate limitations

- **Scenarios are synthetic.** They prove the state machine behaves as specified; they say nothing
  about detection accuracy. That requires footage and the protocol in `docs/04`.
- **The absence of a model is the point.** `Track` takes pre-computed readings, so the reasoning layer
  can be developed, reviewed and tested before any model exists — and replaced independently of one.
- **No concurrency.** One process, in-memory state. The production shape is one pipeline actor per
  camera with a shared event bus; the state machine here is deliberately simple enough to port.
- **Timestamps are simulated seconds.** Production must handle camera clock skew, NTP drift and
  variable frame intervals; `Frame.ts` is the seam where that lands.
- **The store is local and single-writer.** SQLite is the right shape for an edge node and the wrong
  shape for a multi-site estate. Central aggregation (Postgres, a message bus, per-tenant isolation)
  is designed in `docs/01` §7 but not built here.
- **No login, roles or operator identity.** Dispositions record a supplied actor string, not an
  authenticated one. Until authentication exists, the audit trail proves *what* was done and lets you
  claim *who* on trust — which is not enough for a compliance record.

---

## 8. What to build next, in order

1. **A real detector behind the contract.** The wire format is defined and validated (`docs/11`), so
   a gate detector plus a person-crop PPE classifier (`docs/03` §1) only has to emit JSONL. Evaluate
   with the stratified protocol in `docs/03` §5. Nothing else matters until this produces honest
   per-camera numbers.
2. **Calibration at the edge** — the maths is here, but an installer needs it on a phone: tap four
   ground marks on a live frame, get the error, done. The current CLI is a desk tool.
3. **Head-hash externalisation** — the chain is only tamper-evident against someone who does not have
   the store. Copy the head somewhere else, daily, and record the receipt.
4. **Feedback loop** — dispositions → triage queue → dataset version → challenger → canary
   (`docs/03` §7). The store now holds the dispositions; the loop that consumes them is the product's
   rate of improvement.
5. **Alert delivery** with the escalation chain, because an alert nobody receives is a log line.
6. **An annotation tool** — the export is a queue with no UI. A keyboard-driven frame viewer with a
   forced `unknown` path (`docs/08` §9) is the next piece, and it is the one that turns the queue
   into a dataset.
