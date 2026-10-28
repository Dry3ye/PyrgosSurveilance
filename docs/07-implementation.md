# 07 — Reference Implementation

Status: Phase 0 · Owner: engineering

A working implementation of the **reasoning layer** — the part that turns per-frame observations
into confirmed, deduplicated, evidence-backed events, and the part that decides when *not* to alert.

It exists because the design makes a strong claim (`docs/01` §2: precision comes from reasoning, not
from detection) and a claim like that should be executable, not just asserted. Roughly 1,200 lines of
Python, standard library only, no models, no footage, no network.

```bash
make test        # 55 behavioural tests
make validate    # check rules + site configuration
make replay      # run the scenario, print events and declines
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
| Synthetic scenario harness + operator board | **Implemented** | `engine/scenarios.py`, `tools/build_demo.py` |
| Video ingest, decode, RTSP/WebRTC | Not implemented | see `docs/01` §4 |
| Any neural network (detector, pose, PPE classifier) | Not implemented | see `docs/03` §1 |
| Calibration tooling / homography solve | Not implemented | see `docs/01` §4.4 |
| Storage, API, auth, multi-tenancy | Not implemented | see `docs/01` §7–8 |
| Alert delivery (push, SMS, radio) | Not implemented | see `docs/01` §6 |

The missing pieces are the ones that need a camera, a GPU, or a cloud account. The implemented piece
is the one that decides whether the product is usable.

---

## 2. Layout

```
engine/
  model.py        Track, Frame, Event, Compliance, Suppressed, audit entries
  compliance.py   observability envelopes, three-valued assessment, coverage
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
  obsidian.py     CLI: validate | rules | replay | demo
  build_demo.py   generates demo/index.html
tests/
  test_engine.py  55 tests, each naming the design claim it protects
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

Two smaller ones: metric rules must be zone-scoped (an earlier build evaluated edge distance for
tracks with no edge zone, producing thousands of meaningless `no_geometry` abstentions), and the
engine must never close an event itself — closure requires an actor, because an auto-closed alert is
a fiction and the audit trail is the product.

---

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
- **No persistence.** Events live in memory; the audit log requirement (`docs/05` §8) needs durable,
  append-only storage before any real deployment.

---

## 8. What to build next, in order

1. **A real detector behind `Track`.** Start with the gate detector and a person-crop PPE classifier
   (`docs/03` §1), evaluated with the stratified protocol in `docs/03` §5. Nothing else matters until
   this produces honest per-camera numbers.
2. **Calibration tooling** — 4-point homography against a site plan with residual reporting, because
   every metric rule depends on it and it is currently an input the operator must supply.
3. **Durable event store + audit log** — the compliance position depends on it (`docs/05` §8).
4. **Feedback loop** — dispositions → triage queue → dataset version → challenger → canary
   (`docs/03` §7). The loop is the product's rate of improvement.
5. **Alert delivery** with the escalation chain, because an alert nobody receives is a log line.
